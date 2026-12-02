"""Verified Feature 04 news feed configuration."""
from urllib.parse import quote_plus


_GOOGLE_NEWS = "https://news.google.com/rss/search?q={query}&hl=en-US&gl=US&ceid=US:en"


def google_news(query):
    return _GOOGLE_NEWS.format(query=quote_plus(query))


NEWS_FEEDS = (
    ("CoinDesk", "https://www.coindesk.com/arc/outboundfeeds/rss/"),
    ("Cointelegraph", "https://cointelegraph.com/rss"),
    ("The Block", "https://www.theblock.co/rss.xml"),
    ("Decrypt", "https://decrypt.co/feed"),
    ("Bitcoin Magazine", "https://bitcoinmagazine.com/feed"),
    ("Google News: CoinMarketCap", google_news("site:coinmarketcap.com crypto")),
)

X_ACCOUNTS = (
    "WatcherGuru", "lookonchain", "AltcoinDailyio", "whale_alert", "glassnode",
    "FarsideUK", "tier10k", "Cointelegraph", "WuBlockchain", "rektcapital",
)
