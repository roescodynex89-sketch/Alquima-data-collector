"""Hourly NEWS and public X content collection and UTC normalization."""
import argparse
import html
import logging
import re
import sys
from datetime import datetime, timezone

import feedparser

from alquima import config
from alquima.common import http
from alquima.common.timeutil import now_utc
from . import sources

log = logging.getLogger("alquima.f04.content")
X_SEARCH_URL = "https://api.x.com/2/tweets/search/recent"
_TAGS = re.compile(r"<[^>]+>")
_SPACE = re.compile(r"\s+")


def clean_text(value, limit=5000):
    text = html.unescape(_TAGS.sub(" ", str(value or "")))
    return _SPACE.sub(" ", text).strip()[:limit]


def _published(entry):
    parts = entry.get("published_parsed") or entry.get("updated_parsed")
    if not parts:
        return None
    try:
        return datetime(*parts[:6], tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def _item(source_type, source, title, content, url, guid, published, collected, metadata):
    canonical_url = (url or "").strip() or None
    canonical_guid = (guid or "").strip() or None
    key = canonical_url or canonical_guid
    if not key or not title:
        return None
    return {
        "source_type": source_type,
        "content_key": key,
        "source": source,
        "title": clean_text(title, 500),
        "content": clean_text(content, 5000) or None,
        "url": canonical_url,
        "guid": canonical_guid,
        "published_at": published,
        "collected_at": collected,
        "metadata": metadata or {},
    }


def deduplicate(items):
    unique, seen = [], set()
    for item in items:
        if not item:
            continue
        key = (item["source_type"], item["content_key"])
        if key in seen:
            continue
        seen.add(key)
        unique.append(item)
    return unique


def collect_news(now=None):
    collected = (now or now_utc()).astimezone(timezone.utc)
    items, errors = [], []
    for source, url in sources.NEWS_FEEDS:
        try:
            response = http.get(url, timeout=30)
            response.raise_for_status()
            feed = feedparser.parse(response.content)
            entries = list(feed.entries)[:config.F04_NEWS_PER_FEED]
            if not entries:
                errors.append(f"{source}: empty RSS feed")
                continue
            for entry in entries:
                link = entry.get("link")
                guid = entry.get("id") or entry.get("guid")
                item = _item(
                    "NEWS", source, entry.get("title"),
                    entry.get("summary") or entry.get("description") or "",
                    link, guid, _published(entry), collected,
                    {"feed_url": url},
                )
                if item:
                    items.append(item)
            log.info("OK   %s (%d entries)", source, len(entries))
        except Exception as exc:
            errors.append(f"{source}: {type(exc).__name__}: {exc}")
            log.warning("RSS source %s failed: %s", source, exc)
    return deduplicate(items), errors


def collect_x(now=None):
    collected = (now or now_utc()).astimezone(timezone.utc)
    if not config.X_CONTENT_COMPLIANCE_ENABLED:
        return [], [
            "X collection skipped: set X_CONTENT_COMPLIANCE_ENABLED=true only after "
            "the approved X use case and daily compliance workflow are configured"
        ]
    if not config.X_BEARER_TOKEN:
        return [], ["X collection skipped: X_BEARER_TOKEN is not configured"]
    query = "(" + " OR ".join(f"from:{handle}" for handle in sources.X_ACCOUNTS) + ") -is:retweet"
    params = {
        "query": query,
        "max_results": 100,
        "tweet.fields": "created_at,author_id,lang,public_metrics",
        "expansions": "author_id",
        "user.fields": "username,name",
    }
    headers = {"Authorization": f"Bearer {config.X_BEARER_TOKEN}"}
    try:
        response = http.get(X_SEARCH_URL, params=params, headers=headers, timeout=30)
        response.raise_for_status()
        payload = response.json()
        users = {
            user.get("id"): user
            for user in payload.get("includes", {}).get("users", [])
        }
        items = []
        for post in payload.get("data", []):
            user = users.get(post.get("author_id"), {})
            username = user.get("username") or post.get("author_id") or "unknown"
            post_id = post.get("id")
            published = post.get("created_at")
            try:
                published_at = datetime.fromisoformat(published.replace("Z", "+00:00")).astimezone(
                    timezone.utc
                )
            except (AttributeError, ValueError):
                published_at = None
            url = f"https://x.com/{username}/status/{post_id}" if post_id else None
            item = _item(
                "X", f"@{username}", post.get("text", "")[:240],
                post.get("text", ""), url, post_id, published_at, collected,
                {"author_id": post.get("author_id"), "username": username,
                 "name": user.get("name"), "lang": post.get("lang"),
                 "public_metrics": post.get("public_metrics"), "raw": post},
            )
            if item:
                items.append(item)
        log.info("X API returned %d posts", len(items))
        return deduplicate(items), []
    except Exception as exc:
        error = f"X API: {type(exc).__name__}: {exc}"
        log.warning("X API collection failed: %s", error)
        return [], [error]


def collect_content(now=None):
    news, news_errors = collect_news(now)
    posts, x_errors = collect_x(now)
    return deduplicate(news + posts), news_errors + x_errors


def main(argv=None):
    parser = argparse.ArgumentParser(description="Feature 04 hourly NEWS and X collection")
    parser.add_argument("--sink", choices=("csv", "db", "both"), default="csv")
    args = parser.parse_args(argv)
    from alquima.common import logger
    logger.setup()
    if args.sink in ("db", "both") and not config.DATABASE_URL:
        logger.setup().error("DATABASE_URL is not set")
        return 1

    items, errors = collect_content()
    for error in errors:
        logger.setup().error("Feature 04 content issue: %s", error)
    from . import storage
    try:
        written = storage.persist(items, "content", args.sink)
    except Exception as exc:
        logger.setup().error("Feature 04 content persistence failed: %s", exc)
        errors.append(str(exc))
        written = 0
    status = "error" if not items else ("partial" if errors else "ok")
    if args.sink in ("db", "both"):
        try:
            storage.log_run("feature04:content", status, written, errors)
        except Exception as exc:
            logger.setup().error("Could not write Feature 04 content run log: %s", exc)
            return 2
    return 2 if not items else 0


if __name__ == "__main__":
    sys.exit(main())
