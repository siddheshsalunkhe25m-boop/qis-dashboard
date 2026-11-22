# Quality Inflection Score (QIS): method and formulas

**User:** an investor / portfolio manager screening the Nifty 200.
**Question:** which non-financial companies' earnings quality is *improving* while the price has *not caught up*,
and which only look like they are improving?
**Scope:** NSE "Financial Services" companies are excluded (banks / NBFCs / insurers have no meaningful inventory,
receivables or capex lines; see `fin_tag` in the data layer).

```
QIS = Gate × (0.35 · Level + 0.35 · Trajectory + 0.30 · Re-rating Gap)        weights: Config / --w-level etc.
```

All pillars are 0–100. **t** = the company's latest fiscal year with Sales, Operating profit, PAT, CFO and Total
assets (FY2026 for March year-ends). Windows are 3 years. Source: Screener.in consolidated annual statements
(standalone where Screener has no consolidated figures; basis is recorded per value).

## 1. Level: how good is earnings quality now (window t−2..t)

| # | Ratio | Formula | Better | Course |
|---|---|---|---|---|
| L1 | 3-yr cumulative CFO/PAT | ΣCFO / ΣPAT (ΣPAT > 0) | higher | S5-6 Apex, S7-8 |
| L2 | Sloan accruals | mean of (PAT − CFO) / avg Total assets | lower | S7-8 Sloan |
| L3 | CFO/EBITDA | ΣCFO / ΣOperating profit (Screener OP = EBITDA ex other income) | higher | S5-6 CCE |
| L4 | Core profit share | min(100%, Σ(PBT − Other income) / ΣPBT); Other income includes exceptional items | higher | S11-12 classification shifting |
| L5 | Incremental ROIC | (NOPAT_t − NOPAT_t−3) / (IC_t − IC_t−3), clamped ±100% | higher | S7-8 ROIIC |

NOPAT = (Operating profit − Depreciation) × (1 − tax), with Screener's effective Tax % clamped to 0–40%.
Invested capital = Equity capital + Reserves + Borrowings + Non-controlling interest − Cash & equivalents − Investments.
If ΔIC ≤ 0, ROIIC = +100% when NOPAT still grew, −100% otherwise.

**Level** = average of the five ratios' percentile ranks across the non-financial universe (at least 3 available).

## 2. Trajectory: is quality improving, steadily, compared with sector peers

* **Δ** for each Level ratio: the 3-year value ending t minus the 3-year value ending t−3, so FY24–26 is compared
  with FY21–23. For Sloan the sign is reversed, so a positive Δ always means improvement.
* **Sector-relative:** each Δ is ranked within its NSE sector. A sector with fewer than 5 scored companies is ranked
  against the whole universe instead.
* **Consistency:** for each ratio, the number of the last 5 years in which it improved on the previous year, averaged
  over the five ratios and scaled to 0–100. The annual ratio is used for L1–L4; the rolling 3-year value is used for
  ROIIC, because single-year ROIIC is noise.

**Trajectory** = 0.70 × mean sector percentile of Δ + 0.30 × consistency.

## 3. Re-rating Gap: has the price caught up?

Multiples are converted to yields, so loss years rank correctly instead of flipping sign:
earnings yield = PAT/Mcap (= 1/P-E), cash yield = CFO/Mcap (= 1/P-OCF), FCF yield = (CFO + capex)/Mcap.

For each yield:
* **Vs own history:** the share of the last 5 fiscal-year-end yields that are lower than today's (ties count half).
  Fiscal-year-end market cap = split-adjusted price on the year-end date × (Profit for EPS ÷ EPS).
* **Vs sector:** the sector percentile of today's yield (today = snapshot market cap against the latest FY's figures).
* Score = average of the two.

**Re-rating Gap** = average of the three yield scores (at least 2 available). A high score means the stock is cheap
against its own past and its peers on cash-based measures.

Session 15-16 reading: P/OCF < P/E (cash yield > earnings yield) means profits are backed by cash.
Level L1 already captures this, because P/OCF ÷ P/E = PAT/CFO.

## 4. Integrity Gate (pass / fail, with the reason shown)

| Flag | Type | Rule (default) | Why |
|---|---|---|---|
| Beneish M-score | HARD | M > −2.22 (8-variable model, course threshold) | manipulation likelihood |
| Altman distress | HARD | Z < 1.81 (manufacturing) / Z″ < 1.10 (non-manufacturing sectors) | distress |
| Payable-days jump | soft | Days payable +20 days, or +25% with at least +10 days, year on year | stretching suppliers inflates CFO |
| Capex below depreciation | soft | \|capex\| < depreciation while sales grew, in ≥ 2 of the last 3 years | under-investment flatters FCF |
| Abnormal discretionary expense | soft | Roychowdhury residual in the bottom 10% | real earnings management: cutting spend to lift profit |
| Other-income-driven profit | soft | Other income (incl. exceptional items) > 25% of PBT | one-off or non-core profit |

**FAIL** if any HARD flag trips or ≥ 2 soft flags trip; a single soft flag shows as a warning in the reason.
A failed Gate sets QIS to 0.

* **Beneish (t vs t−1):** DSRI (receivables/sales), GMI (gross margin, COGS = material cost), AQI (soft assets/TA),
  SGI, DEPI (depreciation / (depreciation + net fixed assets)), SGAI (other expenses/sales), LVGI (non-equity
  liabilities/TA) and TATA ((PAT − CFO)/TA). An index that is undefined is set to 1 (neutral).
* **Altman (latest FY, current market cap):** X1 = (Other assets − current liabilities)/TA; X2 = Reserves/TA;
  X3 = (PBT + Interest)/TA; X4 = Mcap / non-equity liabilities (Z) or Book equity / non-equity liabilities (Z″);
  X5 = Sales/TA.
* **Roychowdhury (2006):** DISX_t/TA_t−1 = α + β1(1/TA_t−1) + β2(Sales_t−1/TA_t−1) + ε, pooled per NSE sector over
  FY2017–26 (sectors with fewer than 3 companies use the whole universe). DISX = Other expenses.

## 5. Classes (thresholds in Config)

| Gate | Trajectory | Gap | Level | Class |
|---|---|---|---|---|
| FAIL | ≥ 50 | any | any | **Fake Improver**: reported improvement that fails the integrity checks |
| FAIL | < 50 | ≥ 50 / < 50 | any | Value Trap / Deteriorating Glamour |
| PASS | ≥ 50 | ≥ 50 | any | **Emerging Quality**: improving, not yet re-rated (the target list) |
| PASS | ≥ 50 | < 50 | any | **Established Quality**: improvement already priced in |
| PASS | < 40 | ≥ 50 | any | **Value Trap**: cheap because quality is deteriorating |
| PASS | < 40 | < 50 | any | **Deteriorating Glamour**: expensive while quality fades |
| PASS | 40–50 | any | ≥ 50 | Established Quality |
| PASS | 40–50 | ≥ 50 / < 50 | < 50 | Value Trap / Deteriorating Glamour |

Companies without enough consecutive history (or data) are labelled **Insufficient data** and given no QIS.

## 6. Scaling

Every 0–100 score is a mid-rank percentile: (number worse + (ties − 1)/2) / (n − 1) × 100. Because it is rank-based,
outliers (a CFO/PAT of 40× in a near-zero-profit year) cannot distort the scores, so no winsorising is needed.

## 7. Proxies forced by public data (Screener without login)

* COGS = Material cost; SG&A and discretionary expense = Other expenses. Screener's split of other expenses into power,
  selling and admin needs a login (HTTP 403).
* Current assets ≈ Other assets; current liabilities ≈ Other liabilities − NCI + short-term borrowings;
  retained earnings ≈ Reserves.
* Market cap history is rebuilt from the split-adjusted price chart; when EPS ≤ 0 the current share count is used.

## 8. Verification

* `tests/test_formulas.py`: formulas checked against the course's worked examples:
  * Apex accrual ratio 4.4%, cash conversion 20%, OCF ratio 0.10
  * 18% balance-sheet accrual; 3.3% cash-flow accrual
  * Healthy Pharma −1.6% vs Growth Pharma 11.0%
  * Company A 6.1% vs Company B 47.6% NOA accrual
  * ROIIC 5% vs 9% cost of debt
  * Ohlson T = 0.564 → 63.7%
  * Classification-shifting core share; the P/E vs P/OCF cases

  Beneish and Altman are tested on hand-worked examples, because the decks give no worked inputs for them.
* `tools/crosscheck_workbook.py`: builds `QIS_calculation.xlsx`, recalculates it in LibreOffice and checks every
  formula cell against the Python engine.
* `python -m qis_engine --explain SYMBOL`: prints the full chain for one company, from line items to the class.

## 9. Validation (summary; full detail in VALIDATION_REPORT.md)

Point-in-time back-test, 6 cohorts (Sep 2020-2025): QIS does not predict 12-month excess returns (top-minus-bottom
quintile −3.4%, t −0.8); among Gate-PASS companies +8.8% (5/6 cohorts, t 1.4, not significant). QIS predicts next-year
CFO/PAT (+0.29, 6/6 cohorts), driven by Level and mostly persistence. Trajectory has no predictive power. Cases: ZEEL
(2017-18) and Kore Digital (2025-26) flagged before their events; Coffee Day (2017-18) and ZEEL (2022) missed.
Survivorship, restated-data and design-snooping risks apply.
