"""Offline tests for Feature 04 collectors and sinks.

Run with: python -m unittest tests.test_f04_offline
"""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("OUT_DIR", os.path.join(ROOT, "output", "_f04_test"))

import pandas as pd

from alquima import config
from alquima.features.f4_market_intelligence import (
    content, market, signals, storage, summary, x_compliance,
)


UTC = timezone.utc


class FakeResponse:
    def __init__(self, status=200, payload=None, text="", body=b""):
        self.status_code = status
        self._payload = payload
        self.text = text
        self.content = body or text.encode()

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self._payload


class Feature04OfflineTests(unittest.TestCase):
    def test_market_snapshot_normalizes_fields_and_utc_market_time(self):
        now = datetime(2026, 12, 2, 12, tzinfo=UTC)
        daily_index = pd.date_range(end="2026-12-02", periods=10, freq="D", tz="UTC")
        daily = pd.DataFrame({
            "Close": [100 + i for i in range(10)],
            "High": [101 + i for i in range(10)],
            "Low": [99 + i for i in range(10)],
        }, index=daily_index)
        intraday_index = pd.DatetimeIndex([datetime(2026, 12, 2, 11, 45, tzinfo=UTC)])
        intraday = pd.DataFrame(
            {"Close": [110.5], "High": [111], "Low": [109]}, index=intraday_index
        )

        class FakeTicker:
            def __init__(self, ticker):
                self.ticker = ticker

            def history(self, period, interval, auto_adjust):
                return intraday if interval == "15m" else daily

        with mock.patch.object(config, "F04_YAHOO_AUTHORIZED", True), \
                mock.patch.object(config, "F04_YF_TICKERS", {"US10Y": "^TNX"}):
            rows = market.collect_market_snapshots(now, FakeTicker)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["latest_value"], 110.5)
        self.assertEqual(row["previous_close"], 108)
        self.assertEqual(row["day_high"], 110)
        self.assertEqual(row["day_low"], 108)
        self.assertEqual(row["change_abs"], 2.5)
        self.assertAlmostEqual(row["change_pct"], 100 * 2.5 / 108)
        self.assertEqual(row["change_1w_abs"], 6.5)
        self.assertEqual(row["market_at"].utcoffset(), timedelta(0))

    def test_market_requires_explicit_yahoo_authorization(self):
        with mock.patch.object(config, "F04_YAHOO_AUTHORIZED", False):
            with self.assertRaisesRegex(RuntimeError, "YAHOO_FINANCE_AUTHORIZED"):
                market.collect_market_snapshots()

    def test_binance_normalization_and_missing_endpoint_failure(self):
        now = datetime(2026, 12, 2, 12, tzinfo=UTC)
        fixtures = {
            "/fundingRate": [{
                "symbol": "BTCUSDT", "fundingTime": 1796198400000,
                "fundingRate": "0.0001", "markPrice": "60000",
            }],
            "/openInterest": {
                "symbol": "BTCUSDT", "openInterest": "10", "time": 1796200400674,
            },
            "/premiumIndex": {
                "symbol": "BTCUSDT", "markPrice": "101", "indexPrice": "100",
                "time": 1796200404000,
            },
            "/ticker/price": {"symbol": "BTCUSDT", "price": "100"},
            "/takerlongshortRatio": [{
                "timestamp": 1796194800000, "buySellRatio": "1.5",
                "buyVol": "15", "sellVol": "10",
            }],
        }

        def fake_json(url, params=None, headers=None):
            for path, data in fixtures.items():
                if path in url:
                    return data
            raise AssertionError(url)

        with mock.patch.object(signals, "_get_json", side_effect=fake_json):
            rows, errors = signals.collect_binance_signals(now)
        self.assertEqual(errors, [])
        by_signal = {r["signal"]: r for r in rows}
        self.assertEqual(by_signal["funding_rate"]["value"], 0.0001)
        self.assertEqual(by_signal["funding_rate"]["unit"], "fraction")
        self.assertAlmostEqual(by_signal["futures_premium"]["value"], 1.0)
        self.assertEqual(by_signal["taker_buy_sell_volume"]["metadata"]["buy_volume"], "15")

        fixtures["/openInterest"] = {"symbol": "BTCUSDT", "openInterest": "10"}
        with mock.patch.object(signals, "_get_json", side_effect=fake_json):
            rows, errors = signals.collect_binance_signals(now)
        self.assertEqual(len(rows), 3)
        self.assertTrue(any("open_interest" in error for error in errors))

    def test_bgeometrics_daily_observation_normalization(self):
        now = datetime(2026, 12, 2, 12, tzinfo=UTC)

        def fake_json(url, params=None, headers=None):
            value = "mvrvZscore" if "mvrv-zscore" in url else "nupl"
            return [{"d": "2026-11-25", "unixTs": 1795564800, value: 1.25}]

        with mock.patch.object(signals, "_get_json", side_effect=fake_json):
            rows, errors = signals.collect_bgeometrics(now)
        self.assertEqual(errors, [])
        self.assertEqual({row["signal"] for row in rows}, {"mvrv_z_score", "nupl"})
        self.assertEqual(rows[0]["observation_at"].utcoffset(), timedelta(0))

    def test_retail_signals_preserve_provider_values_without_invented_scores(self):
        now = datetime.now(UTC)
        fng = {"data": [{
            "value": "28", "value_classification": "Fear", "timestamp": "1796169600",
        }]}
        trends = b"""<rss version="2.0"><channel>
          <item><title>bitcoin price</title><link>https://trends.example</link>
          <pubDate>Wed, 02 Dec 2026 08:00:00 +0000</pubDate>
          <ht:approx_traffic xmlns:ht="https://trends.google.com/trending/rss">200+</ht:approx_traffic>
          </item></channel></rss>"""
        with mock.patch.object(signals, "_get_json", return_value=fng), \
                mock.patch.object(signals.http, "get", return_value=FakeResponse(body=trends)):
            rows, errors = signals.collect_retail_signals(now)
        self.assertEqual(errors, [])
        fear = next(row for row in rows if row["signal"] == "fear_greed_index")
        trend = next(row for row in rows if row["signal"] == "google_trends_search_term")
        self.assertEqual(fear["value"], 28)
        self.assertEqual(fear["metadata"]["classification"], "Fear")
        self.assertIsNone(trend["value"])
        self.assertEqual(trend["metadata"]["approx_traffic"], "200+")

    def test_authorized_farside_csv_parses_negative_flow_and_source_metadata(self):
        csv = "Date,IBIT,Total\n2026-12-01,10.0,\"(2.5)\"\n"
        with mock.patch.object(config, "FARSIDE_FLOW_URL", "https://data.example/flows.csv"), \
                mock.patch.object(signals.http, "get",
                                  return_value=FakeResponse(text=csv)):
            rows, errors = signals.collect_farside_flow(datetime.now(UTC))
        self.assertEqual(errors, [])
        self.assertEqual(rows[0]["value"], -2.5)
        self.assertEqual(rows[0]["unit"], "USD_millions")
        self.assertEqual(rows[0]["metadata"]["IBIT"], 10.0)

    def test_content_rss_utc_normalization_and_deduplication(self):
        xml = b"""<?xml version="1.0"?>
        <rss version="2.0"><channel><item>
          <title>Bitcoin update</title><link>https://news.example/1</link>
          <guid>story-1</guid><pubDate>Wed, 02 Dec 2026 08:00:00 +0000</pubDate>
          <description><![CDATA[<p>Raw summary</p>]]></description>
        </item></channel></rss>"""
        with mock.patch.object(content.http, "get", return_value=FakeResponse(body=xml)):
            with mock.patch.object(content.sources, "NEWS_FEEDS", (
                ("Example A", "https://a.example/rss"),
                ("Example B", "https://b.example/rss"),
            )):
                rows, errors = content.collect_news(datetime(2026, 12, 2, 12, tzinfo=UTC))
        self.assertEqual(errors, [])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["source_type"], "NEWS")
        self.assertEqual(rows[0]["published_at"].utcoffset(), timedelta(0))
        self.assertEqual(rows[0]["content"], "Raw summary")
        self.assertEqual(rows[0]["content_key"], "https://news.example/1")

    def test_x_collection_requires_token_and_normalizes_post(self):
        with mock.patch.object(config, "X_CONTENT_COMPLIANCE_ENABLED", False), \
                mock.patch.object(config, "X_BEARER_TOKEN", "test-token"):
            rows, errors = content.collect_x()
        self.assertEqual(rows, [])
        self.assertIn("X_CONTENT_COMPLIANCE_ENABLED", errors[0])

        with mock.patch.object(config, "X_CONTENT_COMPLIANCE_ENABLED", True), \
                mock.patch.object(config, "X_BEARER_TOKEN", ""):
            rows, errors = content.collect_x()
        self.assertEqual(rows, [])
        self.assertIn("X_BEARER_TOKEN", errors[0])

        payload = {
            "data": [{
                "id": "post-1", "text": "Bitcoin update", "author_id": "author-1",
                "created_at": "2026-12-02T08:00:00Z",
            }],
            "includes": {"users": [{
                "id": "author-1", "username": "WatcherGuru", "name": "Watcher Guru",
            }]},
        }
        with mock.patch.object(config, "X_CONTENT_COMPLIANCE_ENABLED", True), \
                mock.patch.object(config, "X_BEARER_TOKEN", "test-token"), \
                mock.patch.object(content.http, "get", return_value=FakeResponse(payload=payload)):
            rows, errors = content.collect_x(datetime(2026, 12, 2, 12, tzinfo=UTC))
        self.assertEqual(errors, [])
        self.assertEqual(rows[0]["source_type"], "X")
        self.assertEqual(rows[0]["source"], "@WatcherGuru")
        self.assertEqual(rows[0]["guid"], "post-1")
        self.assertEqual(rows[0]["published_at"].utcoffset(), timedelta(0))

    def test_x_compliance_applies_delete_and_rehydrate_events(self):
        now = datetime(2026, 12, 2, 10, 30, tzinfo=UTC)
        job_created = FakeResponse(payload={"data": {
            "id": "job-1", "upload_url": "https://upload.example/signed",
            "download_url": "https://download.example/signed",
        }})
        job_status = FakeResponse(payload={"data": {"status": "complete"}})
        results = FakeResponse(body=(
            b'{"id":"post-1","action":"delete"}\n'
            b'{"id":"post-2","action":"rehydrate"}\n'
        ))
        post_response = FakeResponse(payload={
            "data": [{"id": "post-2", "text": "Updated text"}],
            "includes": {"users": [{"id": "author-2", "username": "example"}]},
        })
        with mock.patch.object(config, "X_CONTENT_COMPLIANCE_ENABLED", True), \
                mock.patch.object(config, "X_BEARER_TOKEN", "test-token"), \
                mock.patch.object(storage, "load_x_post_ids", return_value=["post-1", "post-2"]), \
                mock.patch.object(storage, "delete_x_post") as delete, \
                mock.patch.object(storage, "update_x_post") as update, \
                mock.patch.object(storage, "load_summaries", return_value=[]), \
                mock.patch.object(x_compliance.http, "post", return_value=job_created), \
                mock.patch.object(x_compliance.http, "put", return_value=FakeResponse()), \
                mock.patch.object(
                    x_compliance.http, "get",
                    side_effect=[job_status, results, post_response],
                ), \
                mock.patch.object(x_compliance.time, "sleep"):
            result = x_compliance.synchronize_compliance(now, poll_interval=0)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["posts_checked"], 2)
        delete.assert_called_once_with("post-1")
        update.assert_called_once_with(
            "post-2", post_response.json()["data"][0],
            post_response.json()["includes"]["users"][0],
        )

    def test_daily_summary_uses_configured_openrouter_model_and_only_two_fields(self):
        now = datetime(2026, 12, 2, 12, tzinfo=UTC)
        items = [{
            "source_type": "NEWS", "source": "Example", "title": "BTC update",
            "content": "Source-reported item.", "published_at": now - timedelta(hours=1),
        }, {
            "source_type": "X", "source": "@WatcherGuru", "title": "Post",
            "content": "Public post.", "published_at": now - timedelta(hours=2),
        }]

        class Response(FakeResponse):
            def json(self):
                return {"choices": [{"message": {"content":
                    '{"crypto_news_summary":"One source summary.",'
                    '"x_alpha_summary":"One post summary."}'}}]}

        with mock.patch.object(config, "OPENROUTER_API_KEY", "test-key"), \
                mock.patch.object(config, "OPENROUTER_MODEL", "test/model"), \
                mock.patch.object(summary.http, "post", return_value=Response()), \
                mock.patch.object(summary.time, "sleep"):
            result = summary.generate_daily_summary(items, now)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["model"], "test/model")
        self.assertEqual(set(result["summary"]), set(summary.SUMMARY_KEYS))

    def test_daily_summary_fallback_and_empty_window(self):
        now = datetime(2026, 12, 2, 12, tzinfo=UTC)
        with mock.patch.object(config, "OPENROUTER_MODEL", "primary"), \
                mock.patch.object(config, "OPENROUTER_FALLBACK_MODEL", "fallback"), \
                mock.patch.object(config, "OPENROUTER_API_KEY", "test-key"), \
                mock.patch.object(summary.time, "sleep"):
            with mock.patch.object(
                summary, "_request",
                side_effect=[RuntimeError("primary unavailable"), {
                    "crypto_news_summary": "news", "x_alpha_summary": "posts",
                }],
            ) as request:
                result = summary.generate_daily_summary([{
                    "source_type": "NEWS", "title": "Headline",
                    "published_at": now - timedelta(minutes=10),
                }], now)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["model"], "fallback")
        self.assertEqual(request.call_count, 2)
        empty = summary.generate_daily_summary([], now)
        self.assertEqual(empty["status"], "no_content")

    def test_csv_output_and_database_upsert_shape(self):
        with tempfile.TemporaryDirectory() as output:
            with mock.patch.object(config, "OUT_DIR", output):
                path = storage.write_csv([{"signal": "nupl", "value": 0.25}], "signals")
                frame = pd.read_csv(path)
            self.assertEqual(frame.iloc[0]["signal"], "nupl")
            self.assertEqual(frame.iloc[0]["value"], 0.25)

            with tempfile.TemporaryDirectory() as output:
                now = datetime.now(UTC)
                row = {
                    "source_type": "X", "content_key": "id-1", "source": "@example",
                    "title": "post", "content": "body", "url": "https://x.com/id-1",
                    "guid": "id-1", "published_at": now, "collected_at": now, "metadata": {},
                }
                with mock.patch.object(config, "OUT_DIR", output):
                    storage.write_csv([row], "content")
                    storage.write_csv([row, {**row, "content_key": "id-2", "guid": "id-2"}],
                                      "content")
                    content_frame = pd.read_csv(
                        os.path.join(output, "feature04_content.csv")
                    )
                self.assertEqual(len(content_frame), 2)

        class Cursor:
            def __init__(self):
                self.sql, self.rows = "", []

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def executemany(self, sql, rows):
                self.sql, self.rows = sql, rows

        cursor = Cursor()

        class Connection:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def cursor(self):
                return cursor

        with mock.patch.object(storage.db, "connect", return_value=Connection()):
            count = storage.write_db([{
                "source": "BGeometrics", "signal": "nupl", "instrument": "BTC",
                "value": 0.25, "unit": "ratio",
                "observation_at": datetime(2026, 12, 1, tzinfo=UTC),
                "collected_at": datetime(2026, 12, 2, tzinfo=UTC),
                "metadata": {"raw": {"nupl": 0.25}},
            }], "signals")
        self.assertEqual(count, 1)
        self.assertIn("ON CONFLICT", cursor.sql)
        self.assertIn("DO UPDATE SET", cursor.sql)
        self.assertIn('"raw"', cursor.rows[0][-1])


if __name__ == "__main__":
    unittest.main()
