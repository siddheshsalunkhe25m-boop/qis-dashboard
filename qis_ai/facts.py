"""Fact packs: the ONLY numbers the language model ever sees.

Every number is computed by the QIS engine (or read from the cached Screener.in
line items) and carried as a Fact with an ID (F1, F2 …), a label, the raw value,
a unit and the exact display string the model must copy. The verifier later
matches every number in the model's output back to these facts.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

UNITS = {
    "pct":    "percentage (stored as a fraction, shown ×100 with %)",
    "pp":     "change in percentage points",
    "x":      "multiple (×)",
    "dx":     "change in a multiple",
    "score":  "score on a 0–100 scale",
    "dscore": "change in a 0–100 score",
    "pctl":   "percentile rank (0–100)",
    "cr":     "₹ crore",
    "count":  "count",
    "num":    "plain number",
    "days":   "days",
    "ddays":  "change in days",
}


def ordinal(n: int) -> str:
    n = int(n)
    suf = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suf}"


def display(value, unit: str) -> str:
    v = float(value)
    if unit == "pct":
        return f"{v * 100:.1f}%"
    if unit == "pp":
        return f"{v * 100:+.1f} pp"
    if unit == "x":
        return f"{v:.2f}x"
    if unit == "dx":
        return f"{v:+.2f}x"
    if unit == "score":
        return f"{v:.1f}"
    if unit == "dscore":
        return f"{v:+.1f}"
    if unit == "pctl":
        return f"{ordinal(round(v))} percentile"
    if unit == "cr":
        return f"₹{v:,.0f} cr"
    if unit == "count":
        return f"{int(round(v))}"
    if unit == "days":
        return f"{v:.0f} days"
    if unit == "ddays":
        return f"{v:+.0f} days"
    return f"{v:.2f}"


def _true(v) -> bool:
    return v is True or (isinstance(v, np.bool_) and bool(v))


def _isnum(v) -> bool:
    if v is None or isinstance(v, (bool, np.bool_)):
        return False
    try:
        return not math.isnan(float(v)) and not math.isinf(float(v))
    except (TypeError, ValueError):
        return False


@dataclass
class Fact:
    id: str
    label: str
    value: float
    unit: str
    display: str
    source: str = ""

    def as_line(self) -> str:
        return f"[{self.id}] {self.label}: {self.display}"


@dataclass
class FactPack:
    """Ordered collection of numeric facts plus non-numeric context lines."""
    title: str
    facts: list = field(default_factory=list)
    context: list = field(default_factory=list)       # text facts (no new numbers)
    missing: list = field(default_factory=list)       # labels with no value
    keys: dict = field(default_factory=dict)          # engine column -> Fact (for templates)
    _n: int = 0

    def add(self, label: str, value, unit: str, source: str = "", key: str | None = None) -> Fact | None:
        if not _isnum(value):
            self.missing.append(label)
            return None
        self._n += 1
        f = Fact(f"F{self._n}", label, float(value), unit, display(value, unit), source or (key or ""))
        self.facts.append(f)
        if key:
            self.keys[key] = f
        return f

    def cite(self, key: str, missing: str = "not in the data") -> str:
        f = self.keys.get(key)
        return f"{f.display} [{f.id}]" if f else missing

    def has(self, key: str) -> bool:
        return key in self.keys

    def text(self, label: str, value) -> None:
        if value is None or (isinstance(value, float) and math.isnan(value)):
            self.missing.append(label)
        else:
            self.context.append(f"{label}: {value}")

    def merge(self, other: "FactPack", prefix: str = "") -> None:
        for f in other.facts:
            self.add(prefix + f.label, f.value, f.unit, f.source)
        self.context += [prefix + c for c in other.context]
        self.missing += [prefix + m for m in other.missing]

    def by_id(self) -> dict:
        return {f.id: f for f in self.facts}

    def to_prompt(self) -> str:
        lines = [f"FACT PACK: {self.title}", "", "NUMERIC FACTS (cite the ID after every number you use):"]
        lines += [f.as_line() for f in self.facts]
        if self.context:
            lines += ["", "TEXT FACTS (no numbers):"] + [f"- {c}" for c in self.context]
        if self.missing:
            lines += ["", "NOT AVAILABLE IN THE DATA (say 'not in the data' if relevant):"]
            lines += [f"- {m}" for m in self.missing]
        return "\n".join(lines)

    def records(self) -> list:
        return [{"id": f.id, "label": f.label, "value": f.value, "unit": f.unit,
                 "display": f.display, "source": f.source} for f in self.facts]


# --------------------------------------------------------------------- labels
METRICS = [
    # key, label, unit for level, unit for change, higher_is_better
    ("W_CFO_PAT", "3-yr cumulative CFO / PAT (cash conversion of profit)", "x", "dx", True),
    ("W_SLOAN", "3-yr average Sloan accruals ratio (lower is better)", "pct", "pp", False),
    ("W_CFO_EBITDA", "3-yr cumulative CFO / EBITDA", "pct", "pp", True),
    ("W_CORE", "3-yr core profit share (profit excluding other income)", "pct", "pp", True),
    ("W_ROIIC", "3-yr incremental return on invested capital", "pct", "pp", True),
]
SHORT = {"W_CFO_PAT": "CFO/PAT", "W_SLOAN": "Sloan accruals", "W_CFO_EBITDA": "CFO/EBITDA",
         "W_CORE": "core profit share", "W_ROIIC": "incremental ROIC"}
ANNUAL = [("CFO_PAT", "CFO / PAT", "x"), ("SLOAN", "Sloan accruals ratio", "pct"),
          ("CFO_EBITDA", "CFO / EBITDA", "pct"), ("CORE_SHARE", "core profit share", "pct")]
LINES = [("SALES", "Sales"), ("OP", "EBITDA (operating profit)"), ("PAT", "Net profit (PAT)"),
         ("CFO", "Cash from operations (CFO)"), ("OI", "Other income"),
         ("CAPEX", "Capex (cash spent on fixed assets)")]
ACTION_RULE = {
    "Emerging Quality": "Deep-dive (candidate for the shortlist)",
    "Established Quality": "Watchlist (quality already reflected in price)",
    "Fake Improver": "Avoid until the failed integrity checks are explained",
    "Value Trap": "Avoid (cheap but quality not improving)",
    "Deteriorating Glamour": "Avoid / review existing holdings",
    "Insufficient data": "No action – not enough history to score",
}
CLASS_RULES = ("Classification rule tree (first match wins): Gate FAIL and Trajectory at or above the "
               "improving threshold -> Fake Improver; Gate FAIL otherwise -> Value Trap if Gap at or above "
               "the cheap threshold, else Deteriorating Glamour. Gate PASS: Trajectory at or above improving "
               "and Gap at or above cheap -> Emerging Quality; Trajectory at or above improving and Gap below "
               "cheap -> Established Quality; Trajectory below the deteriorating threshold -> Value Trap if "
               "cheap else Deteriorating Glamour; in between -> Established Quality if Level at or above the "
               "high threshold, else Value Trap / Deteriorating Glamour by Gap.")


def _g(r, k):
    try:
        return r[k]
    except KeyError:
        return None


def _sum(series):
    s = series.dropna()
    return float(s.sum()) if len(s) else None


def config_facts(fp: FactPack, cfg) -> None:
    fp.add("QIS weight on Level", cfg.w_level, "num", key="CFG_w_level")
    fp.add("QIS weight on Trajectory", cfg.w_traj, "num", key="CFG_w_traj")
    fp.add("QIS weight on Re-rating Gap", cfg.w_gap, "num", key="CFG_w_gap")
    fp.add("Trajectory 'improving' threshold", cfg.t_improving, "score", key="CFG_t_improving")
    fp.add("Trajectory 'deteriorating' threshold", cfg.t_deteriorating, "score", key="CFG_t_deteriorating")
    fp.add("Re-rating Gap 'cheap' threshold", cfg.g_cheap, "score", key="CFG_g_cheap")
    fp.add("Level 'high' threshold", cfg.l_high, "score", key="CFG_l_high")


def company_facts(sym: str, sc: pd.DataFrame, annual: pd.DataFrame, panel: pd.DataFrame, cfg,
                  include_config: bool = True) -> FactPack:
    """Everything the model may say about one company. `sc` is indexed by symbol
    (dashboard scores after the user's settings are applied)."""
    r = sc.loc[sym]
    t = int(r.latest_fy) if _isnum(r.latest_fy) else None
    fp = FactPack(f"{r.company_name} ({sym}) – QIS results for FY{t}")
    fp.text("Company", f"{r.company_name} (NSE: {sym})")
    fp.text("Sector (NSE industry)", r.sector)
    fp.text("Latest fiscal year scored", f"FY{t}" if t else "unknown")
    fp.text("Data source", "Screener.in public pages (consolidated where available), scored by the QIS engine")
    fp.text("QIS class", r.CLASS)
    fp.text("Integrity Gate result", r.GATE)
    fp.text("Tool's action rule for this class", ACTION_RULE.get(r.CLASS, "n/a"))

    # ---------------- headline scores
    fp.add("QIS (0–100, after the gate)", r.QIS, "score", key="QIS")
    fp.add("Quality Level score", r.LEVEL, "score", key="LEVEL")
    fp.add("Quality Trajectory score", r.TRAJECTORY, "score", key="TRAJECTORY")
    fp.add("Re-rating Gap score", r.GAP, "score", key="GAP")
    fp.add("Consistency: share of metric-years that improved over the last 5 years",
           r.CONSISTENCY / 100 if _isnum(r.CONSISTENCY) else None, "pct", key="CONSISTENCY")
    scored = sc[sc.QIS.notna()]
    fp.add("Number of non-financial companies scored", len(scored), "count", key="N_SCORED")
    if _isnum(r.QIS):
        rank = int((scored.QIS > r.QIS).sum()) + 1
        fp.add("QIS rank in the universe (1 = best)", rank, "count", key="RANK")
    for k, lab in (("QIS", "QIS"), ("LEVEL", "Level"), ("TRAJECTORY", "Trajectory"), ("GAP", "Re-rating Gap")):
        fp.add(f"Universe median {lab}", scored[k].median(), "score", key="UMED_" + k)
        sec = scored[scored.sector == r.sector][k]
        if len(sec) >= 3:
            fp.add(f"Sector median {lab} ({r.sector}, {len(sec)} companies; gate failures count as 0 for QIS)", sec.median(), "score", key="SMED_" + k)
    if include_config:
        config_facts(fp, cfg)

    # ---------------- level and trajectory metrics
    for key, lab, u, du, _hib in METRICS:
        fp.add(f"{lab} – latest window (FY{t - 2}–FY{t})" if t else lab, _g(r, key), u, key=key)
        fp.add(f"{lab} – window three years earlier (FY{t - 5}–FY{t - 3})" if t else f"{lab} – base",
               _g(r, key + "_BASE"), u, key=key + "_BASE")
        dlab = ("improvement vs three years earlier (positive = accruals fell, i.e. better)" if key == "W_SLOAN"
                else "change vs three years earlier")
        fp.add(f"{lab} – {dlab}", _g(r, "D_" + key), du, key="D_" + key)
        fp.add(f"{SHORT[key]} – years improved in the last 5", _g(r, "CONS_" + key), "count", key="CONS_" + key)
        fp.add(f"{SHORT[key]} – universe percentile of the latest level (higher = better quality)",
               _g(r, "P_" + key), "pctl", key="P_" + key)
        fp.add(f"{SHORT[key]} – sector percentile of the improvement", _g(r, "PD_" + key), "pctl", key="PD_" + key)

    # ---------------- single-year history
    if t and isinstance(annual.index, pd.MultiIndex) and sym in annual.index.get_level_values(0):
        a = annual.loc[sym]
        for fy in range(t - 4, t + 1):
            if fy in a.index:
                for k, lab, u in ANNUAL:
                    fp.add(f"FY{fy} {lab} (single year)", a.at[fy, k], u, key=f"{k}_{fy}")

    # ---------------- line items (₹ cr) and computed 3-yr growth
    if t and isinstance(panel.index, pd.MultiIndex) and sym in panel.index.get_level_values(0):
        p = panel.loc[sym]
        for k, lab in LINES:
            if k in p.columns:
                for fy in (t - 3, t):
                    if fy in p.index:
                        v = p.at[fy, k]
                        if k == "CAPEX" and _isnum(v):
                            v = abs(v)          # Screener shows capex as a cash outflow (negative)
                        fp.add(f"FY{fy} {lab}", v, "cr", f"Screener {k}", key=f"{k}_{fy}")
        for k, lab in (("SALES", "Sales"), ("PAT", "PAT"), ("CFO", "CFO")):
            if k not in p.columns:
                continue
            now = _sum(p.loc[[y for y in range(t - 2, t + 1) if y in p.index], k])
            base = _sum(p.loc[[y for y in range(t - 5, t - 2) if y in p.index], k])
            if now is not None:
                fp.add(f"Cumulative {lab} FY{t - 2}–FY{t}", now, "cr", f"Σ Screener {k}", key=f"S_{k}")
            if base is not None:
                fp.add(f"Cumulative {lab} FY{t - 5}–FY{t - 3}", base, "cr", f"Σ Screener {k}", key=f"SB_{k}")
            if now is not None and base and base > 0:
                fp.add(f"Change in cumulative {lab}, latest 3 years vs previous 3 years", now / base - 1, "pct",
                       key=f"G_{k}")

    # ---------------- valuation / re-rating gap
    fp.add("Market capitalisation", r.MCAP_NOW, "cr", key="MCAP_NOW")
    fp.add("P/E (market cap / latest PAT)", r.PE_NOW if _isnum(r.PE_NOW) and r.PE_NOW > 0 else None, "x", key="PE_NOW")
    fp.add("Price / operating cash flow", r.POCF_NOW if _isnum(r.POCF_NOW) and r.POCF_NOW > 0 else None, "x", key="POCF_NOW")
    fp.add("Earnings yield now", r.EY_NOW, "pct", key="EY_NOW")
    fp.add("Cash (CFO) yield now", r.CY_NOW, "pct", key="CY_NOW")
    fp.add("Free-cash-flow yield now", r.FCFY_NOW, "pct", key="FCFY_NOW")
    fp.add("Own 5-yr median cash yield", r.CY_HIST_MED, "pct", key="CY_HIST_MED")
    fp.add("Own 5-yr median FCF yield", r.FCFY_HIST_MED, "pct", key="FCFY_HIST_MED")
    fp.add("Cash yield vs own history (percentile; higher = cheaper than usual)", r.CY_OWN, "pctl", key="CY_OWN")
    fp.add("FCF yield vs own history (percentile; higher = cheaper than usual)", r.FCFY_OWN, "pctl", key="FCFY_OWN")
    fp.add("Cash yield vs sector (percentile; higher = cheaper)", r.CY_SECTOR, "pctl", key="CY_SECTOR")
    fp.add("FCF yield vs sector (percentile; higher = cheaper)", r.FCFY_SECTOR, "pctl", key="FCFY_SECTOR")
    fp.add("Earnings yield vs sector (percentile; higher = cheaper)", r.EY_SECTOR, "pctl", key="EY_SECTOR")

    # ---------------- integrity gate
    fp.text("Gate checks", "hard flags fail the gate on their own (Beneish M-score above threshold when "
            "set as hard, Altman distress); soft flags fail it only when enough of them occur together")
    fp.add("Hard flags raised", r.HARD_FLAGS, "count", key="HARD_FLAGS")
    fp.add("Soft flags raised", r.SOFT_FLAGS, "count", key="SOFT_FLAGS")
    fp.add("Soft flags needed to fail the gate", cfg.soft_fail_count, "count", key="SOFT_FAIL_N")
    fp.add("Beneish M-score", r.BENEISH_M, "num", key="BENEISH_M")
    fp.add("Beneish threshold used (above = likely manipulator)", cfg.beneish_threshold, "num", key="BENEISH_T")
    fp.text("Beneish flag", "TRIGGERED" if _true(r.F_BENEISH) else "not triggered")
    for k, lab, mean in (("B_DSRI", "DSRI (receivables vs sales)", 1.465), ("B_GMI", "GMI (gross margin index)", 1.193),
                         ("B_AQI", "AQI (asset quality index)", 1.254), ("B_SGI", "SGI (sales growth index)", 1.607),
                         ("B_DEPI", "DEPI (depreciation index)", 1.077), ("B_SGAI", "SGAI (SG&A index)", 1.041),
                         ("B_LVGI", "LVGI (leverage index)", 1.111), ("B_TATA", "TATA (total accruals to assets)", 0.031)):
        fp.add(f"Beneish {lab}", _g(r, k), "num", key=k)
        fp.add(f"Beneish {lab} – mean for manipulators in Beneish (1999)", mean, "num", key=k + "_MEAN")
    zname = "Z" if r.ALT_MODEL == "Z" else "Z''"
    fp.add(f"Altman {zname} score", r.ALTMAN, "num", key="ALTMAN")
    fp.add("Altman distress cut-off", r.ALTMAN_CUTOFF, "num", key="ALTMAN_CUTOFF")
    fp.text("Altman flag", "TRIGGERED (distress zone)" if _true(r.F_ALTMAN) else "not triggered")
    fp.add(f"Payable days FY{t}", r.DPAY_T, "days", key="DPAY_T")
    fp.add(f"Payable days FY{t - 1}" if t else "Payable days prior year", r.DPAY_T1, "days", key="DPAY_T1")
    if _isnum(r.DPAY_T) and _isnum(r.DPAY_T1):
        fp.add("Change in payable days over the latest year", r.DPAY_T - r.DPAY_T1, "ddays", key="DPAY_CHG")
    fp.text("Payables-jump flag", "TRIGGERED" if _true(r.F_PAYABLES) else "not triggered")
    fp.add("Years with capex below depreciation while sales grew (last 3)", r.CAPEX_LOW_YEARS, "count", key="CAPEX_LOW_YEARS")
    fp.text("Under-investment flag", "TRIGGERED" if _true(r.F_CAPEX) else "not triggered")
    fp.add("Other income share of profit before tax", r.OI_SHARE, "pct", key="OI_SHARE")
    fp.add("Other income share threshold", cfg.other_income_share_max, "pct", key="OI_MAX")
    fp.text("Other-income flag", "TRIGGERED" if _true(r.F_OTHER_INCOME) else "not triggered")
    fp.add("Abnormal discretionary expenses – sector percentile (low = cut unusually hard)", r.DISX_PCT, "pctl", key="DISX_PCT")
    fp.add("Abnormal discretionary expense flag threshold (percentile)", cfg.disx_bottom_pct, "pctl", key="DISX_T")
    fp.text("Discretionary-expense flag", "TRIGGERED" if _true(r.F_DISX) else "not triggered")
    return fp


def universe_facts(sc: pd.DataFrame, cfg) -> FactPack:
    """Universe-level counts for screening and anomaly briefings."""
    scored = sc[sc.QIS.notna()]
    fp = FactPack("Universe summary")
    fp.add("Non-financial companies with a QIS", len(scored), "count")
    for c, n in sc.CLASS.value_counts().items():
        fp.add(f"Companies classed {c}", n, "count")
    fp.add("Companies failing the Integrity Gate", int((sc.GATE == "FAIL").sum()), "count")
    fp.add("Universe median QIS", scored.QIS.median(), "score")
    return fp
