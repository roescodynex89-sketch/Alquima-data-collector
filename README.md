# Alquima Data Collector

The Alquima data collector gathers, normalizes, and stores the source data used by the Feature 03 dashboard. It is a Python batch collector, not a public API service. The collector is responsible for external-data retrieval and raw derived fields; front-end and back-end teams can consume the PostgreSQL tables/views or the CSV files without running the collectors themselves.

Bullish/bearish scoring and dashboard signals belong to the Express back end, not this repository.

## Project structure

```text
alquima/
├── config.py                         # Environment variables and collector constants
├── db.py                             # PostgreSQL/Neon connection and run logging
├── common/
│   ├── http.py                       # Shared HTTP session and retry behavior
│   ├── logger.py                     # Console and output/collector.log logging
│   └── timeutil.py                   # UTC, New York time, and countdown helpers
├── features/f3_dashboard/
│   ├── macro/
│   │   ├── run.py                    # Card 1-3 entry point
│   │   ├── fred.py                   # FRED observations and release calendars
│   │   ├── forecast_ff.py            # ForexFactory forecasts and cache
│   │   ├── indicators.py             # Indicator calculations
│   │   └── market_yahoo.py           # Yahoo market snapshots
│   └── news/
│       ├── run.py                    # Card 5 entry point
│       ├── sources.py                # RSS feed configuration
│       ├── fetch.py                  # Feed retrieval and normalization
│       ├── slots.py                  # 12-hour slot lifecycle
│       ├── llm_summary.py            # Groq/Gemini summarization
│       └── store.py                  # CSV-memory or PostgreSQL storage
├── features/f4_market_intelligence/  # Feature 04 raw crypto market-intelligence collectors
│   ├── market.py                     # Yahoo macro snapshots
│   ├── signals.py                    # Binance, BGeometrics and raw retail signals
│   ├── content.py                    # Crypto NEWS and official X API collection
│   ├── summary.py                    # OpenRouter daily summaries
│   └── storage.py                    # Feature 04 CSV and Neon persistence
├── sinks/
│   ├── csv_sink.py                   # Writes CSV snapshots
│   └── db_sink.py                    # Upserts macro and market rows
sql/
├── schema.sql                        # Macro, market, cache, and run-history schema
├── news_schema.sql                   # Raw news and AI-summary schema
└── feature04_schema.sql              # Feature 04 snapshots/signals/content/summaries
.github/workflows/
├── f3-indicators.yml                 # Indicators: every 3 hours
├── f3-market.yml                     # Market: every 30 minutes
├── f3-news.yml                       # News: every hour
├── f04-market.yml                    # Market snapshots: every 15 minutes weekdays
├── f04-derivatives-onchain.yml       # Binance: every 4 hours; daily on-chain calls
├── f04-news.yml                      # NEWS and X: every hour
└── f04-daily-summary.yml             # Daily summary: 12:00 UTC
tests/test_macro_offline.py             # Offline macro smoke test
legacy/collector.py                      # Legacy single-file implementation; reference only
```

## Data collection

### Macro indicators: Cards 1-3

The macro collector combines FRED economic series, ForexFactory forecasts, and a 2026 FOMC date list.

| Indicator | Source | Produced fields |
|---|---|---|
| CPI | FRED `CPIAUCSL` | Year-over-year actual, previous, forecast, release date |
| CORE_PCE | FRED `PCEPILFE` | Year-over-year actual, previous, forecast, release date |
| NFP | FRED `PAYEMS` | Month-over-month change, previous, average of last 3 months |
| UNRATE | FRED `UNRATE` | Actual, previous, forecast, minimum of previous 12 months, Sahm gap and trigger |
| FEDFUNDS | FRED `FEDFUNDS`, `DFF`, `DGS2` | Policy/daily rate, 2-year yield spread, FOMC expectation proxy |
| BALANCE_SHEET | FRED `WALCL` | 4-week change, previous 4-week change, QE/QT status |
| M2 | FRED `M2SL` | Latest level, year-over-year change, 3-month change |

`forecast_ff.py` fetches the current and next-week USD calendar. It can preserve a previously seen forecast in the ForexFactory cache, then match it to the latest historical event and the next scheduled event. If no forecast is available, the collector uses the latest previous actual with low confidence. The Fed expectation values (`CUT`, `HOLD`, or `HIKE`) are spread-based proxies; they are not CME FedWatch probabilities.

### Market snapshot

The market collector reads one month of daily Yahoo Finance history and stores one snapshot per symbol:

| Dashboard name | Ticker |
|---|---|
| US10Y | `^TNX` |
| DXY | `DX-Y.NYB` |
| BTC | `BTC-USD` |
| MSTR | `MSTR` |
| STRC | `STRC` |

Each record includes the latest close and date, previous close, one-day and one-week changes in absolute and percentage terms, and a one-week rising/falling trend.

### News brief: Card 5

The news pipeline runs hourly:

1. Retrieve the configured RSS feeds from crypto, US macro, crypto-stock, regulation, and geopolitics sources.
2. Remove HTML and RSS formatting, normalize timestamps, and de-duplicate articles by link.
3. Assign articles to UTC 12-hour slots (`00:00` or `12:00`).
4. Use the current slot and any unfinished previous slot for summarization.
5. Classify each article as relevant or irrelevant and sentiment as `BULLISH`, `BEARISH`, or `NEUTRAL`.
6. Generate concise sections for Fed/macro, crypto/MSTR, law/geopolitics, and Bitcoin impact.
7. Finalize ended slots, delete their raw article rows, and prune summaries older than seven days.

Gemini and Groq are supported. The configured provider priority is Groq Qwen, two Groq GPT OSS models, then Gemini. Providers without API keys are skipped. A provider failure triggers retries and then sequential fallback to the next provider. If all providers fail, raw articles remain available for a later retry.

## Running locally

### Requirements

- Python 3.12 or compatible
- A FRED API key for indicator collection
- `DATABASE_URL` for PostgreSQL/Neon storage
- Gemini and/or Groq keys for generated news summaries

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

Create a local `.env` file from the values below. Do not commit real credentials.

```dotenv
FRED_API_KEY=
DATABASE_URL=
GEMINI_API_KEY=
GEMINI_MODEL=
GROQ_API_KEY=
OUT_DIR=output
```

### Macro collector

```bash
# Indicators and market data as CSV
python -m alquima.features.f3_dashboard.macro.run --sink csv

# All macro data to Neon/PostgreSQL
python -m alquima.features.f3_dashboard.macro.run --sink db

# CSV and database
python -m alquima.features.f3_dashboard.macro.run --sink both

# One part only
python -m alquima.features.f3_dashboard.macro.run --sink csv --part indicators
python -m alquima.features.f3_dashboard.macro.run --sink csv --part market
```

Expected CSV output:

```text
output/
├── indicators.csv
├── market.csv
├── news_raw.csv
├── news_slot_summaries.csv
├── ff_cache.json
└── collector.log
```

The local `--sink csv` mode is useful for dry runs and is not the source of truth for dashboard data. It does not write news to PostgreSQL.

### News collector

```bash
# Fetch and summarize; write preview CSV files
python -m alquima.features.f3_dashboard.news.run --sink csv

# Fetch, summarize, and store in PostgreSQL
python -m alquima.features.f3_dashboard.news.run --sink db
```

When neither a Gemini nor a Groq key is set, the news runner stores raw news but does not create an AI summary.

### Database setup

```bash
# Test the PostgreSQL/Neon connection
python -m alquima.db --ping

# Apply macro, market, forecast-cache, and run-history tables/views
python -m alquima.db --init

# Apply news tables
psql "$DATABASE_URL" -f sql/news_schema.sql
```

The database scripts are designed to be safely re-run.

## Database contract

Back-end consumers should use the convenience views and latest-row indexes where possible.

| Object | Purpose |
|---|---|
| `macro_latest` | Latest row for each macro indicator |
| `macro_indicators` | Historical indicator records; newest per indicator via `collected_at` |
| `market_latest` | Latest snapshot for each market symbol |
| `market_prices` | Market history; market rows older than 90 days are pruned |
| `ff_events_cache` | Recently observed ForexFactory USD events |
| `collector_runs` | Collector status, row count, and error summary for stale-data checks |
| `news_slot_summaries` | One AI market brief per 12-hour slot |
| `news_raw` | Raw articles during the active retention window |

Important back-end behavior:

- Macro and market writes use `(indicator, collected_at)` or `(name, collected_at)` unique keys. Re-running the same collection does not duplicate rows.
- `countdown` is intentionally not stored. Calculate it from `next_release` because it becomes stale.
- Market history is retained for 90 days.
- News summaries are retained for seven days. Raw news is deleted after the slot is finalized.
- News timestamps are UTC. Slot starts are `00:00` and `12:00` UTC.
- `forecast_confidence` is `high` for a ForexFactory forecast and `low` when the previous actual is used as a fallback.
- `collector_runs.status` is `ok`, `partial`, or `error`.

## Automation

GitHub Actions run the collectors using the repository secrets:

```text
FRED_API_KEY
DATABASE_URL
GEMINI_API_KEY
GROQ_API_KEY
```

The workflows run on:

- Indicators: every 3 hours
- Market: every 30 minutes
- News: every hour

Each workflow writes directly to Neon/PostgreSQL and has concurrency protection to prevent overlapping runs for the same job.

## Tests

Run the offline macro smoke test from the repository root:

```bash
OUT_DIR=/tmp/alquima-test python tests/test_macro_offline.py
```

The test mocks FRED, ForexFactory, and Yahoo Finance, verifies expected CSV row counts, and checks key derived fields.

## Feature 04: Crypto Market Intelligence

Feature 04 stores raw source observations only. It does not produce market scores,
Bullish/Bearish/Neutral verdicts, or market-cycle phases. Express owns those
business decisions.

### Database setup

Apply the base schema and the Feature 04 additive schema once after setting `DATABASE_URL`:

```bash
python -m alquima.db --init
python -m alquima.db --init-feature04
```

### Local runs

```bash
# Requires authorized Yahoo automated-data access; CSV is written to OUT_DIR.
YAHOO_FINANCE_AUTHORIZED=true python -m alquima.features.f4_market_intelligence.market --sink csv

# Public Binance market-data endpoints + Alternative.me and Google Trends RSS.
python -m alquima.features.f4_market_intelligence.signals --sink csv --group derivatives

# BGeometrics daily observations and, only when configured, an authorized Farside CSV.
python -m alquima.features.f4_market_intelligence.signals --sink csv --group onchain

# RSS NEWS and public X posts (X remains disabled unless compliance is configured).
python -m alquima.features.f4_market_intelligence.content --sink csv

# Synchronize stored X posts against official X compliance events (database required).
python -m alquima.features.f4_market_intelligence.x_compliance

# Summarize the preceding 24 hours from the saved Feature 04 content CSV.
python -m alquima.features.f4_market_intelligence.summary --sink csv
```

Use `--sink db` or `--sink both` to persist to Neon. CSV datasets are written as
`feature04_market.csv`, `feature04_signals.csv`, `feature04_content.csv`, and
`feature04_daily_summary.csv` under `OUT_DIR`.

### Sources and availability

| Data | Endpoint / collection method | Notes |
|---|---|---|
| US10Y, DXY, USOIL, UKOIL | Yahoo Finance via the existing `yfinance` dependency | `yfinance` is an unofficial wrapper, and Yahoo restricts automated use. Feature 04 refuses to collect unless `YAHOO_FINANCE_AUTHORIZED=true`; set it only if the account has permission. |
| Funding, open interest, futures premium, taker buy/sell volume | Binance USD-M Futures REST: `/fapi/v1/fundingRate`, `/fapi/v1/openInterest`, `/fapi/v1/premiumIndex`, `/futures/data/takerlongshortRatio`; Spot REST `/api/v3/ticker/price` | Public market-data calls; collector uses one result per endpoint and compares futures mark price with Binance spot last price for the premium. Binance endpoint documentation publishes request weights/limits; keep the low-frequency schedule. |
| MVRV Z-Score, NUPL | BGeometrics `/v1/mvrv-zscore`, `/v1/nupl` | Free plan: 10 requests/hour and 15/day. Metrics are daily; unauthenticated access omits the latest seven days. `BGEOMETRICS_API_KEY` enables the subscribed access available to that account. |
| Fear & Greed | `https://api.alternative.me/fng/` | Public JSON observations include value, classification, Unix timestamp and update time. |
| Google Trends | `https://trends.google.com/trending/rss?geo=US` | This is the public trending-search RSS, not a query-based Trends index. Only crypto-related terms in the returned feed are stored; no search-interest score is inferred. |
| BTC ETF flow | Optional `FARSIDE_FLOW_URL` CSV | Farside’s public HTML table is reachable, but no official machine-readable API or scraping permission was verified. The collector does not scrape it. Configure only an authorized CSV endpoint with `Date` and `Total` columns; otherwise the run is explicitly partial. |
| Crypto NEWS | CoinDesk, Cointelegraph, The Block, Decrypt, Bitcoin Magazine RSS and Google News RSS for `site:coinmarketcap.com crypto` | RSS availability was checked; each failed feed is logged independently. |
| Public X content | Official X API v2 recent search, `/2/tweets/search/recent` | Requires an approved developer app and `X_BEARER_TOKEN`; only the most recent seven days are searchable, and X access may be billable under the account’s current plan. No RSSHub/Nitter fallback is used. |
| X content compliance | Official X API v2 compliance jobs, `/2/compliance/jobs` | Collection is disabled unless `X_CONTENT_COMPLIANCE_ENABLED=true`. The daily workflow submits stored Post IDs, applies delete/rehydrate events, and regenerates affected saved summaries. Enable only for an approved use case with the official API access required for compliance jobs. |
| Daily summary | OpenRouter `/api/v1/chat/completions` | Default model ID `nvidia/nemotron-3-ultra-550b-a55b:free` was verified in the OpenRouter model catalog. Set a different model or a fallback using the variables below. |

### Feature 04 environment

```dotenv
DATABASE_URL=
OUT_DIR=output
YAHOO_FINANCE_AUTHORIZED=false
BINANCE_FUTURES_SYMBOL=BTCUSDT
BGEOMETRICS_API_KEY=
FARSIDE_FLOW_URL=
X_BEARER_TOKEN=
X_CONTENT_COMPLIANCE_ENABLED=false
OPENROUTER_API_KEY=
OPENROUTER_MODEL=nvidia/nemotron-3-ultra-550b-a55b:free
OPENROUTER_FALLBACK_MODEL=
F04_LLM_TIMEOUT=90
F04_NEWS_PER_FEED=20
```

GitHub Actions also needs matching repository secrets/variables. The Feature 04
workflows run market snapshots every 15 minutes on weekdays, derivatives every
four hours, on-chain signals daily, NEWS/X hourly, X compliance daily at 10:30 UTC,
and summaries daily at 12:00 UTC. Configure `X_CONTENT_COMPLIANCE_ENABLED` as a
repository secret with value `true` only when the approved X app and compliance
workflow are ready; otherwise X ingestion is explicitly skipped. Existing Feature 03
workflows and collectors remain separate and unchanged. Collector failures are
recorded in `collector_runs` as `partial` or `error`; missing sources are not
replaced with generated or default observations.
