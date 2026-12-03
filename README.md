# QIS: data layer (Screener.in → SQLite) and Quality Inflection Score engine

Data layer for the **Quality Inflection Score (QIS)** tool: an investor / portfolio-manager
screen over the Nifty 200 for companies whose earnings quality is improving while the
price has not caught up. `qis_data` **collects, caches and audits** the data; `qis_engine` computes the
scores and writes the calculation workbook; `dashboard/` is the Streamlit app for a portfolio manager;
`qis_ai` is the optional AI layer (Anthropic API, number-checked and logged – see `AI_LAYER.md`).

## Quick start

```bash
pip install requests beautifulsoup4 lxml pandas        # required
pip install pyarrow yfinance                           # optional (parquet export, Yahoo prices)

python -m qis_data refresh                    # fetch every Nifty 200 company not yet cached (~45 min)
python -m qis_data refresh                    # later: refetches only stale (>7 days), failed or partial ones
python -m qis_data refresh --symbols TCS INFY --force
python -m qis_data refresh --yfinance         # also try Yahoo daily OHLCV (optional; ignored if blocked)
python -m qis_data status                     # one line per company: tag, status, years, basis
python -m qis_data export --out exports/      # facts_long / companies / prices / audit_log as CSV + parquet
python tools/run_test.py                      # 10-company live test → test_report.md
python tools/test_transport.py                # offline tests: retries, rate limit, refresh logic
```

In Python:

```python
from qis_data import DataLayer
dl = DataLayer("qis.db", "data/ind_nifty200list.csv")
dl.refresh()                       # stale-only
df = dl.long(annual_only=True)     # tidy: symbol, fiscal_year, line_item, value, ...
px = dl.prices(metric="Price")     # Screener price history
```

Once `qis.db` exists, `long()`, `prices()`, `companies()` and `audit()` read only from the
local cache, so the app works offline.

## QIS engine (`qis_engine/`)

Scores non-financial companies on the Quality Inflection Score. Method, formulas and proxies: **QIS_METHOD.md**.

```bash
python -m qis_engine --db qis.db                          # -> qis_scores.csv (+ class counts)
python -m qis_engine --db qis.db --xlsx QIS_calculation.xlsx
python -m qis_engine --db qis.db --w-level 0.4 --w-traj 0.4 --w-gap 0.2 --beneish-threshold -1.78
python -m qis_engine --db qis.db --explain TCS            # line items -> ratios -> pillars -> class
python -m pytest tests/                                   # formulas vs course worked examples
python tools/crosscheck_workbook.py --db qis.db           # workbook formulas == Python, cell by cell
```

**Lender variant (QIS-L)** for banks / NBFCs: `qis_engine/lender.py` (see VALIDATION_REPORT.md §1 for the ratio set and
its limitations). **Validation:** `python tools/run_validation.py --db qis.db --out validation` runs the point-in-time
back-test, weight sensitivity, lender scores and case studies (ZEEL, Coffee Day, Kore Digital vs Wipro, HCL Tech);
results and bias register in **VALIDATION_REPORT.md**.

Every `Config` field (weights, windows, thresholds) is a command-line flag and a yellow cell on the
workbook's Config sheet.

## Dashboard (Streamlit)

```bash
pip install -r requirements.txt
streamlit run dashboard/app.py          # or double-click run_dashboard.bat (Windows) / run_dashboard.sh
```

Opens at http://localhost:8501. Pages:

* **Overview** (landing):
  * one-line purpose and headline counts;
  * **What to do now**: investigate first, avoid or re-check, main risks;
  * the evidence caveat;
  * a **Level × Trajectory scatter** (bubble = Re-rating Gap; click a point to load it);
  * the **Top-10 Emerging Quality shortlist** and the **Avoid list**;
  * Watchlist / Deep-dive / Avoid buttons.
* **Company drill-down** (`/company?symbol=TCS` links work):
  * 5-year trend of the five quality ratios against the universe median;
  * Integrity Gate checks with values and thresholds, red flags, Beneish components;
  * valuation against own history and sector;
  * source line items, plus a downloadable calculation trace.
* **Company drill-down › AI explanation & memo**: "Why did quality change?" and a one-page memo.
* **AI analyst**:
  * plain-English screening ("emerging quality in capital goods"): the model writes a filter, Python runs it;
  * explanations and memos for any company;
  * an anomaly scan across the universe (Python rules) with a written briefing;
  * the AI-usage log, with downloads of the appendix (.md), the call log (.xlsx) and the raw .jsonl.

  Every number in AI text is checked against the data before it is shown. Without `ANTHROPIC_API_KEY`
  the same features return template text. Details: `AI_LAYER.md`.
* **Banks & NBFCs**: QIS-L with its limitations stated.
* **My actions**: saved in `dashboard/actions.json`; alerts when a Watchlist or Deep-dive company fails the Gate.
* **Method & evidence**: formula summary, validation results, downloads.
* **Sidebar**:
  * data timestamp and source;
  * **Refresh live data**: stale companies, one company, or everything;
  * sector and market-cap filters;
  * model settings: weights, Beneish −2.22 / −1.78, Beneish hard / soft;
  * AI status: model or template mode;
  * downloads: calculation workbook, scores CSV.

**Offline-safe.** The app opens from `dashboard/snapshot/bundle.pkl` and re-scores `qis.db` only when the database
is newer. If re-scoring fails it keeps the snapshot and says so. Refresh first checks whether Screener.in is
reachable; if it isn't, nothing changes. During a refresh, `qis.db` is backed up and restored if every fetch fails.
The calculation workbook download is rebuilt on request when the data changes; it is recalculated with LibreOffice
if installed, otherwise Excel calculates it on open.

## What is fetched per company (≈12–13 requests, 1 per second)

| Request | URL | Gives |
|---|---|---|
| Page | `/company/{SYM}/consolidated/` (→ `/company/{SYM}/` only if 404) | #profit-loss, #balance-sheet, #cash-flow, #ratios, #quarters, #shareholding (quarterly + yearly), #top-ratios, company id |
| Schedules | `/api/company/{id}/schedules/?parent=…&section=…[&consolidated=]` | Expenses, Other Income, Net Profit, Borrowings, Other Liabilities, Fixed Assets, Other Assets, Cash from Operating / Investing / Financing Activity, and nested Material Cost % |
| Price chart | `/api/company/{id}/chart/?q=Price-DMA50-DMA200-Volume&days=3650` | ~10y price, 50/200 DMA, volume, delivery % (weekly points) |

All anonymous: no login, no cookies.

## Verified Screener behaviour (22 Nov 2026, in a browser)

1. **The `consolidated` flag is presence-based.** `&consolidated=`, `=true`, `=false` and `=0` all
   return consolidated figures; only leaving the parameter out returns standalone
   (TCS trade receivables, Mar 2025: 59,046 vs 51,767). The code sends `consolidated=` exactly
   when Screener's own JS does (consolidated page with `data-consolidated="true"`) and never sends `=false`.
2. **No 404 when consolidated figures are missing.** `/consolidated/` returns 200 with standalone
   numbers and an "(S)" marker on each such column header (IRFC: all columns). Columns can be mixed
   (VAML: "Mar 2025 (S)", "Mar 2026"). **Basis is stored per value** (`basis` column).
3. **Lender layout.** Banks, NBFCs, HFCs, IRFC, PFC and REC show Revenue / Interest / Financing Profit,
   Deposits / Borrowing, and a ratios table with only ROE %. There are no Inventories in Other Assets.
4. **Schedule JSON** mixes metadata keys (`setAttributes`, `tooltips`, `isExpandable`) with the
   period keys; these are filtered out. The **Expenses split is reported as % of sales**, with the ₹ Cr
   figure only in the tooltip. Both are stored: `Material Cost %` (pct) and `Material Cost` (inr_cr).
5. **Login-only:** the `Other Expenses %` breakdown (power, selling, admin) returns **403**.
   So there is no SG&A split; Beneish SGAI needs total "Other Expenses" as a proxy.
6. **Stale consolidated pages.** Some companies' consolidated statements stop years ago (COLPAL: 2006–2010)
   while standalone figures are current. If the consolidated page's latest year is more than
   `STALE_CONSOLIDATED_YEARS` (2) years old, the standalone page is used instead (same rule in the capture script).
7. **Year-end changes** (e.g. Dec → Mar): the year-end month is taken from the most recent columns; older
   columns on the previous calendar are typed `interim` and excluded from annual data.
8. Balance sheets carry a trailing half-year column (e.g. Sep 2026) and the P&L a `TTM` column.
   Both are kept and typed `interim` / `ttm`, so `annual_only=True` excludes them.

## Financial tag (`companies.fin_tag`)

| Tag | Rule | Examples |
|---|---|---|
| `financial_lender` | Screener lender layout ("Financing Profit" row or "Deposits") | HDFCBANK, BAJFINANCE, IRFC |
| `financial_other` | NSE industry = Financial Services, normal layout | LICI, HDFCAMC, BSE, MCX, PAYTM |
| `non_financial` | everything else | TCS, RELIANCE |

Lenders have no inventory or trade-receivable lines that mean anything. Exclude them, or use a separate
model, for Beneish / accrual / working-capital measures.

## Output: tidy long format (`facts` table / `facts_long.csv`)

| column | meaning |
|---|---|
| `symbol`, `company_name`, `fin_tag`, `nse_industry` | company keys and tags |
| `statement` | profit-loss, balance-sheet, cash-flow, ratios, quarters, shareholding, top-ratios |
| `parent` | '' for page rows; the expandable row for schedule children (e.g. `Other Assets`) |
| `line_item` | Screener's label (e.g. `Trade receivables`, `Fixed assets purchased`) |
| `fiscal_year` | FY of the period end: `Mar 2025` → 2025; `Dec 2025` (ABB) → 2025; `Sep 2026` half-year of a March company → 2027 |
| `period_label`, `period_end`, `period_type`, `period_months` | `Mar 2025` / 2025-03-31 / annual \| interim \| ttm \| quarter \| snapshot |
| `basis` | consolidated \| standalone (per value) |
| `value`, `unit` | number; `inr_cr`, `pct`, `days`, `inr_per_share`, `inr`, `x`, `count` |
| `source`, `source_url`, `fetched_at` | page or schedule, exact URL, UTC fetch time |

Line items that map to the course measures (non-lenders):

| Measure | Inputs available |
|---|---|
| Sloan / accrual ratios | Net Profit, Cash from Operating Activity, Total Assets; CFI for cash-flow accruals |
| NOA (balance-sheet accruals) | Total Assets, Cash Equivalents (Other Assets), Investments, Borrowings, Equity Capital + Reserves, Non controlling int |
| Beneish M | Trade receivables, Sales, Material Cost (COGS proxy), Other Assets, Fixed Assets, Gross Block, Accumulated Depreciation, Depreciation, Employee Cost + Other Expenses (SGA proxy), Borrowings, Other Liabilities |
| Altman Z / Ohlson O | Reserves, PBT + Interest (EBIT), Market Cap (top-ratios), Total Liabilities, Sales, Depreciation (FFO = PAT + Dep) |
| Piotroski F | Net Profit, CFO, Long term Borrowings, Proceeds from shares, Equity Capital, OPM % |
| Montier C | Debtor Days, Inventory Days, Other Assets, Depreciation, Gross Block, Total Assets |
| P/OCF, P/E | Market Cap, Stock P/E (top-ratios), CFO |
| Exceptional / classification shifting | Exceptional items, Other income normal, Exceptional items AT, Profit excl Excep |
| ROIC / ROIIC | Operating Profit, Tax %, Fixed Assets, CWIP, working-capital lines |

Note: the CFO working-capital rows (Receivables, Inventory, Payables, Loans Advances, Other WC items)
are components of `Working capital changes`; don't add them to it again.

## Cache, refresh, audit (`qis.db`, SQLite)

* `companies`: tags, Screener id, years covered, `status` (ok / partial / failed), `error`, last fetch times.
* `facts`: tidy data (above). Replaced atomically per company on each successful fetch.
* `prices`: `screener_chart` (default) and `yfinance` (optional, `--yfinance`).
* `raw_responses`: gzipped raw HTML/JSON of every successful request, so data can be re-parsed offline.
* `audit_log`: **one row per HTTP attempt**: run id, mode, symbol, kind, URL, status, attempt no., bytes, UTC time, error.
* `runs`: one row per refresh with ok / partial / failed counts.

`refresh()` refetches only companies that are missing, `failed`, `partial`, or older than
`STALE_AFTER_DAYS` (7, in `config.py`). It never stops on one company's error.
Retries: 3 extra attempts on 429 / 5xx / network errors with 2-4-8 s backoff (honours Retry-After);
403 / 404 are not retried. At most 1 request per second, retries included.

## Testing without network access (replay)

`tools/capture_screener.js` makes the same requests as the Python, in a browser (anonymously).
It saves them to a JSON file, and `--replay file.json` serves those responses to the unchanged
pipeline. Any URL the Python asks for that the capture lacks fails as "not captured", so a mismatch
between the two can't pass silently. `fixtures/screener_capture_2026-11-22.json` holds the
10-company capture used for `test_report.md`.

## Known data limitations

* **VAML** (Vedanta Aluminium, demerged 2026): only 2 years. The Investing-activity schedule is empty and
  Fixed Assets has no Gross Block. FY26 cash flows are shell-sized (₹0.03 Cr) against a ₹41,728 Cr P&L,
  and FY26 EPS shows 11,81,900. This is Screener's data, not the parser. Exclude or treat as a new listing.
* **ABB** (December year-end): Screener shows only Dec 2011, Dec 2012, Dec 2024 and Dec 2025.
  **Year-on-year calculations must check `fiscal_year` is consecutive**, not just adjacent rows.
* Price chart points are roughly weekly over 10 years (Screener's sampling). Use `--yfinance` for daily data.
* BDL's header (market cap, price) was blank at capture time; blank header values are skipped, and the QIS
  engine then uses last chart price × split-adjusted shares.
* Values are as Screener reports them (₹ crore, rounded to whole crores for large items).

## Hosting (Streamlit Community Cloud – use from any device)

The repository ships `qis.db.gz` (the database, ~17 MB compressed) instead of `qis.db` (200 MB, above GitHub's
file limit). On first start the app unpacks it automatically. Deploy settings: main file `dashboard/app.py`.
In the app's **Settings › Secrets** add:

```toml
ANTHROPIC_API_KEY = "your-key"          # optional – enables AI-written text
# optional password screen (off unless both lines are present):
# QIS_REQUIRE_PASSWORD = "true"
# QIS_APP_PASSWORD = "choose-a-password"
```

Hosted storage is temporary: saved actions and the AI log reset when the app restarts or sleeps, so download
the AI-usage appendix from the *AI log & appendix* tab after each working session.
