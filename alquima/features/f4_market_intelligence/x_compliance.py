"""Synchronize stored X posts with official X batch-compliance events."""
import argparse
import json
import logging
import sys
import time
from datetime import timezone

from alquima import config
from alquima.common import http
from alquima.common.timeutil import now_utc
from . import storage

log = logging.getLogger("alquima.f04.x_compliance")
X_API = "https://api.x.com/2"


def _headers():
    if not config.X_BEARER_TOKEN:
        raise RuntimeError("X_BEARER_TOKEN is not configured")
    return {
        "Authorization": f"Bearer {config.X_BEARER_TOKEN}",
        "Content-Type": "application/json",
    }


def _data(response, operation):
    if response.status_code >= 400:
        raise RuntimeError(f"{operation} failed with HTTP {response.status_code}")
    try:
        return response.json().get("data", {})
    except (ValueError, AttributeError) as exc:
        raise RuntimeError(f"{operation} returned invalid JSON") from exc


def _lookup_post(post_id, headers):
    response = http.get(
        f"{X_API}/tweets",
        params={
            "ids": str(post_id),
            "tweet.fields": "created_at,author_id,lang,public_metrics",
            "expansions": "author_id",
            "user.fields": "username,name",
        },
        headers=headers,
        timeout=30,
    )
    data = _data(response, "X Post lookup")
    posts = data if isinstance(data, list) else []
    if not posts:
        return None, {}
    post = posts[0]
    users = response.json().get("includes", {}).get("users", [])
    user = users[0] if users else {}
    return post, user


def _apply_events(events, headers):
    changed_ids, errors = set(), []
    for event in events:
        post_id = str(event.get("id") or "")
        action = event.get("action")
        if not post_id or event.get("error"):
            continue
        try:
            if action == "delete":
                storage.delete_x_post(post_id)
                changed_ids.add(post_id)
            elif action == "rehydrate":
                post, user = _lookup_post(post_id, headers)
                if post is None:
                    storage.delete_x_post(post_id)
                else:
                    storage.update_x_post(post_id, post, user)
                changed_ids.add(post_id)
            elif action == "scrub_geo":
                # Feature 04 does not request or persist X geo fields.
                continue
            else:
                errors.append(f"unsupported compliance action for post {post_id}")
        except Exception as exc:
            errors.append(f"post {post_id}: {type(exc).__name__}")
    return changed_ids, errors


def _refresh_affected_summaries(post_ids, generated_at):
    from .summary import generate_daily_summary

    errors = []
    if not post_ids:
        return errors
    for saved in storage.load_summaries():
        ids = {str(value) for value in (saved.get("source_post_ids") or [])}
        if not ids.intersection(post_ids):
            continue
        try:
            items = storage.load_content_window(saved["window_start"], saved["window_end"])
            result = generate_daily_summary(items, saved["window_end"])
            result["generated_at"] = generated_at
            storage.write_summary(
                saved["summary_date"], saved["window_start"], saved["window_end"],
                generated_at, result["provider"], result["model"], result["status"],
                result["summary"], result["source_post_ids"], result["error"],
            )
            if result["status"] == "error":
                errors.append(
                    f"summary {saved['summary_date']}: {result['error'] or 'regeneration failed'}"
                )
        except Exception as exc:
            errors.append(f"summary {saved['summary_date']}: {type(exc).__name__}")
    return errors


def synchronize_compliance(now=None, poll_interval=30, max_wait=3600, sleep=time.sleep):
    """Run one official X batch-compliance job over all stored Post IDs."""
    if not config.X_CONTENT_COMPLIANCE_ENABLED:
        return {"status": "disabled", "posts_checked": 0, "events": 0, "errors": []}
    post_ids = storage.load_x_post_ids()
    if not post_ids:
        return {"status": "no_content", "posts_checked": 0, "events": 0, "errors": []}

    headers = _headers()
    stamp = (now or now_utc()).astimezone(timezone.utc)
    created_response = http.post(
        f"{X_API}/compliance/jobs",
        headers=headers,
        json={"type": "tweets", "name": f"f04-x-{stamp:%Y%m%d-%H%M%S}"},
        timeout=30,
    )
    job = _data(created_response, "X compliance job creation")
    job_id = str(job.get("id") or "")
    upload_url = job.get("upload_url")
    if not job_id or not upload_url:
        raise RuntimeError("X compliance job response lacks id or upload URL")

    upload_response = http.put(
        upload_url,
        headers={**headers, "Content-Type": "text/plain"},
        data=("\n".join(post_ids) + "\n").encode("ascii"),
        timeout=60,
    )
    if upload_response.status_code >= 400:
        raise RuntimeError(f"X compliance ID upload failed with HTTP {upload_response.status_code}")

    deadline = time.monotonic() + max_wait
    job_status = {}
    while True:
        status_response = http.get(
            f"{X_API}/compliance/jobs/{job_id}", headers=headers, timeout=30
        )
        job_status = _data(status_response, "X compliance status")
        status = str(job_status.get("status") or "").lower()
        if status == "complete":
            break
        if status in ("failed", "expired"):
            raise RuntimeError(f"X compliance job ended with status {status}")
        if time.monotonic() >= deadline:
            raise TimeoutError("X compliance job did not complete before timeout")
        sleep(poll_interval)

    download_url = job_status.get("download_url") or job.get("download_url")
    if not download_url:
        raise RuntimeError("X compliance job response lacks download URL")
    download_response = http.get(download_url, headers=headers, timeout=60)
    if download_response.status_code >= 400:
        raise RuntimeError(
            f"X compliance result download failed with HTTP {download_response.status_code}"
        )

    events = []
    body = download_response.content.decode("utf-8")
    for line in body.splitlines():
        if not line.strip():
            continue
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            raise RuntimeError("X compliance results contained invalid JSONL")
    changed_ids, errors = _apply_events(events, headers)
    errors.extend(_refresh_affected_summaries(changed_ids, stamp))
    return {
        "status": "partial" if errors else "ok",
        "posts_checked": len(post_ids),
        "events": len(events),
        "errors": errors,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description="Apply official X post-compliance updates")
    parser.add_argument("--sink", choices=("db",), default="db")
    parser.parse_args(argv)
    from alquima.common import logger
    logger.setup()
    if not config.DATABASE_URL:
        logger.setup().error("DATABASE_URL is not set")
        return 1
    if not config.X_CONTENT_COMPLIANCE_ENABLED:
        log.warning("X compliance disabled; no X posts were checked")
        return 0
    try:
        result = synchronize_compliance()
        log.info(
            "X compliance: %s | checked=%d | events=%d",
            result["status"], result["posts_checked"], result["events"],
        )
        for error in result["errors"]:
            log.error("X compliance issue: %s", error)
        storage.log_run(
            "feature04:x_compliance", result["status"], result["posts_checked"],
            result["errors"],
        )
    except Exception as exc:
        safe_error = type(exc).__name__
        log.error("X compliance failed: %s", safe_error)
        try:
            storage.log_run("feature04:x_compliance", "error", 0, [safe_error])
        except Exception as log_exc:
            log.error("Could not write X compliance run log: %s", type(log_exc).__name__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
