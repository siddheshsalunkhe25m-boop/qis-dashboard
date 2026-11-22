"""Build the engine's input panel (company × fiscal year × input) from the data layer.

Each input key maps to exactly one Screener line item, so every number in the
engine and the workbook traces back to (statement, parent, line item, source URL).
"""
from __future__ import annotations

import sqlite3

import pandas as pd

# key: (statement, parent, line_item, unit, description)
INPUT_MAP = {
    "SALES":     ("profit-loss", "", "Sales", "inr_cr", "Revenue from operations"),
    "EXPENSES":  ("profit-loss", "", "Expenses", "inr_cr", "Operating expenses"),
    "OP":        ("profit-loss", "", "Operating Profit", "inr_cr", "EBITDA excl. other income"),
    "OI":        ("profit-loss", "", "Other Income", "inr_cr", "Other income incl. exceptional items"),
    "INTEREST":  ("profit-loss", "", "Interest", "inr_cr", "Finance cost"),
    "DEP":       ("profit-loss", "", "Depreciation", "inr_cr", "Depreciation & amortisation"),
    "PBT":       ("profit-loss", "", "Profit before tax", "inr_cr", "Profit before tax"),
    "TAXPCT":    ("profit-loss", "", "Tax %", "pct", "Effective tax rate (%)"),
    "PAT":       ("profit-loss", "", "Net Profit", "inr_cr", "Net profit (PAT)"),
    "EPS":       ("profit-loss", "", "EPS in Rs", "inr_per_share", "EPS (₹, split-adjusted)"),
    "PAT_EPS":   ("profit-loss", "Net Profit", "Profit for EPS", "inr_cr", "Profit attributable for EPS"),
    "OI_EXC":    ("profit-loss", "Other Income", "Exceptional items", "inr_cr", "Exceptional items (pre-tax)"),
    "MATERIAL":  ("profit-loss", "Expenses", "Material Cost", "inr_cr", "Material cost (COGS proxy)"),
    "EMPLOYEE":  ("profit-loss", "Expenses", "Employee Cost", "inr_cr", "Employee cost"),
    "OTHEREXP":  ("profit-loss", "Expenses", "Other Expenses", "inr_cr", "Other expenses (discretionary / SG&A proxy)"),
    "EQ":        ("balance-sheet", "", "Equity Capital", "inr_cr", "Equity share capital"),
    "RES":       ("balance-sheet", "", "Reserves", "inr_cr", "Reserves (retained earnings proxy)"),
    "BORR":      ("balance-sheet", "", "Borrowings", "inr_cr", "Total borrowings incl. leases"),
    "OTHLIAB":   ("balance-sheet", "", "Other Liabilities", "inr_cr", "Other liabilities (incl. NCI)"),
    "TL":        ("balance-sheet", "", "Total Liabilities", "inr_cr", "Total liabilities & equity"),
    "FA":        ("balance-sheet", "", "Fixed Assets", "inr_cr", "Net fixed assets"),
    "CWIP":      ("balance-sheet", "", "CWIP", "inr_cr", "Capital work in progress"),
    "INVEST":    ("balance-sheet", "", "Investments", "inr_cr", "Investments"),
    "OTHASSET":  ("balance-sheet", "", "Other Assets", "inr_cr", "Other assets (current assets proxy)"),
    "TA":        ("balance-sheet", "", "Total Assets", "inr_cr", "Total assets"),
    "NCI":       ("balance-sheet", "Other Liabilities", "Non controlling int", "inr_cr", "Non-controlling interest"),
    "PAYABLES":  ("balance-sheet", "Other Liabilities", "Trade Payables", "inr_cr", "Trade payables"),
    "STB":       ("balance-sheet", "Borrowings", "Short term Borrowings", "inr_cr", "Short-term borrowings"),
    "INVENTORY": ("balance-sheet", "Other Assets", "Inventories", "inr_cr", "Inventories"),
    "REC":       ("balance-sheet", "Other Assets", "Trade receivables", "inr_cr", "Trade receivables"),
    "CASH":      ("balance-sheet", "Other Assets", "Cash Equivalents", "inr_cr", "Cash & equivalents"),
    "CFO":       ("cash-flow", "", "Cash from Operating Activity", "inr_cr", "Cash from operations"),
    "CFI":       ("cash-flow", "", "Cash from Investing Activity", "inr_cr", "Cash from investing"),
    "CAPEX":     ("cash-flow", "Cash from Investing Activity", "Fixed assets purchased", "inr_cr", "Capex (negative)"),
    "DPAY":      ("ratios", "", "Days Payable", "days", "Days payable outstanding"),
}
# Schedule rows that are legitimately absent for some companies mean zero
# (e.g. no minority interest, no short-term debt, no inventory for IT services),
# provided the parent schedule itself was fetched for that year.
ZERO_IF_PARENT_PRESENT = {"NCI", "STB", "INVENTORY", "REC", "CASH", "OI_EXC", "MATERIAL", "CAPEX", "PAYABLES"}
PARENT_TOTAL_KEY = {"Other Liabilities": "OTHLIAB", "Borrowings": "BORR", "Other Assets": "OTHASSET",
                    "Other Income": "OI", "Expenses": "EXPENSES", "Cash from Investing Activity": "CFI"}

FY_GRID = list(range(2015, 2027))      # 12 annual rows per company (FY2015 .. FY2026)


def load_panel(db_path: str, fin_tags=("non_financial",), fy_grid=FY_GRID, extra: dict | None = None):
    """Returns (panel, sources, companies)
    panel     : DataFrame indexed (symbol, fy) with one column per INPUT_MAP key + PRICE_FYE, PRICE_DATE
    sources   : DataFrame (symbol, key, statement, parent, line_item, source_url, fetched_at)
    companies : DataFrame of company attributes (name, sector, latest FY, snapshot mcap/price)
    """
    con = sqlite3.connect(db_path)
    comp = pd.read_sql_query(
        f"SELECT * FROM companies WHERE fin_tag IN ({','.join('?' * len(fin_tags))}) AND status != 'failed'",
        con, params=list(fin_tags))
    # universe = Nifty 200 companies (those with an NSE industry from the CSV); companies outside it
    # (case studies) are only included when passed in `extra` as {symbol: sector label}
    extra = extra or {}
    comp = comp[comp.nse_industry.notna() | comp.symbol.isin(list(extra))].copy()
    for sym, sec in extra.items():
        comp.loc[comp.symbol == sym, "nse_industry"] = sec
    syms = comp.symbol.tolist()
    if not syms:
        raise ValueError("no companies with the requested tags in the database")
    facts = pd.read_sql_query(
        f"SELECT symbol, statement, parent, line_item, fiscal_year, value, unit, source_url, fetched_at "
        f"FROM facts WHERE period_type='annual' AND symbol IN ({','.join('?' * len(syms))})", con, params=syms)
    idx = pd.MultiIndex.from_product([syms, fy_grid], names=["symbol", "fy"])
    panel = pd.DataFrame(index=idx)
    src_rows = []
    for key, (st, par, li, unit, _desc) in INPUT_MAP.items():
        f = facts[(facts.statement == st) & (facts.parent == par) & (facts.line_item == li) & (facts.unit == unit)]
        f = f.drop_duplicates(["symbol", "fiscal_year"], keep="last")
        s = f.set_index(["symbol", "fiscal_year"])["value"]
        s.index.names = ["symbol", "fy"]
        panel[key] = s.reindex(idx)
        for sym, g in f.groupby("symbol"):
            src_rows.append({"symbol": sym, "key": key, "statement": st, "parent": par, "line_item": li,
                             "source_url": g.source_url.iloc[-1], "fetched_at": g.fetched_at.iloc[-1]})
    # zero-fill legitimately absent schedule children when the parent total exists
    for key in ZERO_IF_PARENT_PRESENT:
        par = INPUT_MAP[key][1]
        tot = PARENT_TOTAL_KEY.get(par)
        if tot:
            # only when that parent's schedule was actually fetched for the year (has any child row);
            # a failed schedule request must not turn into zeros
            fetched = facts[facts.parent == par][["symbol", "fiscal_year"]].drop_duplicates()
            fetched_idx = pd.MultiIndex.from_frame(fetched.rename(columns={"fiscal_year": "fy"}))
            fill = panel[key].isna() & panel[tot].notna() & panel.index.isin(fetched_idx)
            panel.loc[fill, key] = 0.0
            for sym in panel.index[fill].get_level_values(0).unique():
                if not any(r["symbol"] == sym and r["key"] == key for r in src_rows):
                    src_rows.append({"symbol": sym, "key": key, "statement": INPUT_MAP[key][0], "parent": par,
                                     "line_item": INPUT_MAP[key][2] + " (absent in schedule -> 0)",
                                     "source_url": None, "fetched_at": None})
    # fiscal-year-end price from Screener's price chart (last point on/before FY end)
    px = pd.read_sql_query(
        f"SELECT symbol, date, value, source_url, fetched_at FROM prices WHERE source='screener_chart' "
        f"AND metric='Price' AND symbol IN ({','.join('?' * len(syms))}) ORDER BY symbol, date", con, params=syms)
    px["date"] = pd.to_datetime(px["date"])
    panel["PRICE_FYE"] = None
    panel["PRICE_DATE"] = None
    for sym, row in comp.set_index("symbol").iterrows():
        ye = int(row.year_end_month or 3)
        p = px[px.symbol == sym]
        if p.empty:
            continue
        for fy in fy_grid:
            end = pd.Timestamp(fy, ye, 1) + pd.offsets.MonthEnd(0)
            q = p[(p.date <= end) & (p.date > end - pd.Timedelta(days=21))]   # within 3 weeks of FY end
            if not q.empty:
                panel.loc[(sym, fy), "PRICE_FYE"] = float(q.value.iloc[-1])
                panel.loc[(sym, fy), "PRICE_DATE"] = q.date.iloc[-1].date().isoformat()
        src_rows.append({"symbol": sym, "key": "PRICE_FYE", "statement": "price-chart", "parent": "",
                         "line_item": "Price (split-adjusted, last point on/before FY end)",
                         "source_url": p.source_url.iloc[-1], "fetched_at": p.fetched_at.iloc[-1]})
    panel["PRICE_FYE"] = pd.to_numeric(panel["PRICE_FYE"])
    # snapshot (top-ratios) market cap and price
    snap = pd.read_sql_query(
        f"SELECT symbol, line_item, value, source_url, fetched_at FROM facts WHERE statement='top-ratios' "
        f"AND line_item IN ('Market Cap','Current Price') AND symbol IN ({','.join('?' * len(syms))})",
        con, params=syms)
    sp = snap.pivot_table(index="symbol", columns="line_item", values="value", aggfunc="last")
    comp = comp.set_index("symbol")
    comp["MCAP_SNAPSHOT"] = sp.get("Market Cap")
    comp["PRICE_SNAPSHOT"] = sp.get("Current Price")
    last_px = px.sort_values("date").groupby("symbol").tail(1).set_index("symbol")
    comp["CHART_LAST_PRICE"] = last_px["value"]
    comp["CHART_LAST_DATE"] = last_px["date"].dt.date.astype(str)
    for sym, g in snap.groupby("symbol"):
        for li, key in (("Market Cap", "MCAP_SNAPSHOT"), ("Current Price", "PRICE_SNAPSHOT")):
            gg = g[g.line_item == li]
            if len(gg):
                src_rows.append({"symbol": sym, "key": key, "statement": "top-ratios", "parent": "",
                                 "line_item": li + " (snapshot)", "source_url": gg.source_url.iloc[-1],
                                 "fetched_at": gg.fetched_at.iloc[-1]})
    comp["snapshot_at"] = snap.groupby("symbol").fetched_at.max()
    # latest usable fiscal year = last FY with the core inputs
    core = panel[["SALES", "PAT", "CFO", "TA", "OP"]].notna().all(axis=1)
    latest = core[core].reset_index().groupby("symbol").fy.max()
    comp["latest_fy"] = latest
    # consecutive core years ending at latest FY
    def run_len(sym):
        if pd.isna(comp.loc[sym, "latest_fy"]):
            return 0
        n, fy = 0, int(comp.loc[sym, "latest_fy"])
        while fy in fy_grid and core.get((sym, fy), False):
            n += 1
            fy -= 1
        return n
    comp["consecutive_years"] = [run_len(s) for s in comp.index]
    sources = pd.DataFrame(src_rows).drop_duplicates(["symbol", "key"], keep="first")
    return panel.sort_index(), sources, comp
