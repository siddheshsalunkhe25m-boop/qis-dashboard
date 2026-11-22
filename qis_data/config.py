"""Central settings for the QIS data layer. Everything tunable lives here."""

BASE_URL = "https://www.screener.in"

# A normal desktop-browser User-Agent. Screener serves the same public HTML to it.
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
DEFAULT_HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-IN,en;q=0.9",
}

# Politeness and robustness
MIN_INTERVAL_SEC = 1.0          # at most 1 request per second, retries included
TIMEOUT_SEC = 30
MAX_RETRIES = 3                 # extra attempts after the first one
BACKOFF_BASE_SEC = 2.0          # 2s, 4s, 8s (+ jitter); Retry-After is honoured
RETRY_STATUSES = {429, 500, 502, 503, 504}
# 403 = login-only data (e.g. "Other Expenses %" schedule); 404 = no such page.
NO_RETRY_STATUSES = {403, 404}

# Staleness for refresh()
STALE_AFTER_DAYS = 7            # fundamentals: refetch companies older than this
PRICE_STALE_AFTER_DAYS = 1

# Expandable rows ("schedules") to fetch, by page section. Only parents that the
# page actually shows as expandable are requested, so lender layouts simply skip
# the ones they lack (e.g. banks have no expandable "Borrowings").
SCHEDULE_PARENTS = {
    "profit-loss": ["Expenses", "Other Income", "Net Profit"],
    "balance-sheet": ["Borrowings", "Other Liabilities", "Fixed Assets", "Other Assets"],
    "cash-flow": [
        "Cash from Operating Activity",
        "Cash from Investing Activity",
        "Cash from Financing Activity",
    ],
}
# A schedule child that is itself expandable (e.g. "Material Cost %" ->
# Raw Materials %, Change in Inventory %) is fetched one level deeper, except
# these, which Screener returns 403 for without a login.
RESTRICTED_SCHEDULES = {"Other Expenses %"}

# If the consolidated page's latest annual year is older than this many years before the
# current calendar year (e.g. COLPAL: consolidated stops at 2010), use the standalone page.
STALE_CONSOLIDATED_YEARS = 2

# Price history from Screener's own chart API (public, no login).
CHART_QUERY = "Price-DMA50-DMA200-Volume"
CHART_DAYS = 3650

# NSE industry label that marks financial companies in the Nifty 200 CSV.
NSE_FINANCIAL_INDUSTRY = "Financial Services"
