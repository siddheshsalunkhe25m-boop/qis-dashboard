"""QIS-L: a simpler QIS variant for lenders (banks, NBFCs, HFCs, IRFC/PFC/REC).

WHY A SEPARATE VARIANT. The main QIS is built on accrual / cash-flow logic (CFO/PAT,
Sloan, CFO/EBITDA, capex, payables, Beneish, Altman). For a lender none of that is
meaningful: CFO is dominated by loan-book and deposit growth, there is no inventory,
receivables are the business itself, and Beneish/Altman were estimated on industrial
firms. Earnings quality at a lender is really about asset quality and provisioning.

WHAT SCREENER'S PUBLIC DATA ALLOWS (and what it does not):
  usable    : PAT, PBT, Revenue (interest earned), Other income, Total assets,
              Equity + Reserves, Deposits/Borrowings, ROE %, Net NPA % (quarterly,
              last ~13 quarters, and only for some lenders)
  NOT usable: provisions / credit cost (bundled in "Expenses"), NIM on earning assets,
              CASA, CRAR / CET1, restructured book, slippages; "Financing Margin" is
              distorted for banks that consolidate insurers (HDFC Bank FY26: −12%).

QIS-L = Gate × (0.35·Level + 0.35·Trajectory + 0.30·Gap)
  Level (universe percentiles, 3-yr windows): ROA, ROE, pre-tax margin on total income,
        equity/assets, ROA stability (−stdev of 5 annual ROAs), Net NPA % (if shown)
  Trajectory: peer-group percentile of Δ (window now − window 3 yrs ago) for ROA, ROE,
        pre-tax margin, equity/assets; Δ Net NPA (latest vs 4 quarters earlier);
        0.7 × Δ + 0.3 × consistency (years ROA improved of last 5)
  Gap: earnings yield (1/PE) and book yield (1/PB) vs own last-5 FY-ends and vs peers
  Gate: HARD loss in latest FY; SOFT Net NPA up ≥ 0.5 pp in 4 quarters, ROA down
        ≥ 0.5 pp YoY, equity/assets < 6 %, other income > 50 % of total income
        (fail at 2 soft)
  Peer groups: banks (have Deposits) vs non-bank lenders.
"""
from __future__ import annotations

import sqlite3

import numpy as np
import pandas as pd

from . import formulas as F
from .panel import FY_GRID

KEYS = {
    "REVENUE": ("profit-loss", "", "Revenue", "inr_cr"),
    "OI": ("profit-loss", "", "Other Income", "inr_cr"),
    "PBT": ("profit-loss", "", "Profit before tax", "inr_cr"),
    "PAT": ("profit-loss", "", "Net Profit", "inr_cr"),
    "EPS": ("profit-loss", "", "EPS in Rs", "inr_per_share"),
    "PAT_EPS": ("profit-loss", "Net Profit", "Profit for EPS", "inr_cr"),
    "EQ": ("balance-sheet", "", "Equity Capital", "inr_cr"),
    "RES": ("balance-sheet", "", "Reserves", "inr_cr"),
    "DEPOSITS": ("balance-sheet", "", "Deposits", "inr_cr"),
    "TA": ("balance-sheet", "", "Total Assets", "inr_cr"),
}
CFG = dict(w_level=0.35, w_traj=0.35, w_gap=0.30, w_delta=0.7, w_cons=0.3,
           npa_jump_pp=0.5, roa_drop_pp=0.005, min_equity_ratio=0.06, oi_share_max=0.5, soft_fail=2,
           min_peer=5, history_years=5)
LEVEL = {"L_ROA": True, "L_ROE": True, "L_PTM": True, "L_EQR": True, "L_STAB": True, "L_NNPA": False}
TRAJ = ["D_ROA", "D_ROE", "D_PTM", "D_EQR", "D_NNPA"]


def load(db_path):
    con = sqlite3.connect(db_path)
    comp = pd.read_sql_query("SELECT * FROM companies WHERE fin_tag='financial_lender' AND status!='failed'", con)
    syms = comp.symbol.tolist()
    q = ",".join("?" * len(syms))
    facts = pd.read_sql_query(f"SELECT symbol, statement, parent, line_item, fiscal_year, period_label, period_end, "
                              f"period_type, value, unit, source_url FROM facts WHERE symbol IN ({q})", con, params=syms)
    ann = facts[facts.period_type == "annual"]
    idx = pd.MultiIndex.from_product([syms, FY_GRID], names=["symbol", "fy"])
    p = pd.DataFrame(index=idx)
    for k, (st, par, li, unit) in KEYS.items():
        f = ann[(ann.statement == st) & (ann.parent == par) & (ann.line_item == li) & (ann.unit == unit)]
        s = f.drop_duplicates(["symbol", "fiscal_year"], keep="last").set_index(["symbol", "fiscal_year"])["value"]
        s.index.names = ["symbol", "fy"]
        p[k] = s.reindex(idx)
    npa = facts[(facts.statement == "quarters") & (facts.line_item == "Net NPA %")].copy()
    npa["period_end"] = pd.to_datetime(npa["period_end"])
    px = pd.read_sql_query(f"SELECT symbol, date, value FROM prices WHERE source='screener_chart' AND metric='Price' "
                           f"AND symbol IN ({q})", con, params=syms)
    px["date"] = pd.to_datetime(px["date"])
    snap = pd.read_sql_query(f"SELECT symbol, value FROM facts WHERE statement='top-ratios' AND line_item='Market Cap' "
                             f"AND symbol IN ({q})", con, params=syms).set_index("symbol")["value"]
    comp = comp.set_index("symbol")
    comp["MCAP_NOW"] = snap
    comp["peer_group"] = ["bank" if p.loc[s, "DEPOSITS"].notna().any() else "non-bank lender" for s in comp.index]
    return p.sort_index(), npa, px, comp


def score(db_path, cfg=None):
    cfg = {**CFG, **(cfg or {})}
    p, npa, px, comp = load(db_path)
    g = lambda s, fy, k: (None if (s, fy) not in p.index or pd.isna(p.at[(s, fy), k]) else float(p.at[(s, fy), k]))  # noqa: E731
    rows = {}
    for s in comp.index:
        core = [fy for fy in FY_GRID if g(s, fy, "PAT") is not None and g(s, fy, "TA") is not None]
        t = max(core) if core else None
        r = {"symbol": s, "company_name": comp.at[s, "company_name"], "peer_group": comp.at[s, "peer_group"], "latest_fy": t}
        if t is None:
            rows[s] = r
            continue

        def eq(fy):
            a, b = g(s, fy, "EQ"), g(s, fy, "RES")
            return None if a is None or b is None else a + b

        def avg(f, fy):
            a, b = f(fy), f(fy - 1)
            return None if a is None or b is None else (a + b) / 2

        ta = lambda fy: g(s, fy, "TA")  # noqa: E731

        def roa(fy):
            return F.safe_div(g(s, fy, "PAT"), avg(ta, fy), True)

        def window(end):
            yrs = range(end - 2, end + 1)
            pat = [g(s, y, "PAT") for y in yrs]
            ata = [avg(ta, y) for y in yrs]
            aeq = [avg(eq, y) for y in yrs]
            pbt = [g(s, y, "PBT") for y in yrs]
            inc = [None if g(s, y, "REVENUE") is None or g(s, y, "OI") is None else g(s, y, "REVENUE") + g(s, y, "OI") for y in yrs]
            return {"ROA": F.cumulative_ratio(pat, ata), "ROE": F.cumulative_ratio(pat, aeq),
                    "PTM": F.cumulative_ratio(pbt, inc), "EQR": F.safe_div(eq(end), ta(end), True)}

        now, base = window(t), window(t - 3)
        for k in ("ROA", "ROE", "PTM", "EQR"):
            r["L_" + k], r["B_" + k] = now[k], base[k]
            r["D_" + k] = None if now[k] is None or base[k] is None else now[k] - base[k]
        roas = [roa(y) for y in range(t - 4, t + 1)]
        r["L_STAB"] = -float(np.std([x for x in roas if x is not None], ddof=1)) if sum(x is not None for x in roas) >= 4 else None
        r["CONS"] = sum(1 for y in range(t - 4, t + 1) if roa(y) is not None and roa(y - 1) is not None and roa(y) > roa(y - 1)) / 5 * 100
        n = npa[npa.symbol == s].sort_values("period_end")
        r["NNPA_LATEST"] = float(n.value.iloc[-1]) if len(n) else None
        r["NNPA_4Q_AGO"] = float(n.value.iloc[-5]) if len(n) >= 5 else None
        r["L_NNPA"] = r["NNPA_LATEST"]
        r["D_NNPA"] = None if r["NNPA_4Q_AGO"] is None or r["NNPA_LATEST"] is None else r["NNPA_4Q_AGO"] - r["NNPA_LATEST"]
        # valuation
        mcap = comp.at[s, "MCAP_NOW"]
        mcap = None if mcap != mcap else float(mcap)
        r["MCAP_SOURCE"] = "snapshot"
        if mcap is None:   # header blank on Screener: last chart price × split-adjusted shares
            ser0 = px[px.symbol == s].sort_values("date")
            sh0 = F.shares_crore(g(s, t, "PAT_EPS"), g(s, t, "EPS"))
            if len(ser0) and sh0:
                mcap, r["MCAP_SOURCE"] = float(ser0.value.iloc[-1]) * sh0, "chart price x shares"
        r["MCAP_NOW"] = mcap
        r["EY_NOW"] = F.earnings_yield(g(s, t, "PAT"), mcap)
        r["BY_NOW"] = F.safe_div(eq(t), mcap, True)
        r["PB_NOW"], r["PE_NOW"] = F.multiple(r["BY_NOW"]), F.multiple(r["EY_NOW"])
        ser = px[px.symbol == s].set_index("date")["value"]
        ey_h, by_h = [], []
        for y in range(t - cfg["history_years"] + 1, t + 1):
            end = pd.Timestamp(y, 3, 31)
            q = ser[(ser.index <= end) & (ser.index > end - pd.Timedelta(days=21))]
            sh = F.shares_crore(g(s, y, "PAT_EPS"), g(s, y, "EPS"))
            if len(q) and sh:
                m = float(q.iloc[-1]) * sh
                ey_h.append(F.earnings_yield(g(s, y, "PAT"), m))
                by_h.append(F.safe_div(eq(y), m, True))
        r["EY_OWN"] = F.history_position(r["EY_NOW"], ey_h) if sum(x is not None for x in ey_h) >= 3 else None
        r["BY_OWN"] = F.history_position(r["BY_NOW"], by_h) if sum(x is not None for x in by_h) >= 3 else None
        # gate
        inc_t = None if g(s, t, "REVENUE") is None or g(s, t, "OI") is None else g(s, t, "REVENUE") + g(s, t, "OI")
        r["OI_SHARE"] = F.safe_div(g(s, t, "OI"), inc_t, True)
        r["H_LOSS"] = g(s, t, "PAT") is not None and g(s, t, "PAT") < 0
        r["S_NPA_JUMP"] = None if r["D_NNPA"] is None else (-r["D_NNPA"]) >= cfg["npa_jump_pp"]
        r["S_ROA_DROP"] = None if roa(t) is None or roa(t - 1) is None else (roa(t - 1) - roa(t)) >= cfg["roa_drop_pp"]
        r["S_LOW_CAPITAL"] = None if r["L_EQR"] is None else r["L_EQR"] < cfg["min_equity_ratio"]
        r["S_OTHER_INCOME"] = None if r["OI_SHARE"] is None else r["OI_SHARE"] > cfg["oi_share_max"]
        rows[s] = r
    d = pd.DataFrame.from_dict(rows, orient="index")
    grp = d["peer_group"]

    def peer_pct(col, higher=True):
        out = {}
        for s, x in d[col].items():
            if x is None or pd.isna(x):
                out[s] = None
                continue
            peers = d.loc[(grp == grp[s]) & d[col].notna(), col]
            pool = peers if len(peers) >= cfg["min_peer"] else d[col].dropna()
            out[s] = F.percentile_rank(x, pool.tolist(), higher)
        return pd.Series(out, dtype=float)

    for k, hib in LEVEL.items():
        d["P_" + k] = [F.percentile_rank(x, d[k].tolist(), hib) for x in d[k]]
    for k in TRAJ:
        d["P_" + k] = peer_pct(k)
    for k in ("EY", "BY"):
        d[k + "_PEER"] = peer_pct(k + "_NOW")
        d[k + "_SCORE"] = [F.mean_available([a, b]) for a, b in zip(d[k + "_OWN"], d[k + "_PEER"])]
    d["LEVEL"] = [F.mean_available([r["P_" + k] for k in LEVEL], 3) for _, r in d.iterrows()]
    dm = [F.mean_available([r["P_" + k] for k in TRAJ], 3) for _, r in d.iterrows()]
    d["TRAJECTORY"] = [None if x is None else cfg["w_delta"] * x + cfg["w_cons"] * c for x, c in zip(dm, d["CONS"])]
    d["GAP"] = [F.mean_available([r.EY_SCORE, r.BY_SCORE], 2) for _, r in d.iterrows()]
    soft = ["S_NPA_JUMP", "S_ROA_DROP", "S_LOW_CAPITAL", "S_OTHER_INCOME"]
    d["SOFT_FLAGS"] = d[soft].apply(lambda r: int(sum(x is True for x in r)), axis=1)
    d["GATE"] = np.where((d.H_LOSS == True) | (d.SOFT_FLAGS >= cfg["soft_fail"]), "FAIL", "PASS")  # noqa: E712
    d["GATE_REASON"] = d.apply(lambda r: "; ".join(
        [lab for f, lab in (("H_LOSS", "HARD loss in latest FY"), ("S_NPA_JUMP", "soft Net NPA up >= 0.5pp in 4Q"),
                            ("S_ROA_DROP", "soft ROA down >= 0.5pp"), ("S_LOW_CAPITAL", "soft equity/assets < 6%"),
                            ("S_OTHER_INCOME", "soft other income > 50% of income")) if r[f] is True]) or "no flags", axis=1)
    d["QIS_L"] = [None if any(pd.isna(x) for x in (r.LEVEL, r.TRAJECTORY, r.GAP)) else
                  (r.GATE == "PASS") * (cfg["w_level"] * r.LEVEL + cfg["w_traj"] * r.TRAJECTORY + cfg["w_gap"] * r.GAP)
                  for _, r in d.iterrows()]
    d["NPA_COVERAGE"] = d.NNPA_LATEST.notna()
    return d
