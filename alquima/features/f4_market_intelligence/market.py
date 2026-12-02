"""Yahoo Finance snapshots for the Feature 04 macro instruments."""
import logging
from datetime import timezone

import pandas as pd

from alquima import config
from alquima.common.timeutil import now_utc

log = logging.getLogger("alquima.f04.market")

MARKET_UNITS = {
    "US10Y": "Yahoo ticker-native ^TNX index points",
    "DXY": "index_points",
    "USOIL": "USD_per_barrel",
    "UKOIL": "USD_per_barrel",
}


def _utc_datetime(value):
    stamp = pd.Timestamp(value)
    if stamp.tzinfo is None:
        stamp = stamp.tz_localize("UTC")
    else:
        stamp = stamp.tz_convert("UTC")
    return stamp.to_pydatetime()


def _change(current, reference):
    if reference is None or pd.isna(reference) or float(reference) == 0:
        return None, None
    absolute = float(current) - float(reference)
    return absolute, absolute / float(reference) * 100


def collect_market_snapshots(now=None, ticker_factory=None):
    """Fetch all requested instruments; per-symbol failures are logged and skipped."""
    if not config.F04_YAHOO_AUTHORIZED:
        raise RuntimeError(
            "Yahoo automated access is disabled; set YAHOO_FINANCE_AUTHORIZED=true "
            "only when the account has permission for this use."
        )
    if ticker_factory is None:
        import yfinance as yf
        ticker_factory = yf.Ticker
    collected_at = (now or now_utc()).astimezone(timezone.utc)
    rows = []
    for instrument, ticker in config.F04_YF_TICKERS.items():
        try:
            asset = ticker_factory(ticker)
            daily = asset.history(period="1mo", interval="1d", auto_adjust=False)
            if daily is None or daily.empty or "Close" not in daily:
                raise ValueError("Yahoo Finance returned no daily close data")
            daily = daily.dropna(subset=["Close"])
            if daily.empty:
                raise ValueError("Yahoo Finance returned no valid daily close data")

            intraday = asset.history(period="5d", interval="15m", auto_adjust=False)
            intraday = intraday.dropna(subset=["Close"]) if (
                intraday is not None and not intraday.empty and "Close" in intraday
            ) else pd.DataFrame()
            last_daily = daily.iloc[-1]
            latest = float(intraday.iloc[-1]["Close"]) if not intraday.empty else float(last_daily["Close"])
            market_at = _utc_datetime(
                intraday.index[-1] if not intraday.empty else daily.index[-1]
            )
            latest_bar = intraday.iloc[-1] if not intraday.empty else last_daily
            previous_close = float(daily.iloc[-2]["Close"]) if len(daily) > 1 else None
            week_reference = float(daily.iloc[-6]["Close"]) if len(daily) >= 6 else None
            day_change, day_pct = _change(latest, previous_close)
            week_change, week_pct = _change(latest, week_reference)

            rows.append({
                "instrument": instrument,
                "ticker": ticker,
                "unit": MARKET_UNITS[instrument],
                "latest_value": latest,
                "previous_close": previous_close,
                "day_high": None if pd.isna(last_daily.get("High")) else float(last_daily["High"]),
                "day_low": None if pd.isna(last_daily.get("Low")) else float(last_daily["Low"]),
                "change_abs": day_change,
                "change_pct": day_pct,
                "change_1d_abs": day_change,
                "change_1d_pct": day_pct,
                "change_1w_abs": week_change,
                "change_1w_pct": week_pct,
                "market_at": market_at,
                "collected_at": collected_at,
                "source": "Yahoo Finance",
                "raw_data": {
                    "daily_bar_at": _utc_datetime(daily.index[-1]).isoformat(),
                    "intraday_bar_at": market_at.isoformat(),
                    "interval": "15m" if not intraday.empty else "1d",
                    "latest_bar": {
                        field: None if pd.isna(latest_bar.get(field)) else float(latest_bar[field])
                        for field in ("Open", "High", "Low", "Close", "Volume")
                        if field in latest_bar
                    },
                    "daily_bar": {
                        field: None if pd.isna(last_daily.get(field)) else float(last_daily[field])
                        for field in ("Open", "High", "Low", "Close", "Volume")
                        if field in last_daily
                    },
                },
            })
            log.info("OK   %s (%s)", instrument, ticker)
        except Exception as exc:
            log.error("FAIL %s (%s): %s", instrument, ticker, exc)
    return rows


def main(argv=None):
    import argparse
    import sys

    parser = argparse.ArgumentParser(description="Feature 04 macro market snapshots")
    parser.add_argument("--sink", choices=("csv", "db", "both"), default="csv")
    args = parser.parse_args(argv)
    from alquima.common import logger
    logger.setup()

    if args.sink in ("db", "both") and not config.DATABASE_URL:
        logger.setup().error("DATABASE_URL is not set")
        return 1
    try:
        rows = collect_market_snapshots()
    except Exception as exc:
        logger.setup().error("Feature 04 market collection unavailable: %s", exc)
        if args.sink in ("db", "both"):
            try:
                from . import storage
                storage.log_run("feature04:market", "error", 0, [str(exc)])
            except Exception as log_exc:
                logger.setup().error("Could not write Feature 04 market run log: %s", log_exc)
        return 1

    from . import storage
    errors = [] if len(rows) == len(config.F04_YF_TICKERS) else ["one or more Yahoo symbols failed"]
    try:
        written = storage.persist(rows, "market", args.sink)
    except Exception as exc:
        logger.setup().error("Feature 04 market persistence failed: %s", exc)
        errors.append(str(exc))
        written = 0
    status = "error" if not rows else ("partial" if errors else "ok")
    if args.sink in ("db", "both"):
        try:
            storage.log_run("feature04:market", status, written, errors)
        except Exception as exc:
            logger.setup().error("Could not write Feature 04 market run log: %s", exc)
            return 2
    return 2 if not rows or (errors and written == 0) else 0


if __name__ == "__main__":
    import sys
    sys.exit(main())
