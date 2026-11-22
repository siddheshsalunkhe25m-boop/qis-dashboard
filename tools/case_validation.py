"""Case validation: do known accounting-fraud / governance cases score worse than clean peers
BEFORE the event became public, using only data available at the time?

  python tools/case_validation.py --db qis.db --out case_validation.csv

Cases (public event dates):
  ZEEL      Zee Entertainment — promoter-pledge crash 25 Jan 2019; SEBI interim order on fund
            diversion 12 Jun 2023 (course case, S7-8).
  COFFEEDAY Coffee Day Enterprises — founder's death and disclosure of debt 29-31 Jul 2019;
            ₹3,535 cr diversion to MACEL found later (course case, S7-8).
  KDL       Kore Digital (NSE SME) — SEBI interim ex-parte order ~23 Sep 2026: alleged ₹541 cr
            revenue misstatement in FY25-FY26 via three subsidiaries acquired 31 Dec 2024.
Clean peers: WIPRO, HCLTECH.
Each company is scored inside the full non-financial Nifty 200 cohort on the same formation
date (1 Sep each year), with the case companies ranked against the universe (own sector label).
Before 2020 the Trajectory pillar cannot be computed (Screener history starts FY2015), so a
PARTIAL score = Gate × mean(available pillars) is reported and marked.
"""
import argparse
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from qis_engine.backtest import Backtest  # noqa: E402

CASES = {"ZEEL": "Media (case study)", "COFFEEDAY": "Coffee retail & conglomerate (case study)",
         "KDL": "Telecom infra SME (case study)"}
PEERS = ["WIPRO", "HCLTECH"]
EVENTS = {"ZEEL": ["2019-01-25 pledge crash", "2023-06-12 SEBI interim order"],
          "COFFEEDAY": ["2019-07-29 founder death / debt disclosure"],
          "KDL": ["2026-09-23 SEBI interim order"]}
COLS = ["formation", "symbol", "latest_fy", "pre_event", "CLASS", "QIS", "QIS_PCTL", "PARTIAL", "PARTIAL_PCTL",
        "GATE", "GATE_REASON", "LEVEL", "TRAJECTORY", "GAP", "W_CFO_PAT", "W_SLOAN", "W_CFO_EBITDA", "W_CORE",
        "BENEISH_M", "B_DSRI", "B_SGI", "B_AQI", "B_TATA", "ALTMAN", "ALT_MODEL", "OI_SHARE", "DPAY_T", "DPAY_T1",
        "CAPEX_LOW_YEARS", "DISX_PCT", "RET_12M", "XRET_12M"]


def pctl(series, x):
    v = series.dropna()
    if pd.isna(x) or len(v) < 2:
        return np.nan
    return ((v < x).sum() + ((v == x).sum() - 1) / 2) / (len(v) - 1) * 100


def first_event(sym):
    return pd.Timestamp(EVENTS[sym][0][:10]) if sym in EVENTS else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="qis.db")
    ap.add_argument("--out", default="case_validation.csv")
    a = ap.parse_args()
    bt = Backtest(a.db, extra=CASES)
    rows = []
    for y in range(2017, 2027):
        f = pd.Timestamp(y, 9, 1)
        sc = bt.outcomes(bt.scores_as_of(f))
        for c in ("LEVEL", "TRAJECTORY", "GAP", "QIS"):
            sc[c] = pd.to_numeric(sc[c], errors="coerce")
        sc["PARTIAL"] = [np.nan if pd.isna(r.LEVEL) and pd.isna(r.GAP) else
                         (r.GATE == "PASS") * np.nanmean([r.LEVEL, r.TRAJECTORY, r.GAP]) for _, r in sc.iterrows()]
        uni = sc[~sc.index.isin(list(CASES))]
        for s in list(CASES) + PEERS:
            if s not in sc.index:
                continue
            r = sc.loc[s]
            d = {c: r.get(c) for c in COLS if c in r}
            d.update(formation=f.date(), symbol=s, QIS_PCTL=pctl(uni.QIS, r.QIS), PARTIAL_PCTL=pctl(uni.PARTIAL, r.PARTIAL))
            ev = [pd.Timestamp(e[:10]) for e in EVENTS.get(s, [])]
            d["pre_event"] = ("; ".join(e for e in EVENTS.get(s, []) if pd.Timestamp(e[:10]) > f) or "after all events") if s in CASES else "peer"
            rows.append(d)
    out = pd.DataFrame(rows)[COLS]
    out.to_csv(a.out, index=False)
    pd.set_option("display.width", 300)
    pd.set_option("display.max_colwidth", 70)
    show = ["formation", "symbol", "latest_fy", "CLASS", "QIS_PCTL", "PARTIAL_PCTL", "GATE", "LEVEL", "TRAJECTORY", "GAP",
            "BENEISH_M", "ALTMAN", "W_CFO_PAT", "GATE_REASON"]
    print(out[show].round(2).to_string(index=False))


if __name__ == "__main__":
    main()
