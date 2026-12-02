"""Feature 04 CSV and Neon/PostgreSQL persistence."""
import json
import logging
import os
from datetime import datetime, timedelta, timezone

import pandas as pd

from alquima import config, db

log = logging.getLogger("alquima.f04.storage")

MARKET_COLUMNS = (
    "instrument", "ticker", "unit", "latest_value", "previous_close", "day_high", "day_low",
    "change_abs", "change_pct", "change_1d_abs", "change_1d_pct", "change_1w_abs",
    "change_1w_pct", "market_at", "collected_at", "source", "raw_data",
)
SIGNAL_COLUMNS = (
    "source", "signal", "instrument", "value", "unit", "observation_at",
    "collected_at", "source_url", "metadata",
)
CONTENT_COLUMNS = (
    "source_type", "content_key", "source", "title", "content", "url", "guid",
    "published_at", "collected_at", "metadata",
)


def _json_text(value):
    return json.dumps(value if value is not None else {}, ensure_ascii=False, default=str)


def write_csv(rows, dataset):
    path = os.path.join(config.OUT_DIR, f"feature04_{dataset}.csv")
    frame = pd.DataFrame(rows)
    if dataset == "content" and os.path.exists(path):
        previous = pd.read_csv(path)
        frame = pd.concat((previous, frame), ignore_index=True)
        frame = frame.drop_duplicates(
            subset=("source_type", "content_key"), keep="last"
        )
        collected = pd.to_datetime(frame.get("collected_at"), utc=True, errors="coerce")
        cutoff = datetime.now(timezone.utc) - timedelta(days=7)
        frame = frame[collected.isna() | (collected >= cutoff)]
    for column in ("metadata", "raw_data", "summary", "source_post_ids"):
        if column in frame:
            frame[column] = frame[column].map(
                lambda value: json.dumps(value, ensure_ascii=False, default=str)
                if isinstance(value, (dict, list)) else value
            )
    frame.to_csv(path, index=False)
    log.info("feature04_%s.csv -> %d rows", dataset, len(rows))
    return path


def _insert(table, columns, keys):
    names = ", ".join(columns)
    placeholders = ", ".join(
        "%s::jsonb" if col in ("raw_data", "metadata") else "%s" for col in columns
    )
    updates = ", ".join(
        f"{col} = EXCLUDED.{col}" for col in columns if col not in keys
    )
    return (
        f"INSERT INTO {table} ({names}) VALUES ({placeholders}) "
        f"ON CONFLICT ({', '.join(keys)}) DO UPDATE SET {updates}"
    )


def _rows(rows, columns):
    return [
        tuple(_json_text(row.get(col)) if col in ("raw_data", "metadata") else row.get(col)
              for col in columns)
        for row in rows
    ]


def write_db(rows, dataset):
    definitions = {
        "market": ("f04_market_snapshots", MARKET_COLUMNS, ("instrument", "collected_at")),
        "signals": ("f04_signal_observations", SIGNAL_COLUMNS,
                    ("source", "signal", "instrument", "observation_at")),
        "content": ("f04_content", CONTENT_COLUMNS, ("source_type", "content_key")),
    }
    if dataset not in definitions:
        raise ValueError(f"unknown Feature 04 dataset: {dataset}")
    if not rows:
        return 0
    table, columns, keys = definitions[dataset]
    with db.connect() as conn:
        with conn.cursor() as cur:
            cur.executemany(_insert(table, columns, keys), _rows(rows, columns))
    log.info("feature04_%s: %d rows -> %s", dataset, len(rows), table)
    return len(rows)


def persist(rows, dataset, sink):
    count = 0
    if sink in ("csv", "both"):
        write_csv(rows, dataset)
    if sink in ("db", "both"):
        count = write_db(rows, dataset)
    return count


def log_run(job, status, rows_written, errors):
    db.log_run(job, status, rows_written, "; ".join(errors)[:1000] or None)


def load_content_window(start, end):
    with db.connect() as conn:
        records = conn.execute(
            "SELECT source_type, content_key, source, title, content, url, guid, "
            "published_at, collected_at, metadata FROM f04_content "
            "WHERE published_at >= %s AND published_at < %s "
            "ORDER BY published_at ASC",
            (start, end),
        ).fetchall()
    names = CONTENT_COLUMNS
    return [dict(zip(names, record)) for record in records]


def write_summary(summary_date, start, end, generated_at, provider, model, status,
                  summary, source_post_ids, error):
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO f04_daily_summaries "
            "(summary_date, window_start, window_end, generated_at, provider, model, status, "
            "summary, source_post_ids, error) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s) "
            "ON CONFLICT (summary_date) DO UPDATE SET "
            "window_start = EXCLUDED.window_start, window_end = EXCLUDED.window_end, "
            "generated_at = EXCLUDED.generated_at, provider = EXCLUDED.provider, "
            "model = EXCLUDED.model, status = EXCLUDED.status, summary = EXCLUDED.summary, "
            "source_post_ids = EXCLUDED.source_post_ids, error = EXCLUDED.error",
            (summary_date, start, end, generated_at, provider, model, status,
             _json_text(summary) if summary is not None else None,
             _json_text(source_post_ids), error),
        )


def load_x_post_ids():
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT DISTINCT guid FROM f04_content "
            "WHERE source_type = 'X' AND guid IS NOT NULL"
        ).fetchall()
    return [str(row[0]) for row in rows]


def delete_x_post(post_id):
    with db.connect() as conn:
        conn.execute(
            "DELETE FROM f04_content WHERE source_type = 'X' AND guid = %s",
            (str(post_id),),
        )


def update_x_post(post_id, post, user):
    post_text = str(post.get("text") or "")
    metadata = {
        "author_id": post.get("author_id"),
        "username": user.get("username"),
        "name": user.get("name"),
        "lang": post.get("lang"),
        "public_metrics": post.get("public_metrics"),
        "raw": post,
    }
    with db.connect() as conn:
        conn.execute(
            "UPDATE f04_content SET title = %s, content = %s, metadata = %s::jsonb "
            "WHERE source_type = 'X' AND guid = %s",
            (post_text[:240], post_text, _json_text(metadata), str(post_id)),
        )


def load_summaries():
    with db.connect() as conn:
        records = conn.execute(
            "SELECT summary_date, window_start, window_end, generated_at, provider, model, "
            "status, summary, source_post_ids, error FROM f04_daily_summaries"
        ).fetchall()
    fields = (
        "summary_date", "window_start", "window_end", "generated_at", "provider",
        "model", "status", "summary", "source_post_ids", "error",
    )
    return [dict(zip(fields, row)) for row in records]
