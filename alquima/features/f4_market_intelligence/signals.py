"""Raw derivatives, sentiment-proxy, and on-chain signal collectors."""
import argparse
import logging
import sys
from datetime import datetime, timedelta, timezone
from io import StringIO

import feedparser
import pandas as pd

from alquima import config
from alquima.common import http
from alquima.common.timeutil import now_utc

log = logging.getLogger("alquima.f04.signals")

FNG_URL = "https://api.alternative.me/fng/"
GOOGLE_TRENDS_URL = "https://trends.google.com/trending/rss?geo=US"
FARSIDE_PAGE = "https://farside.co.uk/bitcoin-etf-flow-all-data/"
TREND_TERMS = ("bitcoin", "btc", "crypto", "ethereum", "eth", "solana", "dogecoin", "xrp")


def _number(value):
    if value in (None, ""):
        return None
    return float(value)


def _utc_ms(value):
    return datetime.fromtimestamp(int(value) / 1000, tz=timezone.utc)


def _utc_seconds(value):
    return datetime.fromtimestamp(int(value), tz=timezone.utc)


def _get_json(url, params=None, headers=None):
    response = http.get(url, params=params, headers=headers, timeout=30)
    response.raise_for_status()
    return response.json()


def _row(source, signal, instrument, value, unit, observation_at, collected_at,
         source_url, metadata):
    return {
        "source": source,
        "signal": signal,
        "instrument": instrument or "",
        "value": value,
        "unit": unit,
        "observation_at": observation_at,
        "collected_at": collected_at,
        "source_url": source_url,
        "metadata": metadata,
    }


def collect_binance_signals(now=None):
    """Fetch public futures observations plus spot price for the premium calculation."""
    collected = (now or now_utc()).astimezone(timezone.utc)
    base = config.BINANCE_BASE.rstrip("/")
    symbol = config.BINANCE_SYMBOL
    rows = []
    errors = []
    endpoints = (
        ("funding", "/fapi/v1/fundingRate", {"symbol": symbol, "limit": 1}),
        ("open_interest", "/fapi/v1/openInterest", {"symbol": symbol}),
        ("premium", "/fapi/v1/premiumIndex", {"symbol": symbol}),
        ("taker_volume", "/futures/data/takerlongshortRatio",
         {"symbol": symbol, "period": "1h", "limit": 1}),
    )
    for kind, path, params in endpoints:
        url = base + path
        try:
            data = _get_json(url, params=params)
            if kind == "funding":
                item = data[-1] if isinstance(data, list) and data else None
                if not item:
                    raise ValueError("empty funding-rate response")
                rows.append(_row(
                    "Binance USD-M Futures", "funding_rate", symbol,
                    _number(item.get("fundingRate")), "fraction",
                    _utc_ms(item["fundingTime"]), collected, url,
                    {"mark_price": item.get("markPrice"), "rate_type": item.get("rateType"),
                     "raw": item},
                ))
            elif kind == "open_interest":
                rows.append(_row(
                    "Binance USD-M Futures", "open_interest", symbol,
                    _number(data.get("openInterest")), "contracts",
                    _utc_ms(data["time"]), collected, url, {"raw": data},
                ))
            elif kind == "premium":
                mark = _number(data.get("markPrice"))
                index = _number(data.get("indexPrice"))
                spot_url = (
                    f"{config.BINANCE_SPOT_BASE.rstrip('/')}/api/v3/ticker/price"
                )
                spot_data = _get_json(
                    spot_url, params={"symbol": symbol}
                )
                spot = _number(spot_data.get("price"))
                premium_pct = (mark - spot) / spot * 100 if mark is not None and spot else None
                rows.append(_row(
                    "Binance USD-M Futures", "futures_premium", symbol, premium_pct,
                    "percent", _utc_ms(data["time"]), collected, url,
                    {"mark_price": mark, "spot_price": spot, "index_price": index,
                     "last_funding_rate": data.get("lastFundingRate"),
                     "next_funding_time": data.get("nextFundingTime"),
                     "spot_source_url": spot_url, "spot_raw": spot_data, "raw": data},
                ))
            else:
                item = data[-1] if isinstance(data, list) and data else None
                if not item:
                    raise ValueError("empty taker buy/sell-volume response")
                rows.append(_row(
                    "Binance USD-M Futures", "taker_buy_sell_volume", symbol,
                    _number(item.get("buySellRatio")), "ratio",
                    _utc_ms(item["timestamp"]), collected, url,
                    {"buy_volume": item.get("buyVol"), "sell_volume": item.get("sellVol"),
                     "volume_unit": "BTC", "period": "1h", "raw": item},
                ))
        except Exception as exc:
            errors.append(f"{kind}: {type(exc).__name__}: {exc}")
            log.warning("Binance %s collection failed: %s", kind, exc)
    return rows, errors


def collect_retail_signals(now=None):
    """Collect raw Fear & Greed observations and matching Google Trending RSS terms."""
    collected = (now or now_utc()).astimezone(timezone.utc)
    rows, errors = [], []
    try:
        data = _get_json(FNG_URL, params={"limit": 10, "format": "json"})
        for item in data.get("data", []):
            rows.append(_row(
                "Alternative.me", "fear_greed_index", "BTC",
                _number(item.get("value")), "index_0_100",
                _utc_seconds(item["timestamp"]), collected, FNG_URL,
                {"classification": item.get("value_classification"), "raw": item},
            ))
        if not data.get("data"):
            raise ValueError("Fear & Greed response contains no observations")
    except Exception as exc:
        errors.append(f"alternative.me Fear & Greed: {type(exc).__name__}: {exc}")
        log.warning("Fear & Greed collection failed: %s", exc)

    try:
        response = http.get(GOOGLE_TRENDS_URL, timeout=30)
        response.raise_for_status()
        feed = feedparser.parse(response.content)
        for entry in feed.entries:
            term = str(entry.get("title") or "").strip()
            if not term or not any(word in term.lower() for word in TREND_TERMS):
                continue
            published = entry.get("published_parsed")
            observed = datetime(*published[:6], tzinfo=timezone.utc) if published else collected
            rows.append(_row(
                "Google Trends RSS", "google_trends_search_term", term,
                None, "search_term", observed, collected, GOOGLE_TRENDS_URL,
                {"term": term, "approx_traffic": entry.get("ht_approx_traffic"),
                 "trend_link": entry.get("link"), "raw_summary": entry.get("summary")},
            ))
    except Exception as exc:
        errors.append(f"Google Trends RSS: {type(exc).__name__}: {exc}")
        log.warning("Google Trends RSS collection failed: %s", exc)
    return rows, errors


def collect_bgeometrics(now=None):
    """Fetch daily MVRV Z-Score and NUPL history within the documented free window."""
    collected = (now or now_utc()).astimezone(timezone.utc)
    headers = {"Authorization": f"Bearer {config.BGEOMETRICS_API_KEY}"} if (
        config.BGEOMETRICS_API_KEY
    ) else None
    today = collected.date()
    params = {
        "startday": (today - timedelta(days=14)).isoformat(),
        "endday": today.isoformat(),
    }
    definitions = (
        ("mvrv-zscore", "mvrv_z_score", "mvrvZscore", "z_score"),
        ("nupl", "nupl", "nupl", "ratio"),
    )
    rows, errors = [], []
    for endpoint, signal, value_field, unit in definitions:
        url = f"{config.BGEOMETRICS_BASE.rstrip('/')}/{endpoint}"
        try:
            data = _get_json(url, params=params, headers=headers)
            if not isinstance(data, list):
                raise ValueError("BGeometrics response is not a list")
            for item in data:
                value = _number(item.get(value_field))
                timestamp = item.get("unixTs")
                if value is None or timestamp is None:
                    continue
                rows.append(_row(
                    "BGeometrics", signal, "BTC", value, unit,
                    _utc_seconds(timestamp), collected, url,
                    {"date": item.get("d"), "delayed": item.get("delayed"),
                     "raw": item},
                ))
            if not data:
                raise ValueError("BGeometrics response contains no observations")
        except Exception as exc:
            errors.append(f"BGeometrics {signal}: {type(exc).__name__}: {exc}")
            log.warning("BGeometrics %s collection failed: %s", signal, exc)
    return rows, errors


def collect_farside_flow(now=None):
    """Read an explicitly configured, authorized CSV endpoint; never scrape the Farside webpage."""
    if not config.FARSIDE_FLOW_URL:
        return [], [
            "Farside ETF flow unavailable: no authorized machine-readable CSV URL configured; "
            f"the public page ({FARSIDE_PAGE}) is not treated as an API."
        ]
    collected = (now or now_utc()).astimezone(timezone.utc)
    try:
        response = http.get(config.FARSIDE_FLOW_URL, timeout=30)
        response.raise_for_status()
        frame = pd.read_csv(StringIO(response.text))
        date_col = next((c for c in frame.columns if str(c).strip().lower() == "date"), None)
        total_col = next((c for c in frame.columns if str(c).strip().lower() == "total"), None)
        if date_col is None or total_col is None or frame.empty:
            raise ValueError("CSV must contain Date and Total columns")
        latest = frame.iloc[-1]
        observation = pd.to_datetime(latest[date_col], utc=True, errors="raise").to_pydatetime()
        total_text = str(latest[total_col]).strip().replace(",", "")
        if total_text.startswith("(") and total_text.endswith(")"):
            total_text = "-" + total_text[1:-1]
        value = _number(total_text) if total_text not in ("-", "") else None
        metadata = {str(k): None if pd.isna(v) else v for k, v in latest.to_dict().items()}
        return [_row(
            "Farside Investors", "bitcoin_etf_net_flow", "US_SPOT_BTC_ETFS",
            value, "USD_millions", observation, collected, FARSIDE_PAGE, metadata,
        )], []
    except Exception as exc:
        response = getattr(exc, "response", None)
        status = getattr(response, "status_code", None)
        detail = f"HTTP {status}" if status else type(exc).__name__
        return [], [f"Farside CSV collection failed: {detail}"]


def collect_signals(group="all", now=None):
    rows, errors = [], []
    if group in ("all", "derivatives"):
        live, failed = collect_binance_signals(now)
        rows.extend(live)
        errors.extend(failed)
        retail, failed = collect_retail_signals(now)
        rows.extend(retail)
        errors.extend(failed)
    if group in ("all", "onchain"):
        onchain, failed = collect_bgeometrics(now)
        rows.extend(onchain)
        errors.extend(failed)
        farside, failed = collect_farside_flow(now)
        rows.extend(farside)
        errors.extend(failed)
    return rows, errors


def main(argv=None):
    parser = argparse.ArgumentParser(description="Feature 04 derivatives and on-chain raw signals")
    parser.add_argument("--sink", choices=("csv", "db", "both"), default="csv")
    parser.add_argument("--group", choices=("all", "derivatives", "onchain"), default="all")
    args = parser.parse_args(argv)
    from alquima.common import logger
    logger.setup()
    if args.sink in ("db", "both") and not config.DATABASE_URL:
        logger.setup().error("DATABASE_URL is not set")
        return 1

    rows, errors = collect_signals(args.group)
    for error in errors:
        logger.setup().error("Feature 04 signal issue: %s", error)
    from . import storage
    try:
        written = storage.persist(rows, "signals", args.sink)
    except Exception as exc:
        logger.setup().error("Feature 04 signal persistence failed: %s", exc)
        errors.append(str(exc))
        written = 0
    status = "error" if not rows else ("partial" if errors else "ok")
    if args.sink in ("db", "both"):
        try:
            storage.log_run(f"feature04:signals:{args.group}", status, written, errors)
        except Exception as exc:
            logger.setup().error("Could not write Feature 04 signal run log: %s", exc)
            return 2
    return 2 if not rows else 0


if __name__ == "__main__":
    sys.exit(main())
