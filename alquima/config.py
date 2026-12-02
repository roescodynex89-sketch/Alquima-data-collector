"""Central settings + constants. Secrets come from environment (.env locally, GitHub Secrets in Actions)."""
import os

try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:
    pass

FRED_KEY = os.getenv("FRED_API_KEY", "")
DATABASE_URL = os.getenv("DATABASE_URL", "")
OUT_DIR = os.getenv("OUT_DIR", "output")
os.makedirs(OUT_DIR, exist_ok=True)

FRED_BASE = "https://api.stlouisfed.org/fred"

FF_URLS = [
    "https://nfs.faireconomy.media/ff_calendar_thisweek.json",
    "https://nfs.faireconomy.media/ff_calendar_nextweek.json",
]
FF_CACHE = os.path.join(OUT_DIR, "ff_cache.json")   # moves to a DB table in the DB step
FF_CACHE_DAYS = 90          # keep seen events this long
LATEST_MAX_AGE_DAYS = 45    # a past event older than this is not "the latest release"
FF_FIELDS = ("title", "country", "date", "impact", "forecast", "previous", "actual")

# 2026 FOMC decision days (second day of each meeting, 2:00pm ET). Verify on federalreserve.gov.
FOMC_DECISION_DATES = [
    "2026-01-28", "2026-03-18", "2026-04-29", "2026-06-17",
    "2026-07-29", "2026-09-16", "2026-10-28", "2026-12-09",
]

# FRED release ids used only for next-release dates (countdown)
RELEASE_IDS = {"CPI": 10, "NFP": 50, "UNRATE": 50, "CORE_PCE": 54, "BALANCE_SHEET": 20, "M2": 21}
# Usual release time (New York wall clock) when we only know the date
RELEASE_TIME_NY = {"CPI": (8, 30), "CORE_PCE": (8, 30), "NFP": (8, 30), "UNRATE": (8, 30),
                   "BALANCE_SHEET": (16, 30), "M2": (16, 30)}

# ForexFactory title -> our indicator (USD only). Core PCE m/m removed on purpose:
# These indicators report month M in month M+1. A forecast is only paired with the latest actual
# when the event happened in the month after the actual's reference month. This stops a
# new release's forecast being paired with the old actual before FRED has updated.
FF_REF_LAG_MONTHS = {"CPI": 1, "CORE_PCE": 1, "NFP": 1, "UNRATE": 1}

# ForexFactory title -> our indicator (USD only). Core PCE is usually listed as m/m only; the
# collector converts that m/m forecast into an implied YoY (see forecast_ff.mm_to_yoy).
FF_MAP = {
    "CPI": ["CPI y/y"],
    "CORE_PCE": ["Core PCE Price Index y/y", "Core PCE Price Index m/m"],  # FF usually lists only m/m
    "NFP": ["Non-Farm Employment Change"],
    "UNRATE": ["Unemployment Rate"],
    "FEDFUNDS": ["Federal Funds Rate"],
}

YF_TICKERS = {
    "US10Y": "^TNX",
    "DXY": "DX-Y.NYB",
    "BTC": "BTC-USD",
    "MSTR": "MSTR",
    "STRC": "STRC",
}


# ---- Card 5 (News Brief / Multi-LLM Fallback) ----



GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")

GEMINI_MODEL = os.getenv(
    "GEMINI_MODEL",
    "gemini-3.8-flash",
)

# Provider priority: successful Qwen first.
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY", "")
LLM_TIMEOUT = 120

LLM_TIMEOUT = 90
LLM_RETRY_DELAYS = (0, 5)

SLOT_HOURS = 12
SUMMARY_KEEP_DAYS = 7

NEWS_PER_FEED = 15
NEWS_MAX_PER_CATEGORY = 20


# ---- Feature 04 (Crypto Market Intelligence)
F04_YAHOO_AUTHORIZED = os.getenv("YAHOO_FINANCE_AUTHORIZED", "").lower() == "true"
BINANCE_BASE = "https://fapi.binance.com"
BINANCE_SPOT_BASE = "https://api.binance.com"
BINANCE_SYMBOL = os.getenv("BINANCE_FUTURES_SYMBOL") or "BTCUSDT"
BGEOMETRICS_BASE = "https://api.bitcoin-data.com/v1"
BGEOMETRICS_API_KEY = os.getenv("BGEOMETRICS_API_KEY", "")
FARSIDE_FLOW_URL = os.getenv("FARSIDE_FLOW_URL", "")
X_BEARER_TOKEN = os.getenv("X_BEARER_TOKEN", "")
X_CONTENT_COMPLIANCE_ENABLED = os.getenv(
    "X_CONTENT_COMPLIANCE_ENABLED", ""
).lower() == "true"
OPENROUTER_MODEL = (
    os.getenv("OPENROUTER_MODEL") or "nvidia/nemotron-3-ultra-550b-a55b:free"
)
OPENROUTER_FALLBACK_MODEL = os.getenv("OPENROUTER_FALLBACK_MODEL", "")
F04_LLM_TIMEOUT = int(os.getenv("F04_LLM_TIMEOUT", "90"))
F04_LLM_RETRY_DELAYS = (1, 3)
F04_NEWS_PER_FEED = int(os.getenv("F04_NEWS_PER_FEED", "20"))

F04_YF_TICKERS = {
    "US10Y": "^TNX",
    "DXY": "DX-Y.NYB",
    "USOIL": "CL=F",
    "UKOIL": "BZ=F",
}
