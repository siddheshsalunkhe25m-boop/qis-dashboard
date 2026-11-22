"""10-company test of the data layer.

  python tools/run_test.py --replay capture.json      # offline, from a browser capture
  python tools/run_test.py                            # live against screener.in

Runs the full pipeline (fetch -> parse -> SQLite) on the test companies, then
checks each one:
  * pipeline status (ok / partial / failed) and request errors
  * history depth (>= 5 annual years; newer listings flagged WARN)
  * required line items present for its financial tag
  * accounting identities: Total Assets == Total Liabilities,
    Operating Profit == Sales - Expenses (non-lenders),
    schedule children sum to their parent (Other Assets, Other Liabilities,
    Borrowings, CFO bridge)
  * price series present
Writes test_report.md and test_results.csv.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pandas as pd  # noqa: E402

from qis_data import DataLayer  # noqa: E402

TEST_SYMBOLS = ["TCS", "HDFCBANK", "BAJFINANCE", "RELIANCE", "M&M",
                "ABB", "IRFC", "VAML", "SUNPHARMA", "LICI"]
WHY = {
    "TCS": "IT services, consolidated, clean history",
    "HDFCBANK": "bank (lender layout, deposits)",
    "BAJFINANCE": "NBFC (lender layout)",
    "RELIANCE": "conglomerate, large capex",
    "M&M": "'&' in symbol (URL encoding)",
    "ABB": "December year-end; gappy balance sheet",
    "IRFC": "lender, no consolidated data -> '(S)' columns",
    "VAML": "new listing, mixed standalone/consolidated columns",
    "SUNPHARMA": "pharma, inventories + receivables",
    "LICI": "insurer -> financial_other",
}
REQUIRED = {
    "non_financial": [("profit-loss", "", "Sales"), ("profit-loss", "", "Net Profit"),
                      ("profit-loss", "", "Depreciation"), ("balance-sheet", "", "Total Assets"),
                      ("balance-sheet", "", "Reserves"), ("cash-flow", "", "Cash from Operating Activity"),
                      ("balance-sheet", "Other Assets", "Trade receivables"),
                      ("balance-sheet", "Other Assets", "Inventories"),
                      ("balance-sheet", "Other Liabilities", "Trade Payables"),
                      ("balance-sheet", "Fixed Assets", "Gross Block"),
                      ("cash-flow", "Cash from Investing Activity", "Fixed assets purchased"),
                      ("profit-loss", "Other Income", "Exceptional items"),
                      ("profit-loss", "Expenses", "Material Cost")],
    "financial_lender": [("profit-loss", "", "Revenue"), ("profit-loss", "", "Financing Profit"),
                         ("profit-loss", "", "Net Profit"), ("balance-sheet", "", "Total Assets"),
                         ("cash-flow", "", "Cash from Operating Activity")],
}
REQUIRED["financial_other"] = [("profit-loss", "", "Net Profit"), ("balance-sheet", "", "Total Assets"),
                               ("cash-flow", "", "Cash from Operating Activity")]


def tol_ok(a, b, abs_tol=2.0, rel_tol=0.005):
    return abs(a - b) <= max(abs_tol, rel_tol * max(abs(a), abs(b)))


def check_company(dl, sym):
    issues, warns = [], []
    c = dl.store.get_company(sym)
    if not c:
        return "FAIL", ["not in companies table"], [], {}
    if c["status"] == "failed":
        return "FAIL", [c["error"]], [], c
    if c["status"] == "partial":
        warns.append(f"partial: {c['error']}")
    df = dl.long([sym])
    ann = df[df.period_type == "annual"]

    def series(stmt, parent, item):
        s = ann[(ann.statement == stmt) & (ann.parent == parent) & (ann.line_item == item) &
                (ann.unit == "inr_cr")]
        return s.set_index("period_label")["value"]

    if (c["n_annual_years"] or 0) < 5:
        warns.append(f"only {c['n_annual_years']} annual P&L years")
    for stmt, parent, item in REQUIRED[c["fin_tag"]]:
        if series(stmt, parent, item).empty:
            (warns if item in ("Inventories", "Material Cost") else issues).append(
                f"missing {stmt}/{parent + '/' if parent else ''}{item}")
    # identity: total assets == total liabilities (+equity)
    ta, tl = series("balance-sheet", "", "Total Assets"), series("balance-sheet", "", "Total Liabilities")
    bad = [p for p in ta.index.intersection(tl.index) if not tol_ok(ta[p], tl[p])]
    if bad:
        issues.append(f"TA != TL in {bad}")
    # identity: operating profit == sales - expenses
    if c["fin_tag"] != "financial_lender":
        s, e, op = (series("profit-loss", "", x) for x in ("Sales", "Expenses", "Operating Profit"))
        bad = [p for p in op.index if p in s and p in e and not tol_ok(s[p] - e[p], op[p])]
        if bad:
            issues.append(f"OP != Sales-Expenses in {bad}")
    # schedules sum to parent (rounding tolerance scales with number of children)
    sums = {"Other Assets": "balance-sheet", "Other Liabilities": "balance-sheet",
            "Borrowings": "balance-sheet"}
    for parent, stmt in sums.items():
        tot = series(stmt, "", parent if parent != "Borrowings" or c["fin_tag"] != "financial_lender" else "Borrowing")
        kids = ann[(ann.statement == stmt) & (ann.parent == parent) & (ann.unit == "inr_cr")]
        if tot.empty or kids.empty:
            continue
        ks = kids.groupby("period_label")["value"].sum()
        bad = [p for p in tot.index if p in ks and not tol_ok(ks[p], tot[p], abs_tol=6)]
        if bad:
            warns.append(f"{parent} children != total in {len(bad)} yrs (e.g. {bad[:3]})")
    cfo = series("cash-flow", "", "Cash from Operating Activity")
    # CFO = every child except the WC components, which "Working capital changes" already sums
    wc_parts = ["Receivables", "Inventory", "Payables", "Loans Advances", "Operating investments",
                "Operating Deposits", "Other WC items"]
    kids = ann[(ann.parent == "Cash from Operating Activity") & ~ann.line_item.isin(wc_parts) &
               (ann.unit == "inr_cr")]
    if not kids.empty:
        ks = kids.groupby("period_label")["value"].sum()
        bad = [p for p in cfo.index if p in ks and not tol_ok(ks[p], cfo[p], abs_tol=6)]
        if bad:
            warns.append(f"CFO bridge off in {len(bad)} yrs (e.g. {bad[:3]})")
    px = dl.prices([sym])
    if px.empty:
        warns.append("no price series")
    status = "FAIL" if issues else ("WARN" if warns else "PASS")
    stats = {"facts": len(df), "annual_years": c["n_annual_years"], "fy_range": f"{c['first_fy']}-{c['last_fy']}",
             "price_points": len(px), "price_last": f"{px.date.iloc[-1]} {px.value.iloc[-1]:.2f}" if len(px) else ""}
    return status, issues, warns, {**c, **stats}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--replay")
    ap.add_argument("--db", default="test_qis.db")
    ap.add_argument("--universe", default="data/ind_nifty200list.csv")
    ap.add_argument("--out", default="test_report.md")
    a = ap.parse_args()
    if os.path.exists(a.db):
        os.remove(a.db)
    import logging
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    dl = DataLayer(a.db, a.universe, replay=a.replay)
    run = dl.refresh(TEST_SYMBOLS, force=True)
    # refresh() must be a no-op straight after a full fetch (staleness logic)
    rerun = dl.stale_symbols(TEST_SYMBOLS)
    rows = []
    for s in TEST_SYMBOLS:
        st, iss, wrn, info = check_company(dl, s)
        rows.append({"symbol": s, "why_chosen": WHY[s], "result": st, "fin_tag": info.get("fin_tag"),
                     "layout": info.get("layout"), "latest_basis": info.get("latest_basis"),
                     "year_end_month": info.get("year_end_month"), "annual_years": info.get("annual_years"),
                     "fy_range": info.get("fy_range"), "facts": info.get("facts"),
                     "price_points": info.get("price_points"), "price_last": info.get("price_last"),
                     "issues": " | ".join(iss), "warnings": " | ".join(wrn)})
    res = pd.DataFrame(rows)
    res.to_csv("test_results.csv", index=False)
    audit = dl.audit()
    req = audit.groupby(["kind", "http_status"]).size().reset_index(name="n")
    with open(a.out, "w") as f:
        f.write(f"# Data layer test: {len(TEST_SYMBOLS)} companies\n\n")
        f.write(f"Mode: **{dl.transport.mode}**"
                + (f" (capture taken {dl.transport.captured_at})" if a.replay else "") + f"  \nRun: {run['run_id']}\n\n")
        f.write(f"Pipeline: ok={run['ok']} partial={run['partial']} failed={run['failed']}  \n")
        f.write(f"Stale after immediate re-check (should be only failed/partial): {rerun}\n\n")
        f.write("## Results\n\n" + res.drop(columns=["issues", "warnings"]).to_markdown(index=False) + "\n\n")
        f.write("## Issues and warnings\n\n")
        for r in rows:
            if r["issues"] or r["warnings"]:
                f.write(f"**{r['symbol']}** ({r['result']})\n")
                for x in filter(None, r["issues"].split(" | ")):
                    f.write(f"- FAIL: {x}\n")
                for x in filter(None, r["warnings"].split(" | ")):
                    f.write(f"- WARN: {x}\n")
                f.write("\n")
        f.write("## Requests (audit log)\n\n" + req.to_markdown(index=False) + "\n")
    print(res[["symbol", "result", "fin_tag", "latest_basis", "annual_years", "facts", "price_points"]].to_string(index=False))
    print(f"\nreport -> {a.out}")


if __name__ == "__main__":
    main()
