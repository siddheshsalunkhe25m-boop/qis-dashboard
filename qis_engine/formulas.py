"""Pure formula functions for the QIS engine.

Every metric is a plain function of named inputs (₹ crore unless stated), so it
can be unit-tested against the course's hand-worked examples and mirrored one
for one by the Excel calculation workbook. Functions return None when a value is
undefined (missing input, zero / negative denominator where noted).

Course references (Financial Statement Analysis & Forensic Auditing):
  Sessions 5-6  : cash conversion efficiency (CFO/EBITDA), accrual ratio (Apex case)
  Sessions 7-8  : Sloan ratio, balance-sheet & cash-flow accruals, NOA, ROIC/ROIIC,
                  Beneish M-score, Altman Z / Z'' , classification shifting
  Sessions 9-12 : Ohlson O, real earnings management (abnormal discretionary
                  expenses, Roychowdhury 2006), classification shifting
  Sessions 11-16: P/E vs P/OCF quality reading
"""
from __future__ import annotations

import math
from typing import Iterable, Sequence


def _ok(*xs) -> bool:
    return all(x is not None and not (isinstance(x, float) and math.isnan(x)) for x in xs)


def safe_div(a, b, positive_denominator: bool = False):
    if not _ok(a, b) or b == 0 or (positive_denominator and b <= 0):
        return None
    return a / b


# ----------------------------------------------------------------- earnings quality
def sloan_ratio(ni, cfo, ta, ta_prev):
    """Sloan / total-accruals ratio = (Net income − CFO) / average total assets.  [S7-8]
    Lower is better (0–5% low risk, >20% very high risk)."""
    if not _ok(ni, cfo, ta, ta_prev):
        return None
    return safe_div(ni - cfo, (ta + ta_prev) / 2, positive_denominator=True)


def cash_conversion(cfo, ebitda):
    """Cash conversion efficiency = CFO / EBITDA.  [S5-6, Apex: 45/225 = 20%]"""
    return safe_div(cfo, ebitda, positive_denominator=True)


def cfo_to_pat(cfo, pat):
    """CFO / PAT (profits backed by cash). Undefined if PAT <= 0."""
    return safe_div(cfo, pat, positive_denominator=True)


def cumulative_ratio(nums: Sequence, dens: Sequence):
    """Σnum / Σden over a window (e.g. 3-yr cumulative CFO/PAT). None if any input
    is missing or Σden <= 0."""
    if not nums or len(nums) != len(dens) or not _ok(*nums, *dens):
        return None
    return safe_div(sum(nums), sum(dens), positive_denominator=True)


def core_profit_share(pbt, other_income, cap=1.0):
    """Share of PBT from core operations = min(cap, (PBT − Other income) / PBT).
    Screener's Other Income includes exceptional items. Undefined if PBT <= 0.
    Capped at 100%: a share above 1 only means one-off losses depressed PBT, and
    uncapped it would make the later return to normal look like deterioration."""
    if not _ok(pbt, other_income):
        return None
    v = safe_div(pbt - other_income, pbt, positive_denominator=True)
    return None if v is None else min(cap, v)


def ocf_ratio(cfo, current_liabilities):
    """Operating cash-flow ratio = CFO / current liabilities.  [S5-6, Apex: 45/450 = 0.10]"""
    return safe_div(cfo, current_liabilities, positive_denominator=True)


def noa(operating_assets, operating_liabilities):
    """Net operating assets = operating assets − operating liabilities.  [S7-8]"""
    if not _ok(operating_assets, operating_liabilities):
        return None
    return operating_assets - operating_liabilities


def bs_accrual_ratio(noa_t, noa_prev):
    """Balance-sheet accrual ratio = ΔNOA / average NOA.  [S7-8: (12,000−10,000)/11,000 = 18%]"""
    if not _ok(noa_t, noa_prev):
        return None
    return safe_div(noa_t - noa_prev, (noa_t + noa_prev) / 2, positive_denominator=True)


def cf_accrual_ratio(ni, cfo, cfi_outflow, avg_noa):
    """Cash-flow accrual ratio = [NI − (CFO + CFI)] / average NOA, with CFI entered as
    the slide does (net investing outflow as a positive number).  [S7-8: 3.3%]
    Pass cfi_outflow=0 for the slide variant (NI − CFO)/avg NOA used in the
    Healthy/Growth Pharma case."""
    if not _ok(ni, cfo, cfi_outflow, avg_noa):
        return None
    return safe_div(ni - (cfo + cfi_outflow), avg_noa, positive_denominator=True)


# ----------------------------------------------------------------- returns on capital
def nopat(operating_profit, depreciation, tax_rate, tax_floor=0.0, tax_cap=0.40):
    """NOPAT = EBIT × (1 − t), EBIT = operating profit (EBITDA ex other income) − depreciation.
    Tax rate as a fraction, clamped to [tax_floor, tax_cap] (Screener's effective Tax %
    is erratic in loss or one-off years)."""
    if not _ok(operating_profit, depreciation, tax_rate):
        return None
    t = min(max(tax_rate, tax_floor), tax_cap)
    return (operating_profit - depreciation) * (1 - t)


def invested_capital(equity_capital, reserves, borrowings, minority, cash, investments):
    """Invested capital = Equity + Debt − cash − financial investments
    (= operating assets − operating liabilities).  [S7-8: 'Equity + Debt − Excess cash']"""
    if not _ok(equity_capital, reserves, borrowings, minority, cash, investments):
        return None
    return equity_capital + reserves + borrowings + minority - cash - investments


def roiic(nopat_t, nopat_base, ic_t, ic_base, cap=1.0):
    """Return on incremental invested capital = ΔNOPAT / ΔIC over the window.  [S7-8]
    If ΔIC <= 0 the ratio is undefined; it is set to +cap when NOPAT still grew
    (growth with no new capital) and −cap otherwise. Result clamped to [−cap, cap]."""
    if not _ok(nopat_t, nopat_base, ic_t, ic_base):
        return None
    d_nopat, d_ic = nopat_t - nopat_base, ic_t - ic_base
    if d_ic <= 0:
        return cap if d_nopat > 0 else -cap
    return max(-cap, min(cap, d_nopat / d_ic))


# ----------------------------------------------------------------- valuation
def earnings_yield(pat, mcap):
    """E/P = 1 / (P/E). Used instead of P/E so loss years rank correctly."""
    return safe_div(pat, mcap, positive_denominator=True)


def cash_yield(cfo, mcap):
    """CFO/P = 1 / (P/OCF)."""
    return safe_div(cfo, mcap, positive_denominator=True)


def fcf(cfo, capex_purchased):
    """FCF = CFO + Fixed assets purchased (Screener reports capex as a negative number)."""
    if not _ok(cfo, capex_purchased):
        return None
    return cfo + capex_purchased


def multiple(yld):
    """Back from a yield to a multiple (P/E, P/OCF); None when the yield is <= 0."""
    return safe_div(1.0, yld, positive_denominator=True)


def shares_crore(profit_for_eps, eps):
    """Split-adjusted share count (crore) = Profit for EPS (₹ cr) / EPS (₹)."""
    return safe_div(profit_for_eps, eps, positive_denominator=True) if _ok(eps) and eps > 0 else None


# ----------------------------------------------------------------- forensic scores
BENEISH_COEF = dict(const=-4.84, DSRI=0.92, GMI=0.528, AQI=0.404, SGI=0.892,
                    DEPI=0.115, SGAI=-0.172, TATA=4.679, LVGI=-0.327)


def _index(cur, prev):
    """Year-on-year index; neutral 1.0 when undefined (Beneish's convention for missing)."""
    v = safe_div(cur, prev)
    return 1.0 if v is None or v <= 0 else v


def beneish_components(cur: dict, prev: dict):
    """Eight Beneish (1999) indices.  [S7-8]
    cur/prev keys: sales, cogs, rec, soft_assets, ta, dep, ppe, sga, liab, ni, cfo
      soft_assets = TA − (current 'hard' assets + net PPE + investments)
      liab        = current liabilities + long-term debt (all non-equity liabilities)"""
    c, p = cur, prev
    gm = lambda d: safe_div(d["sales"] - d["cogs"], d["sales"], True) if _ok(d["sales"], d["cogs"]) else None  # noqa: E731
    out = {
        "DSRI": _index(safe_div(c["rec"], c["sales"], True), safe_div(p["rec"], p["sales"], True)),
        "GMI": _index(gm(p), gm(c)),
        "AQI": _index(safe_div(c["soft_assets"], c["ta"], True), safe_div(p["soft_assets"], p["ta"], True)),
        "SGI": _index(c["sales"], p["sales"]),
        "DEPI": _index(safe_div(p["dep"], p["dep"] + p["ppe"], True) if _ok(p["dep"], p["ppe"]) else None,
                       safe_div(c["dep"], c["dep"] + c["ppe"], True) if _ok(c["dep"], c["ppe"]) else None),
        "SGAI": _index(safe_div(c["sga"], c["sales"], True), safe_div(p["sga"], p["sales"], True)),
        "LVGI": _index(safe_div(c["liab"], c["ta"], True), safe_div(p["liab"], p["ta"], True)),
        "TATA": safe_div(c["ni"] - c["cfo"], c["ta"], True) if _ok(c["ni"], c["cfo"]) else None,
    }
    return out


def beneish_m(components: dict):
    """M = −4.84 + 0.92 DSRI + 0.528 GMI + 0.404 AQI + 0.892 SGI + 0.115 DEPI
           − 0.172 SGAI + 4.679 TATA − 0.327 LVGI.   M > −2.22 → likely manipulator [S7-8]"""
    if components.get("TATA") is None:
        return None
    return BENEISH_COEF["const"] + sum(BENEISH_COEF[k] * components[k]
                                       for k in ("DSRI", "GMI", "AQI", "SGI", "DEPI", "SGAI", "TATA", "LVGI"))


def altman_z(wc, retained, ebit, mve, total_liab, sales, ta):
    """Public manufacturing Z = 1.2X1 + 1.4X2 + 3.3X3 + 0.6X4 + 1.0X5.  [S7-8]
    Zones: safe > 2.99, grey 1.81–2.99, distress < 1.81."""
    if not _ok(wc, retained, ebit, mve, total_liab, sales, ta) or ta <= 0 or total_liab <= 0:
        return None
    return (1.2 * wc / ta + 1.4 * retained / ta + 3.3 * ebit / ta + 0.6 * mve / total_liab + 1.0 * sales / ta)


def altman_z2(wc, retained, ebit, book_equity, total_liab, ta):
    """Non-manufacturing / emerging-market Z'' = 6.56X1 + 3.26X2 + 6.72X3 + 1.05X4.  [S7-8]
    Zones: safe > 2.60, grey 1.10–2.60, distress < 1.10."""
    if not _ok(wc, retained, ebit, book_equity, total_liab, ta) or ta <= 0 or total_liab <= 0:
        return None
    return 6.56 * wc / ta + 3.26 * retained / ta + 6.72 * ebit / ta + 1.05 * book_equity / total_liab


def ohlson_probability(t_score):
    """Ohlson O-score T -> probability e^T / (1 + e^T).  [S9-10: T = 0.564 -> 63.7%]"""
    return math.exp(t_score) / (1 + math.exp(t_score))


def ols(y: Sequence[float], X: Sequence[Sequence[float]]):
    """Least squares with intercept. Returns [intercept, b1, b2, ...]."""
    import numpy as np
    A = np.column_stack([np.ones(len(y)), np.asarray(X, dtype=float)])
    coef, *_ = np.linalg.lstsq(A, np.asarray(y, dtype=float), rcond=None)
    return coef.tolist()


def roychowdhury_disx_row(disx_t, sales_prev, ta_prev):
    """Regression variables for normal discretionary expenses (Roychowdhury 2006):
         DISX_t / A_{t−1} = α + β1 (1 / A_{t−1}) + β2 (S_{t−1} / A_{t−1}) + ε
    Returns (y, x1, x2) or None. Abnormal DISX = ε (actual − fitted). [S9-12, REM]"""
    if not _ok(disx_t, sales_prev, ta_prev) or ta_prev <= 0:
        return None
    return disx_t / ta_prev, 1.0 / ta_prev, sales_prev / ta_prev


# ----------------------------------------------------------------- gate flags
def payable_days_jump(dpo_t, dpo_prev, abs_days=20, rel=0.25, rel_min_days=10):
    """Stretching payables flatters CFO. Flag if days payable rise >= abs_days, or rise
    >= rel (25%) with at least rel_min_days increase."""
    if not _ok(dpo_t, dpo_prev):
        return None
    d = dpo_t - dpo_prev
    return bool(d >= abs_days or (dpo_prev > 0 and d / dpo_prev >= rel and d >= rel_min_days))


def capex_below_dep_years(capex: Iterable, dep: Iterable, sales: Iterable, sales_prev: Iterable, mult=1.0):
    """Count years where |capex| < mult × depreciation while sales grew (under-investing
    to flatter FCF/margins). Inputs are aligned per year; None years are skipped."""
    n = 0
    for c, d, s, sp in zip(capex, dep, sales, sales_prev):
        if _ok(c, d, s, sp) and abs(c) < mult * d and s > sp:
            n += 1
    return n


def other_income_share(other_income, pbt):
    """Other income (incl. exceptional items) / PBT. Undefined if PBT <= 0."""
    return safe_div(other_income, pbt, positive_denominator=True)


# ----------------------------------------------------------------- scaling
def percentile_rank(x, values: Iterable, higher_is_better: bool = True):
    """Mid-rank percentile 0–100 of x within values (None ignored):
         (n_worse + (n_equal − 1)/2) / (n − 1) × 100 ; 50 when n == 1.
    Identical to the workbook's COUNTIF formula. Rank-based, so robust to outliers."""
    if not _ok(x):
        return None
    vals = [v for v in values if _ok(v)]
    n = len(vals)
    if n == 0:
        return None
    if n == 1:
        return 50.0
    worse = sum(1 for v in vals if (v < x if higher_is_better else v > x))
    equal = sum(1 for v in vals if v == x)
    return (worse + (equal - 1) / 2) / (n - 1) * 100


def history_position(now, history: Iterable, higher_is_better: bool = True):
    """Share of own-history values that are worse than now, 0–100 (ties count half).
    For yields (higher = cheaper) this is 'how cheap is the stock vs its own past'."""
    if not _ok(now):
        return None
    h = [v for v in history if _ok(v)]
    if not h:
        return None
    worse = sum(1 for v in h if (v < now if higher_is_better else v > now))
    eq = sum(1 for v in h if v == now)
    return (worse + 0.5 * eq) / len(h) * 100


def mean_available(xs: Iterable, min_n: int = 1):
    v = [x for x in xs if _ok(x)]
    return sum(v) / len(v) if len(v) >= min_n else None
