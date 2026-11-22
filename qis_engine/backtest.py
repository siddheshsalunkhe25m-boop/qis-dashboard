"""Point-in-time back-test of the QIS.

For each formation date (default 1 September of each year):
  * each company is scored on its latest fiscal year whose year-end is at least
    `lag_months` (5) before the formation date (March FY t -> scored from 1 Sep t;
    December FY -> from 1 Jun of the next year), so no statement is used before it
    was published under the SEBI LODR 60-day results deadline plus a buffer;
  * market cap = split-adjusted chart price on/just before the formation date ×
    split-adjusted shares of that fiscal year (no current snapshot is used);
  * percentiles, sector ranks and the Roychowdhury regression use only companies and
    years available at the formation date.
Outcomes: forward price return (12m, 24m) from the formation date, cross-sectional
excess return vs the cohort's equal-weighted mean, and forward cash conversion
(CFO/PAT and CFO/EBITDA in FY t+1, cumulative t+1..t+3).

LOOK-AHEAD / BIAS RISKS that this design does NOT remove (see report):
  survivorship (today's Nifty 200 list), restated financials (Screener shows latest
  restated figures, not as-first-reported), current NSE sector labels, price-only
  returns (no dividends), thresholds tuned on the same data.
"""
from __future__ import annotations

import sqlite3

import numpy as np
import pandas as pd

from . import formulas as F
from .config import Config
from .engine import compute_annual, compute_scores
from .panel import FY_GRID, load_panel


def _price_series(db_path, symbols):
    con = sqlite3.connect(db_path)
    px = pd.read_sql_query(
        f"SELECT symbol, date, value FROM prices WHERE source='screener_chart' AND metric='Price' "
        f"AND symbol IN ({','.join('?' * len(symbols))}) ORDER BY symbol, date", con, params=list(symbols))
    px["date"] = pd.to_datetime(px["date"])
    return {s: g.set_index("date")["value"] for s, g in px.groupby("symbol")}


def price_on(series, when, max_gap_days=21):
    """Last chart price on or before `when` (within max_gap_days), else None."""
    if series is None or series.empty:
        return None
    s = series[series.index <= when]
    if s.empty or (when - s.index[-1]).days > max_gap_days:
        return None
    return float(s.iloc[-1])


class Backtest:
    def __init__(self, db_path: str, cfg: Config | None = None, lag_months: int = 5, fin_tags=("non_financial",),
                 extra: dict | None = None):
        self.cfg = cfg or Config()
        self.db = db_path
        self.lag = lag_months
        self.panel, self.sources, comp = load_panel(db_path, fin_tags, extra=extra)
        # no current-snapshot information anywhere in the point-in-time annual layer
        self.comp0 = comp.copy()
        for c in ("MCAP_SNAPSHOT", "PRICE_SNAPSHOT", "CHART_LAST_PRICE"):
            self.comp0[c] = np.nan
        self.annual = compute_annual(self.panel, self.comp0, self.cfg)
        self.prices = _price_series(db_path, list(comp.index))
        core = self.panel[["SALES", "PAT", "CFO", "TA", "OP"]].notna().all(axis=1)
        self.core = core

    def fy_end(self, sym, fy):
        ye = int(self.comp0.at[sym, "year_end_month"] or 3)
        return pd.Timestamp(fy, ye, 1) + pd.offsets.MonthEnd(0)

    def scores_as_of(self, formation: pd.Timestamp, cfg: Config | None = None) -> pd.DataFrame:
        cfg = cfg or self.cfg
        comp = self.comp0.copy()
        for sym in comp.index:
            avail = [fy for fy in FY_GRID if self.core.get((sym, fy), False)
                     and self.fy_end(sym, fy) + pd.DateOffset(months=self.lag) <= formation]
            t = max(avail) if avail else np.nan
            comp.at[sym, "latest_fy"] = t
            n, fy = 0, t
            while fy == fy and self.core.get((sym, fy), False):
                n, fy = n + 1, fy - 1
            comp.at[sym, "consecutive_years"] = n
            p = price_on(self.prices.get(sym), formation)
            sh = self.annual.at[(sym, int(t)), "SHARES"] if t == t else np.nan
            comp.at[sym, "MCAP_SNAPSHOT"] = p * sh if (p is not None and sh == sh) else np.nan
            comp.at[sym, "PRICE_AT_FORMATION"] = p
        sc, _, _ = compute_scores(self.panel, self.annual, comp, cfg, disx_last_fy=formation.year)
        sc["formation"] = formation
        # ungated composite, and a ranking key that keeps Gate-fails at the bottom but orders them
        sc["QIS_RAW"] = cfg.w_level * sc.LEVEL + cfg.w_traj * sc.TRAJECTORY + cfg.w_gap * sc.GAP
        sc["QIS_RANK_KEY"] = np.where(sc.GATE == "PASS", 1000, 0) + sc["QIS_RAW"]
        sc["PRICE_AT_FORMATION"] = comp["PRICE_AT_FORMATION"]
        return sc

    def outcomes(self, sc: pd.DataFrame, horizons=(12, 24)) -> pd.DataFrame:
        out = sc.copy()
        f = out["formation"].iloc[0]
        for h in horizons:
            end = f + pd.DateOffset(months=h)
            r = {}
            for sym in out.index:
                p0 = out.at[sym, "PRICE_AT_FORMATION"]
                p1 = price_on(self.prices.get(sym), end)
                r[sym] = (p1 / p0 - 1) if (p0 == p0 and p0 and p1 is not None and end <= max(s.index.max() for s in self.prices.values())) else np.nan
            out[f"RET_{h}M"] = pd.Series(r)
            # excess vs the cohort MEDIAN (robust to relisting / multi-bagger outliers)
            out[f"XRET_{h}M"] = out[f"RET_{h}M"] - out[f"RET_{h}M"].median()
        A = lambda sym, fy, k: (self.annual.at[(sym, fy), k] if (sym, fy) in self.annual.index else np.nan)  # noqa: E731
        for sym in out.index:
            t = out.at[sym, "latest_fy"]
            if t != t:
                continue
            t = int(t)
            out.at[sym, "FWD_CFO_PAT_1Y"] = A(sym, t + 1, "CFO_PAT")
            out.at[sym, "FWD_CFO_EBITDA_1Y"] = A(sym, t + 1, "CFO_EBITDA")
            out.at[sym, "FWD_CFO_PAT_3Y"] = A(sym, t + 3, "W_CFO_PAT")
            out.at[sym, "FWD_CFO_EBITDA_3Y"] = A(sym, t + 3, "W_CFO_EBITDA")
            out.at[sym, "D_CFO_PAT_3Y"] = A(sym, t + 3, "W_CFO_PAT") - A(sym, t, "W_CFO_PAT")
            out.at[sym, "NOW_CFO_PAT_3Y"] = A(sym, t, "W_CFO_PAT")
        return out

    def run(self, years=range(2017, 2026), cfg: Config | None = None, month=9, day=1):
        frames = []
        for y in years:
            formation = pd.Timestamp(y, month, day)
            sc = self.scores_as_of(formation, cfg)
            frames.append(self.outcomes(sc))
        return pd.concat(frames)


def quintiles(df: pd.DataFrame, col="QIS"):
    """Quintile per cohort (5 = top) among companies with a score."""
    out = df.copy()
    out["Q"] = np.nan
    for f, g in out.groupby("formation"):
        v = g[col].dropna()
        if len(v) >= 10:
            # rank first so ties (e.g. many Gate-fail zeros) are split deterministically
            q = pd.qcut(v.rank(method="first"), 5, labels=[1, 2, 3, 4, 5]).astype(float)
            mask = out["formation"] == f
            out.loc[mask, "Q"] = out.loc[mask].index.map(q).astype(float)
    return out


def spearman(a, b):
    m = a.notna() & b.notna()
    if m.sum() < 5:
        return np.nan
    return float(pd.Series(a[m]).rank().corr(pd.Series(b[m]).rank()))


METRICS = ["XRET_12M", "XRET_24M", "FWD_CFO_PAT_1Y", "FWD_CFO_EBITDA_1Y", "FWD_CFO_PAT_3Y", "D_CFO_PAT_3Y"]


def summarise(bt: pd.DataFrame, score="QIS_RANK_KEY", subset=None, metrics=METRICS):
    """Per-cohort quintile medians, top-minus-bottom spread and rank IC for each outcome."""
    rows = []
    d = bt if subset is None else bt[subset]
    q = quintiles(d, score)
    for f, g in q.groupby("formation"):
        g = g[g.Q.notna()]
        r = {"formation": f.date(), "n_scored": len(g)}
        for m in metrics:
            if g[m].notna().sum() < 10:
                continue
            med = g.groupby("Q")[m].median()
            r[f"{m}_Q5"] = med.get(5.0)
            r[f"{m}_Q1"] = med.get(1.0)
            r[f"{m}_Q5-Q1"] = med.get(5.0) - med.get(1.0) if 5.0 in med and 1.0 in med else np.nan
            r[f"{m}_IC"] = spearman(g[score], g[m])
        rows.append(r)
    return pd.DataFrame(rows)


def pooled(sm: pd.DataFrame, metrics=METRICS):
    """Average per-cohort spread / IC with a cohort-level t-stat."""
    out = []
    for m in metrics:
        if f"{m}_Q5-Q1" not in sm:
            continue
        sp, spt, n = cluster_t(sm[f"{m}_Q5-Q1"])
        ic, ict, _ = cluster_t(sm[f"{m}_IC"])
        pos = (sm[f"{m}_Q5-Q1"].dropna() > 0).sum()
        out.append({"outcome": m, "cohorts": n, "mean Q5-Q1": sp, "t(spread)": spt, "cohorts Q5>Q1": f"{pos}/{n}",
                    "mean rank IC": ic, "t(IC)": ict})
    return pd.DataFrame(out)


def cluster_t(values):
    """Mean of per-cohort statistics and a t-stat treating cohorts as independent
    (they overlap for 24m / 3y horizons, so this overstates significance there)."""
    v = pd.Series(values).dropna()
    if len(v) < 2:
        return (v.mean() if len(v) else np.nan), np.nan, len(v)
    return v.mean(), v.mean() / (v.std(ddof=1) / np.sqrt(len(v))), len(v)
