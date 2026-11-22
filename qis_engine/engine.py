"""QIS engine: Level, Trajectory, Re-rating Gap, Integrity Gate, QIS and class.

    from qis_engine import run
    res = run("qis.db")                 # -> Result(annual, scores, panel, sources, companies, config)
    res.scores.sort_values("QIS", ascending=False)

Every column in `annual` and `scores` is produced by a function in formulas.py
from named panel inputs; workbook.py writes the same calculations as live Excel
formulas, and tools/crosscheck_workbook.py proves both give the same numbers.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from . import formulas as F
from .config import Config
from .panel import FY_GRID, load_panel

LEVEL_KEYS = ["W_CFO_PAT", "W_SLOAN", "W_CFO_EBITDA", "W_CORE", "W_ROIIC"]
LEVEL_HIGHER_BETTER = {"W_CFO_PAT": True, "W_SLOAN": False, "W_CFO_EBITDA": True, "W_CORE": True, "W_ROIIC": True}
# annual series used for the consistency count (ROIIC uses its rolling window: annual ROIIC is noise)
CONSISTENCY_SERIES = {"W_CFO_PAT": "CFO_PAT", "W_SLOAN": "SLOAN", "W_CFO_EBITDA": "CFO_EBITDA",
                      "W_CORE": "CORE_SHARE", "W_ROIIC": "W_ROIIC"}
VAL_KEYS = ["EY", "CY", "FCFY"]           # earnings, cash-flow and FCF yields (1/P/E, 1/P/OCF, FCF/P)
CLASSES = ["Emerging Quality", "Established Quality", "Value Trap", "Deteriorating Glamour", "Fake Improver"]


@dataclass
class Result:
    annual: pd.DataFrame
    scores: pd.DataFrame
    panel: pd.DataFrame
    sources: pd.DataFrame
    companies: pd.DataFrame
    disx_coef: pd.DataFrame
    config: Config


def _g(p, sym, fy, key):
    try:
        v = p.at[(sym, fy), key]
    except KeyError:
        return None
    return None if v is None or (isinstance(v, float) and np.isnan(v)) else float(v)


# ----------------------------------------------------------------- annual layer
def compute_annual(panel: pd.DataFrame, comp: pd.DataFrame, cfg: Config) -> pd.DataFrame:
    rows = []
    w = cfg.window
    for sym in panel.index.get_level_values(0).unique():
        g = lambda fy, k: _g(panel, sym, fy, k)  # noqa: E731
        mcap_now, price_now = comp.at[sym, "MCAP_SNAPSHOT"], comp.at[sym, "PRICE_SNAPSHOT"]
        mcap_now = None if mcap_now != mcap_now else mcap_now
        price_now = None if price_now != price_now else price_now
        for fy in FY_GRID:
            r = {"symbol": sym, "fy": fy}
            r["AVG_TA"] = (g(fy, "TA") + g(fy - 1, "TA")) / 2 if (g(fy, "TA") is not None and g(fy - 1, "TA") is not None) else None
            r["SLOAN"] = F.sloan_ratio(g(fy, "PAT"), g(fy, "CFO"), g(fy, "TA"), g(fy - 1, "TA"))
            r["CFO_PAT"] = F.cfo_to_pat(g(fy, "CFO"), g(fy, "PAT"))
            r["CFO_EBITDA"] = F.cash_conversion(g(fy, "CFO"), g(fy, "OP"))
            r["CORE_SHARE"] = F.core_profit_share(g(fy, "PBT"), g(fy, "OI"))
            tax = g(fy, "TAXPCT")
            r["NOPAT"] = F.nopat(g(fy, "OP"), g(fy, "DEP"), None if tax is None else tax / 100, cfg.tax_floor, cfg.tax_cap)
            r["IC"] = F.invested_capital(g(fy, "EQ"), g(fy, "RES"), g(fy, "BORR"), g(fy, "NCI"), g(fy, "CASH"), g(fy, "INVEST"))
            r["FCF"] = F.fcf(g(fy, "CFO"), g(fy, "CAPEX"))
            sh = F.shares_crore(g(fy, "PAT_EPS"), g(fy, "EPS"))
            # fallback: current share count (snapshot mcap / price) when EPS <= 0 or missing
            r["SHARES"] = sh if sh is not None else F.safe_div(mcap_now, price_now, True)
            r["MCAP_FYE"] = g(fy, "PRICE_FYE") * r["SHARES"] if (g(fy, "PRICE_FYE") is not None and r["SHARES"] is not None) else None
            r["EY_FYE"] = F.earnings_yield(g(fy, "PAT"), r["MCAP_FYE"])
            r["CY_FYE"] = F.cash_yield(g(fy, "CFO"), r["MCAP_FYE"])
            r["FCFY_FYE"] = F.safe_div(r["FCF"], r["MCAP_FYE"], True) if r["FCF"] is not None else None
            r["CAPEX_LOW_GROW"] = (1 if F.capex_below_dep_years([g(fy, "CAPEX")], [g(fy, "DEP")], [g(fy, "SALES")],
                                                              [g(fy - 1, "SALES")], cfg.capex_dep_multiple) else 0) \
                if all(x is not None for x in (g(fy, "CAPEX"), g(fy, "DEP"), g(fy, "SALES"), g(fy - 1, "SALES"))) else None
            rows.append(r)
    a = pd.DataFrame(rows).set_index(["symbol", "fy"])
    # rolling windows ending at fy (all window years required)
    for sym in a.index.get_level_values(0).unique():
        g = lambda fy, k: _g(panel, sym, fy, k)  # noqa: E731
        for fy in FY_GRID:
            yrs = list(range(fy - w + 1, fy + 1))
            a.at[(sym, fy), "W_CFO_PAT"] = F.cumulative_ratio([g(y, "CFO") for y in yrs], [g(y, "PAT") for y in yrs])
            sl = [_g(a, sym, y, "SLOAN") for y in yrs]
            a.at[(sym, fy), "W_SLOAN"] = sum(sl) / w if all(x is not None for x in sl) else None
            a.at[(sym, fy), "W_CFO_EBITDA"] = F.cumulative_ratio([g(y, "CFO") for y in yrs], [g(y, "OP") for y in yrs])
            core_num = [None if g(y, "PBT") is None or g(y, "OI") is None else g(y, "PBT") - g(y, "OI") for y in yrs]
            wc = F.cumulative_ratio(core_num, [g(y, "PBT") for y in yrs])
            a.at[(sym, fy), "W_CORE"] = None if wc is None else min(1.0, wc)   # same 100% cap as core_profit_share
            a.at[(sym, fy), "W_ROIIC"] = F.roiic(_g(a, sym, fy, "NOPAT"), _g(a, sym, fy - w, "NOPAT"),
                                                 _g(a, sym, fy, "IC"), _g(a, sym, fy - w, "IC"), cfg.roiic_cap)
    return a.astype(float)


# ----------------------------------------------------------------- discretionary expenses (REM)
def disx_regression(panel, comp, cfg: Config, last_fy=None):
    """Roychowdhury (2006) normal discretionary expenses, pooled per NSE sector over the
    last `disx_regression_years`; sectors with < 3 companies use the whole universe.
    Point-in-time use: rows after each company's own latest_fy are excluded, so the
    regression only sees statements that were published at the scoring date.
    Returns (rows DataFrame with fitted / residual, coefficients DataFrame)."""
    last = last_fy or max(FY_GRID)
    fys = range(last - cfg.disx_regression_years + 1, last + 1)
    rows = []
    for sym in comp.index:
        t_sym = comp.at[sym, "latest_fy"]
        for fy in fys:
            if last_fy is not None and (t_sym != t_sym or fy > t_sym):
                continue
            v = F.roychowdhury_disx_row(_g(panel, sym, fy, "OTHEREXP"), _g(panel, sym, fy - 1, "SALES"),
                                        _g(panel, sym, fy - 1, "TA"))
            if v is not None:
                rows.append({"symbol": sym, "fy": fy, "sector": comp.at[sym, "nse_industry"], "y": v[0], "x1": v[1], "x2": v[2]})
    d = pd.DataFrame(rows)
    n_comp = d.groupby("sector").symbol.nunique()
    d["reg_group"] = d.sector.map(lambda s: s if n_comp.get(s, 0) >= 3 else "UNIVERSE")
    coefs = {"UNIVERSE": F.ols(d.y.tolist(), d[["x1", "x2"]].values.tolist())}
    for grp, gd in d.groupby("reg_group"):
        if grp != "UNIVERSE":
            coefs[grp] = F.ols(gd.y.tolist(), gd[["x1", "x2"]].values.tolist())
    d["fitted"] = [coefs[gr][0] + coefs[gr][1] * x1 + coefs[gr][2] * x2 for gr, x1, x2 in zip(d.reg_group, d.x1, d.x2)]
    d["abn_disx"] = d.y - d.fitted
    cdf = pd.DataFrame([{"reg_group": k, "alpha": v[0], "b_inv_ta": v[1], "b_sales_ta": v[2],
                         "n_obs": int((d.reg_group == k).sum()) if k != "UNIVERSE" else len(d)} for k, v in coefs.items()])
    return d, cdf


# ----------------------------------------------------------------- company scores
def _pct_sector(values: pd.Series, sectors: pd.Series, higher_is_better, min_size):
    out = {}
    for sym, x in values.items():
        if pd.isna(x):
            out[sym] = None
            continue
        peers = values[(sectors == sectors[sym]) & values.notna()]
        pool = peers if len(peers) >= min_size else values[values.notna()]
        out[sym] = F.percentile_rank(x, pool.tolist(), higher_is_better)
    return pd.Series(out, dtype=float)


def compute_scores(panel, annual, comp, cfg: Config, disx_last_fy=None):
    w = cfg.window
    rec = {}
    disx_rows, disx_coef = disx_regression(panel, comp, cfg, disx_last_fy)
    for sym in comp.index:
        t = comp.at[sym, "latest_fy"]
        r = {"symbol": sym, "company_name": comp.at[sym, "company_name"], "sector": comp.at[sym, "nse_industry"],
             "latest_fy": t, "consecutive_years": comp.at[sym, "consecutive_years"]}
        if pd.isna(t):
            snap = comp.at[sym, "MCAP_SNAPSHOT"]
            r["MCAP_NOW"] = None if snap != snap else float(snap)
            rec[sym] = r
            continue
        t = int(t)
        A = lambda fy, k: _g(annual, sym, fy, k)  # noqa: E731
        P = lambda fy, k: _g(panel, sym, fy, k)  # noqa: E731
        # Level raw values (window ending t) and Trajectory deltas (vs window ending t−w)
        for k in LEVEL_KEYS:
            now, base = A(t, k), A(t - w, k)
            r[k] = now
            r[k + "_BASE"] = base
            d = None if now is None or base is None else (now - base if LEVEL_HIGHER_BETTER[k] else base - now)
            r["D_" + k] = d
            s = CONSISTENCY_SERIES[k]
            n = 0
            for y in range(t - cfg.consistency_years + 1, t + 1):
                c, p = A(y, s), A(y - 1, s)
                if c is not None and p is not None and (c > p if LEVEL_HIGHER_BETTER[k] else c < p):
                    n += 1
            r["CONS_" + k] = n
        r["CONSISTENCY"] = np.mean([r["CONS_" + k] for k in LEVEL_KEYS]) / cfg.consistency_years * 100
        # valuation now (snapshot market cap vs latest FY flows) and own history (FY-end yields)
        # market cap now: Screener snapshot; if blank on the page, last chart price × shares (latest FY)
        snap = comp.at[sym, "MCAP_SNAPSHOT"]
        lastp = comp.at[sym, "CHART_LAST_PRICE"]
        if snap == snap and snap is not None:
            mcap, r["MCAP_SOURCE"] = float(snap), "snapshot"
        elif lastp == lastp and lastp is not None and A(t, "SHARES") is not None:
            mcap, r["MCAP_SOURCE"] = float(lastp) * A(t, "SHARES"), "chart price x shares"
        else:
            mcap, r["MCAP_SOURCE"] = None, "missing"
        r["MCAP_NOW"] = mcap
        r["EY_NOW"] = F.earnings_yield(P(t, "PAT"), mcap)
        r["CY_NOW"] = F.cash_yield(P(t, "CFO"), mcap)
        r["FCFY_NOW"] = F.safe_div(A(t, "FCF"), mcap, True) if A(t, "FCF") is not None else None
        r["PE_NOW"], r["POCF_NOW"] = F.multiple(r["EY_NOW"]), F.multiple(r["CY_NOW"])
        hist_years = range(t - cfg.history_years + 1, t + 1)
        for k in VAL_KEYS:
            hist = [A(y, k + "_FYE") for y in hist_years]
            r[k + "_HIST_N"] = sum(h is not None for h in hist)
            r[k + "_HIST_MED"] = float(np.median([h for h in hist if h is not None])) if r[k + "_HIST_N"] else None
            r[k + "_OWN"] = F.history_position(r[k + "_NOW"], hist) if r[k + "_HIST_N"] >= cfg.min_history_points else None
        # ---- Gate inputs
        r["DPAY_T"], r["DPAY_T1"] = P(t, "DPAY"), P(t - 1, "DPAY")
        r["F_PAYABLES"] = F.payable_days_jump(r["DPAY_T"], r["DPAY_T1"], cfg.payable_jump_days,
                                             cfg.payable_jump_rel, cfg.payable_jump_rel_min_days)
        cap_years = [A(y, "CAPEX_LOW_GROW") for y in range(t - cfg.capex_years_window + 1, t + 1)]
        r["CAPEX_LOW_YEARS"] = int(sum(x for x in cap_years if x is not None)) if any(x is not None for x in cap_years) else None
        r["F_CAPEX"] = None if r["CAPEX_LOW_YEARS"] is None else r["CAPEX_LOW_YEARS"] >= cfg.capex_years_to_flag
        r["OI_SHARE"] = F.other_income_share(P(t, "OI"), P(t, "PBT"))
        r["F_OTHER_INCOME"] = None if r["OI_SHARE"] is None else r["OI_SHARE"] > cfg.other_income_share_max
        dr = disx_rows[(disx_rows.symbol == sym) & (disx_rows.fy == t)]
        r["ABN_DISX"] = float(dr.abn_disx.iloc[0]) if len(dr) else None
        r["DISX_GROUP"] = dr.reg_group.iloc[0] if len(dr) else None
        # Beneish (t vs t−1)
        def bvals(y):
            ta, fa, inv, rec_, cash, invt = P(y, "TA"), P(y, "FA"), P(y, "INVEST"), P(y, "REC"), P(y, "CASH"), P(y, "INVENTORY")
            soft = None if None in (ta, fa, inv, rec_, cash, invt) else ta - (invt + rec_ + cash + fa + inv)
            liab = None if None in (P(y, "BORR"), P(y, "OTHLIAB"), P(y, "NCI")) else P(y, "BORR") + P(y, "OTHLIAB") - P(y, "NCI")
            return dict(sales=P(y, "SALES"), cogs=P(y, "MATERIAL"), rec=rec_, soft_assets=soft, ta=ta, dep=P(y, "DEP"),
                        ppe=fa, sga=P(y, "OTHEREXP"), liab=liab, ni=P(y, "PAT"), cfo=P(y, "CFO"))
        bc = F.beneish_components(bvals(t), bvals(t - 1)) if P(t - 1, "SALES") is not None else None
        if bc:
            r.update({"B_" + k: v for k, v in bc.items()})
        r["BENEISH_M"] = F.beneish_m(bc) if bc else None
        r["F_BENEISH"] = None if r["BENEISH_M"] is None else r["BENEISH_M"] > cfg.beneish_threshold
        # Altman (latest FY balance sheet, snapshot market value)
        manuf = r["sector"] in cfg.manufacturing_sectors
        ta = P(t, "TA")
        liab = None if None in (P(t, "BORR"), P(t, "OTHLIAB"), P(t, "NCI")) else P(t, "BORR") + P(t, "OTHLIAB") - P(t, "NCI")
        cl = None if None in (P(t, "OTHLIAB"), P(t, "NCI"), P(t, "STB")) else P(t, "OTHLIAB") - P(t, "NCI") + P(t, "STB")
        wc = None if cl is None or P(t, "OTHASSET") is None else P(t, "OTHASSET") - cl
        ebit = None if None in (P(t, "PBT"), P(t, "INTEREST")) else P(t, "PBT") + P(t, "INTEREST")
        r.update({"ALT_MODEL": "Z" if manuf else "Z''", "ALT_WC": wc, "ALT_EBIT": ebit, "ALT_TL": liab})
        if manuf:
            r["ALTMAN"] = F.altman_z(wc, P(t, "RES"), ebit, mcap, liab, P(t, "SALES"), ta)
            cut = cfg.altman_z_distress
        else:
            be = None if None in (P(t, "EQ"), P(t, "RES")) else P(t, "EQ") + P(t, "RES")
            r["ALTMAN"] = F.altman_z2(wc, P(t, "RES"), ebit, be, liab, ta)
            cut = cfg.altman_z2_distress
        r["ALTMAN_CUTOFF"] = cut
        r["F_ALTMAN"] = None if r["ALTMAN"] is None else r["ALTMAN"] < cut
        rec[sym] = r
    s = pd.DataFrame.from_dict(rec, orient="index")
    s.index.name = "symbol"
    sec = s["sector"]
    # ---- percentiles
    for k in LEVEL_KEYS:
        s["P_" + k] = [F.percentile_rank(x, s[k].tolist(), LEVEL_HIGHER_BETTER[k]) for x in s[k]]
        s["PD_" + k] = _pct_sector(s["D_" + k].astype(float), sec, True, cfg.min_sector_size)
    for k in VAL_KEYS:
        s[k + "_SECTOR"] = _pct_sector(s[k + "_NOW"].astype(float), sec, True, cfg.min_sector_size)
        s[k + "_SCORE"] = [F.mean_available([o, q]) for o, q in zip(s[k + "_OWN"], s[k + "_SECTOR"])]
    s["DISX_PCT"] = [F.percentile_rank(x, s["ABN_DISX"].tolist(), True) for x in s["ABN_DISX"]]
    s["F_DISX"] = [None if p is None or pd.isna(p) else p <= cfg.disx_bottom_pct for p in s["DISX_PCT"]]
    # ---- pillars
    s["LEVEL"] = [F.mean_available([r["P_" + k] for k in LEVEL_KEYS], cfg.min_level_components) for _, r in s.iterrows()]
    dmean = [F.mean_available([r["PD_" + k] for k in LEVEL_KEYS], cfg.min_traj_components) for _, r in s.iterrows()]
    s["TRAJ_DELTA"] = dmean
    s["TRAJECTORY"] = [None if d is None or pd.isna(c) else cfg.w_delta * d + cfg.w_consistency * c
                       for d, c in zip(dmean, s["CONSISTENCY"])]
    s["GAP"] = [F.mean_available([r[k + "_SCORE"] for k in VAL_KEYS], 2) for _, r in s.iterrows()]
    # ---- gate
    soft = ["F_PAYABLES", "F_CAPEX", "F_DISX", "F_OTHER_INCOME"]
    hard = ["F_BENEISH", "F_ALTMAN"]
    s["SOFT_FLAGS"] = s[soft].apply(lambda r: int(sum(bool(x) for x in r if x is not None and not pd.isna(x))), axis=1)
    s["HARD_FLAGS"] = s[hard].apply(lambda r: int(sum(bool(x) for x in r if x is not None and not pd.isna(x))), axis=1)
    s["GATE"] = np.where((s.HARD_FLAGS > 0) | (s.SOFT_FLAGS >= cfg.soft_fail_count), "FAIL", "PASS")
    s["GATE_REASON"] = [_gate_reason(r, cfg) for _, r in s.iterrows()]
    # ---- QIS + class
    def qis(r):
        if any(r[k] is None or pd.isna(r[k]) for k in ("LEVEL", "TRAJECTORY", "GAP")):
            return None
        return (1 if r.GATE == "PASS" else 0) * (cfg.w_level * r.LEVEL + cfg.w_traj * r.TRAJECTORY + cfg.w_gap * r.GAP)
    s["QIS"] = s.apply(qis, axis=1)
    s["CLASS"] = s.apply(lambda r: classify(r, cfg), axis=1)
    return s, disx_rows, disx_coef


def _gate_reason(r, cfg: Config):
    out = []
    fmt = lambda v, f: "n/a" if v is None or pd.isna(v) else format(v, f)  # noqa: E731
    if r.get("F_BENEISH") is True:
        out.append(f"HARD Beneish M {fmt(r.BENEISH_M, '.2f')} > {cfg.beneish_threshold}")
    if r.get("F_ALTMAN") is True:
        out.append(f"HARD Altman {r.ALT_MODEL} {fmt(r.ALTMAN, '.2f')} < {r.ALTMAN_CUTOFF} (distress)")
    if r.get("F_PAYABLES") is True:
        out.append(f"soft payable days {fmt(r.DPAY_T1, '.0f')}->{fmt(r.DPAY_T, '.0f')}")
    if r.get("F_CAPEX") is True:
        out.append(f"soft capex<dep while sales grew in {int(r.CAPEX_LOW_YEARS)}/{cfg.capex_years_window} yrs")
    if r.get("F_DISX") is True:
        out.append(f"soft abnormal discretionary exp. (pctl {fmt(r.DISX_PCT, '.0f')})")
    if r.get("F_OTHER_INCOME") is True:
        out.append(f"soft other income {fmt(100 * r.OI_SHARE, '.0f')}% of PBT")
    status = "FAIL" if (r.HARD_FLAGS > 0 or r.SOFT_FLAGS >= cfg.soft_fail_count) else "PASS"
    return f"{status}: " + ("; ".join(out) if out else "no flags")


def classify(r, cfg: Config):
    """Rule tree (first match wins):
    Gate FAIL : T >= improving            -> Fake Improver
                otherwise G >= cheap      -> Value Trap, else Deteriorating Glamour
    Gate PASS : T >= improving & G >= cheap   -> Emerging Quality
                T >= improving & G <  cheap   -> Established Quality (improvement already priced)
                T <  deteriorating            -> Value Trap if G >= cheap else Deteriorating Glamour
                deteriorating <= T < improving-> L >= high: Established Quality;
                                                 else Value Trap if G >= cheap else Deteriorating Glamour
    """
    L, T, G = r.LEVEL, r.TRAJECTORY, r.GAP
    if any(x is None or pd.isna(x) for x in (L, T, G)):
        return "Insufficient data"
    cheap = G >= cfg.g_cheap
    if r.GATE == "FAIL":
        if T >= cfg.t_improving:
            return "Fake Improver"
        return "Value Trap" if cheap else "Deteriorating Glamour"
    if T >= cfg.t_improving:
        return "Emerging Quality" if cheap else "Established Quality"
    if T < cfg.t_deteriorating:
        return "Value Trap" if cheap else "Deteriorating Glamour"
    if L >= cfg.l_high:
        return "Established Quality"
    return "Value Trap" if cheap else "Deteriorating Glamour"


def run(db_path: str, cfg: Config | None = None) -> Result:
    cfg = cfg or Config()
    if not cfg.weights_ok():
        raise ValueError("w_level + w_traj + w_gap must equal 1")
    panel, sources, comp = load_panel(db_path)
    annual = compute_annual(panel, comp, cfg)
    scores, disx_rows, disx_coef = compute_scores(panel, annual, comp, cfg)
    scores.attrs["disx_rows"] = disx_rows
    return Result(annual, scores, panel, sources, comp, disx_coef, cfg)
