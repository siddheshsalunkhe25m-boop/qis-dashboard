"""Unit tests: QIS formulas vs hand-worked examples from the course sessions.

Run:  python -m pytest tests/ -v      (or: python tests/test_formulas.py)

Session examples are reproduced with the numbers printed on the slides; the expected
value is the slide's own answer. Beneish and Altman have no worked inputs in the
decks (the Infosys slide shows only final scores), so those cases are hand-worked
here, with the arithmetic written out, and labelled OWN EXAMPLE.
"""
import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from qis_engine import formulas as F  # noqa: E402


def close(a, b, tol=1e-4):
    return a is not None and abs(a - b) <= tol


# ------------------------------------------------ Sessions 5-6: Apex Auto Components (JPMorgan case)
def test_apex_accrual_ratio_s5():
    # (NI − CFO) / avg TA = (105 − 45) / ((1500 + 1200)/2) = 60 / 1350 = 4.4%
    assert close(F.sloan_ratio(105, 45, 1500, 1200), 0.044444)


def test_apex_cash_conversion_efficiency_s5():
    # CFO / EBITDA = 45 / 225 = 20%
    assert close(F.cash_conversion(45, 225), 0.20)


def test_apex_ocf_ratio_s5():
    # CFO / current liabilities = 45 / 450 = 0.10
    assert close(F.ocf_ratio(45, 450), 0.10)


def test_apex_cfo_pat_two_years_s5():
    # FY25 CFO/PAT = 135/90 = 1.50 ; FY26 = 45/105 = 0.43 ; 2-yr cumulative = 180/195 = 0.923
    assert close(F.cfo_to_pat(135, 90), 1.5)
    assert close(F.cfo_to_pat(45, 105), 0.428571)
    assert close(F.cumulative_ratio([135, 45], [90, 105]), 0.923077)


# ------------------------------------------------ Sessions 7-8: accrual measures
def test_sloan_band_s7():
    # Sloan bands: 0–5% low, 5–10% moderate, 10–20% high, >20% very high. 4.4% -> low.
    assert F.sloan_ratio(105, 45, 1500, 1200) < 0.05


def test_bs_accrual_18pct_s7():
    # NOA 2024 = 12,000 ; NOA 2023 = 10,000 ; (12,000 − 10,000) / 11,000 = 18%
    assert close(F.bs_accrual_ratio(12000, 10000), 0.181818)


def test_cf_accrual_3_3pct_s7():
    # [10,000 − (8,500 + 500)] / 30,000 = 3.3%
    assert close(F.cf_accrual_ratio(10000, 8500, 500, 30000), 0.033333)


def test_healthy_vs_growth_pharma_s7():
    # Healthy Pharma FY26: (200 − 220) / ((1,250 + 1,320)/2 = 1,285) = −1.6%
    assert close(F.cf_accrual_ratio(200, 220, 0, (1250 + 1320) / 2), -0.015564)
    # Growth Pharma FY26: (200 − 20) / ((1,250 + 2,030)/2 = 1,640) = 11.0%
    assert close(F.cf_accrual_ratio(200, 20, 0, (1250 + 2030) / 2), 0.109756)
    # As a check, the same pair through the NOA balance-sheet accrual: Growth Pharma NOA jumps 62%
    assert close(F.bs_accrual_ratio(2030, 1250), 0.475610)


def test_company_a_b_noa_exercise_s7():
    # Company A: OA = receivables + inventory + PPE (cash excluded); OL = trade payables
    a1 = F.noa(200 + 300 + 500, 200)          # 800
    a2 = F.noa(220 + 320 + 560, 250)          # 850
    assert (a1, a2) == (800, 850)
    assert close(F.bs_accrual_ratio(a2, a1), 0.060606)   # slide: 6.1%
    # Company B: receivables and inventory "exploded"
    b1 = F.noa(200 + 300 + 500, 200)          # 800
    b2 = F.noa(500 + 450 + 600, 250)          # 1,300
    assert close(F.bs_accrual_ratio(b2, b1), 0.476190)   # slide: 47.6%


def test_roiic_power_company_s7():
    # Power company: ₹5,000 cr new project, ROIIC 5% vs debt cost 9% -> value destruction.
    # ΔNOPAT = 250 on ΔIC = 5,000 -> 5%.
    r = F.roiic(nopat_t=1850, nopat_base=1600, ic_t=15000, ic_base=10000)
    assert close(r, 0.05) and r < 0.09


def test_roiic_edge_cases():
    assert F.roiic(120, 100, 900, 1000) == 1.0      # NOPAT grew with less capital -> +cap
    assert F.roiic(80, 100, 900, 1000) == -1.0      # shrinking on both -> −cap
    assert F.roiic(300, 100, 1100, 1000) == 1.0     # 200% clamped to cap


def test_nopat_and_invested_capital():
    # EBIT = 500 − 100 = 400 ; tax 25% -> NOPAT 300 ; tax clamped at 40%
    assert close(F.nopat(500, 100, 0.25), 300)
    assert close(F.nopat(500, 100, 0.90), 240)
    # IC = equity + reserves + debt + minority − cash − investments (session: Equity + Debt − Excess cash)
    assert F.invested_capital(100, 900, 400, 50, 150, 200) == 1100


# ------------------------------------------------ Sessions 11-12: classification shifting
def test_classification_shifting_core_share_s11():
    # Slide table (no tax): original column PBT 400 with non-operating income 800
    # -> core share (400 − 800)/400 = −100%. After "income shift" (200 of non-op income
    # moved into sales) non-op income is 600 -> core share −50%. Net profit is unchanged
    # but core earnings look better: why the gate also checks other income / PBT.
    assert close(F.core_profit_share(400, 800), -1.0)
    assert close(F.core_profit_share(400, 600), -0.5)
    # exceptional loss (negative other income) -> share > 100% is capped at 100%
    assert F.core_profit_share(100, -40) == 1.0
    assert F.other_income_share(800, 400) > 0.25 and F.other_income_share(600, 400) > 0.25


# ------------------------------------------------ Sessions 15-16: P/E vs P/OCF
def test_pe_vs_pocf_s15():
    # Case 1: P/E > P/OCF -> OCF > earnings -> quality. Mcap 1,000; PAT 50 (P/E 20); CFO 80 (P/OCF 12.5)
    ey, cy = F.earnings_yield(50, 1000), F.cash_yield(80, 1000)
    assert close(F.multiple(ey), 20) and close(F.multiple(cy), 12.5)
    assert F.multiple(cy) < F.multiple(ey)          # P/OCF < P/E -> quality earnings
    # Case 2: CFO 30 -> P/OCF 33.3 > P/E 20 -> red flag
    assert F.multiple(F.cash_yield(30, 1000)) > F.multiple(ey)
    # Loss year: P/E undefined (None), yield ranks it last instead of flipping sign
    assert F.earnings_yield(-10, 1000) is None or F.multiple(F.earnings_yield(-10, 1000)) is None


# ------------------------------------------------ Sessions 9-10: Ohlson (logistic conversion)
def test_ohlson_probability_s9():
    assert close(F.ohlson_probability(0.564), 0.637, 1e-3)    # slide: 63.7%
    assert close(F.ohlson_probability(-3), 0.0474, 1e-4)      # 4.74%
    assert close(F.ohlson_probability(-2.5), 0.0759, 1e-4)    # Company A: 7.59%
    assert close(F.ohlson_probability(0.5), 0.6225, 1e-4)     # Company B: 62.25%


# ------------------------------------------------ Beneish M (OWN EXAMPLE, course formula S7-8)
def test_beneish_own_example():
    cur = dict(sales=1200, cogs=720, rec=240, soft_assets=100, ta=2000, dep=90, ppe=810,
               sga=180, liab=900, ni=150, cfo=60)
    prev = dict(sales=1000, cogs=580, rec=150, soft_assets=80, ta=1800, dep=80, ppe=720,
                sga=140, liab=720, ni=120, cfo=110)
    c = F.beneish_components(cur, prev)
    # DSRI = (240/1200)/(150/1000) = 0.20/0.15        = 1.333333
    # GMI  = (420/1000)/(480/1200) = 0.42/0.40        = 1.05
    # AQI  = (100/2000)/(80/1800)  = 0.05/0.044444    = 1.125
    # SGI  = 1200/1000                                = 1.2
    # DEPI = (80/800)/(90/900)     = 0.10/0.10        = 1.0
    # SGAI = (180/1200)/(140/1000) = 0.15/0.14        = 1.071429
    # LVGI = (900/2000)/(720/1800) = 0.45/0.40        = 1.125
    # TATA = (150 − 60)/2000                          = 0.045
    expect = dict(DSRI=1.333333, GMI=1.05, AQI=1.125, SGI=1.2, DEPI=1.0, SGAI=1.071429, LVGI=1.125, TATA=0.045)
    for k, v in expect.items():
        assert close(c[k], v), (k, c[k], v)
    # M = −4.84 + 1.226667 + 0.5544 + 0.4545 + 1.0704 + 0.115 − 0.184286 + 0.210555 − 0.367875 = −1.760639
    m = F.beneish_m(c)
    assert close(m, -1.760639)
    assert m > -2.22          # flagged as likely manipulator


def test_beneish_neutral_when_prior_zero():
    cur = dict(sales=100, cogs=50, rec=10, soft_assets=5, ta=200, dep=5, ppe=50, sga=10, liab=80, ni=10, cfo=12)
    prev = dict(cur, rec=0)
    assert F.beneish_components(cur, prev)["DSRI"] == 1.0


# ------------------------------------------------ Altman (OWN EXAMPLES, course formulas S7-8)
def test_altman_manufacturing_safe_own_example():
    # X1 = 300/1600 = 0.1875 ; X2 = 500/1600 = 0.3125 ; X3 = 150/1600 = 0.09375
    # X4 = 2400/800 = 3.0 ; X5 = 2000/1600 = 1.25
    # Z = 0.225 + 0.4375 + 0.309375 + 1.8 + 1.25 = 4.021875  (> 2.99 safe)
    assert close(F.altman_z(300, 500, 150, 2400, 800, 2000, 1600), 4.021875)


def test_altman_manufacturing_distress_own_example():
    # X1 = −100/1500 ; X2 = 50/1500 ; X3 = 20/1500 ; X4 = 300/1200 ; X5 = 900/1500
    # Z = −0.08 + 0.046667 + 0.044 + 0.15 + 0.6 = 0.760667  (< 1.81 distress)
    z = F.altman_z(-100, 50, 20, 300, 1200, 900, 1500)
    assert close(z, 0.760667) and z < 1.81


def test_altman_z2_non_manufacturing_own_example():
    # Z'' = 6.56(0.1875) + 3.26(0.3125) + 6.72(0.09375) + 1.05(800/800)
    #     = 1.23 + 1.01875 + 0.63 + 1.05 = 3.92875  (> 2.60 safe)
    assert close(F.altman_z2(300, 500, 150, 800, 800, 1600), 3.92875)


# ------------------------------------------------ REM: Roychowdhury discretionary expenses
def test_roychowdhury_regression_recovers_coefficients():
    # y = 0.02 + 5·(1/A) + 0.10·(S/A) exactly -> OLS returns (0.02, 5, 0.10), residuals 0
    rows = [(a, s) for a, s in [(100, 150), (200, 260), (400, 300), (800, 900), (50, 90), (300, 420)]]
    y, X = [], []
    for a, s in rows:
        yy, x1, x2 = 0.02 + 5 / a + 0.10 * s / a, 1 / a, s / a
        y.append(yy)
        X.append([x1, x2])
    coef = F.ols(y, X)
    assert all(close(c, e, 1e-9) for c, e in zip(coef, [0.02, 5, 0.10]))
    yy, x1, x2 = F.roychowdhury_disx_row(disx_t=30, sales_prev=300, ta_prev=200)
    assert (yy, x1, x2) == (0.15, 0.005, 1.5)


# ------------------------------------------------ Gate flags
def test_payable_days_jump():
    assert F.payable_days_jump(75, 50) is True        # +25 days
    assert F.payable_days_jump(52, 40) is True        # +30%, +12 days
    assert F.payable_days_jump(13, 10) is False       # +30% but only +3 days
    assert F.payable_days_jump(55, 50) is False


def test_capex_below_depreciation_while_growing():
    # years: (capex, dep, sales, sales_prev)
    n = F.capex_below_dep_years(capex=[-50, -120, -40], dep=[100, 100, 100],
                                sales=[1100, 1200, 1150], sales_prev=[1000, 1100, 1200])
    assert n == 1   # yr1 yes; yr2 capex > dep; yr3 sales fell
    n = F.capex_below_dep_years([-50, -60, -70], [100, 100, 100], [1100, 1200, 1300], [1000, 1100, 1200])
    assert n == 3


# ------------------------------------------------ Scaling
def test_percentile_rank_matches_excel_definition():
    vals = [10, 20, 20, 30, 40]
    assert F.percentile_rank(10, vals) == 0
    assert F.percentile_rank(40, vals) == 100
    assert F.percentile_rank(20, vals) == (1 + 0.5) / 4 * 100       # 37.5
    assert F.percentile_rank(10, vals, higher_is_better=False) == 100
    assert F.percentile_rank(5, [5]) == 50
    assert F.percentile_rank(None, vals) is None


def test_history_position():
    # now yield 6% vs own history [4,5,6,7,8]% -> 2 worse + 0.5 tie = 2.5/5 = 50
    assert F.history_position(0.06, [0.04, 0.05, 0.06, 0.07, 0.08]) == 50
    assert F.history_position(0.09, [0.04, 0.05]) == 100


if __name__ == "__main__":
    n = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            n += 1
    print(f"{n} tests passed")


# ------------------------------------------------ Classification rule tree
def test_classification_rules():
    from types import SimpleNamespace as NS
    from qis_engine.config import Config
    from qis_engine.engine import classify
    c = Config()
    k = lambda L, T, G, gate="PASS": classify(NS(LEVEL=L, TRAJECTORY=T, GAP=G, GATE=gate), c)  # noqa: E731
    assert k(40, 70, 70) == "Emerging Quality"          # improving, not re-rated
    assert k(80, 70, 30) == "Established Quality"       # improving, already priced
    assert k(80, 45, 30) == "Established Quality"       # stable high quality
    assert k(30, 20, 80) == "Value Trap"                # cheap, deteriorating
    assert k(70, 20, 20) == "Deteriorating Glamour"     # expensive, deteriorating
    assert k(30, 45, 30) == "Deteriorating Glamour"     # weak, stable, expensive
    assert k(30, 45, 70) == "Value Trap"                # weak, stable, cheap
    assert k(60, 80, 80, "FAIL") == "Fake Improver"     # improvement fails integrity checks
    assert k(60, 30, 80, "FAIL") == "Value Trap"
    assert k(60, 30, 20, "FAIL") == "Deteriorating Glamour"
    assert k(None, 50, 50) == "Insufficient data"


def test_qis_weights_must_sum_to_one():
    from qis_engine.config import Config
    assert Config().weights_ok()
    assert not Config(w_level=0.5).weights_ok()
