# QIS validation report: lender variant, back-test, case studies, weight sensitivity

Data: Screener.in public pages captured anonymously on 22 Nov 2026 (prices to 20 Nov 2026).
Code: `qis_engine/` (lender.py, backtest.py), `tools/run_validation.py` regenerates every number below
into `validation/`.

## Headline findings

1. **The score does not predict stock returns in this sample.** Over 6 annual cohorts (Sep 2020 – Sep 2025)
   the top-minus-bottom QIS quintile earned **−3.4%** 12-month excess return (t = −0.8; positive in 3 of 6
   cohorts). This test of the "price hasn't caught up" thesis fails.
2. **The Integrity Gate is the main reason.** Companies that fail the Gate (mostly on the Beneish M-score)
   *out*-performed those that pass in 4 of 6 cohorts. The Gate fails 31–54% of scored companies per cohort;
   Beneish at −2.22 alone trips for 31% of company-years, mostly fast growers. Among **Gate-PASS** companies only, QIS has a positive but not significant return
   spread: **+8.8%** at 12 months (5 of 6 cohorts, t = 1.4) and +25.6% at 24 months (5 of 5, t = 1.8, with
   overlapping windows).
3. **The score predicts future cash conversion, but this is mostly persistence.** The top quintile's next-year
   CFO/PAT is higher by **+0.29** (6 of 6 cohorts, t = 4.1) and its next-3-year CFO/PAT by +0.32 (4 of 4). Almost
   all of this comes from the **Level** pillar. The top quintile's cash conversion then *falls* (Δ 3-yr CFO/PAT
   −0.45, 0 of 4 cohorts positive): it mean-reverts rather than improving further.
4. **The Trajectory pillar, the "inflection" idea itself, shows no predictive power** for returns (IC +0.01) or
   future cash conversion (IC +0.03). This is the most important negative result for the project's thesis.
5. **Cases: 2 of 4 pre-event tests separated the case from clean peers, and 2 did not.**
   * Separated: ZEEL before the Jan 2019 pledge crash (Gate FAIL on Beneish, 18th–28th percentile) and Kore Digital
     before SEBI's Sep 2026 order (Gate FAIL from 2022 on; 19th percentile).
   * Missed: Coffee Day before Jul 2019 (Gate PASS with one soft flag: other income was ~100% of PBT) and ZEEL before
     SEBI's Jun 2023 order (Gate PASS, 67th percentile).
   * One false positive: Wipro failed the Gate in 2022.
6. **The lender variant (QIS-L) is a profitability and valuation screen, not an earnings-quality detector.**
   Screener's public data has no provisions, no capital adequacy (CRAR) and Net NPA for only 14 of 31 lenders.
   No lender fails its Gate.
7. **Weights matter less than the Gate.** Across all 66 weight combinations, top-20 lists overlap 60–100% with the
   base. Among Gate-PASS companies the return spread is positive for 99% of weight sets; with the Gate applied it is
   negative for 93% of them.

Status: these are honest in-sample results on a small, survivorship-biased sample (see §5). They do not justify
claiming QIS finds mispriced stocks. They do support using **Level** as a cash-quality screen and suggest
re-designing the Gate.

---

## 1. Lender variant (QIS-L) for banks and NBFCs

**Why a separate model.** For a lender, CFO is driven by loan-book and deposit growth, there is no inventory, and
receivables *are* the business. So CFO/PAT, Sloan accruals, CFO/EBITDA, capex-vs-depreciation, payable days,
Beneish and Altman are all meaningless for lenders.

**Ratios used** (3-year windows, from Screener's lender layout; `qis_engine/lender.py`):

| Pillar | Ratio | Direction |
|---|---|---|
| Level | ROA = ΣPAT / Σavg total assets | higher |
| | ROE = ΣPAT / Σavg (equity + reserves) | higher |
| | Pre-tax margin on total income = ΣPBT / Σ(Revenue + Other income) | higher |
| | Equity / assets (latest) | higher |
| | ROA stability = −stdev of 5 annual ROAs | higher |
| | Net NPA % (latest quarter, where Screener shows it) | lower |
| Trajectory | Δ of ROA, ROE, pre-tax margin, equity/assets (window now vs 3 yrs ago), Δ Net NPA (4 quarters), ranked within peer group (banks vs non-bank lenders); 0.7 × Δ + 0.3 × years ROA improved of last 5 | |
| Gap | Earnings yield (1/PE) and book yield (1/PB) vs own last-5 FY-ends and vs peers | |
| Gate | HARD: loss in latest FY. SOFT (fail at 2): Net NPA up ≥ 0.5 pp in 4 quarters; ROA down ≥ 0.5 pp; equity/assets < 6%; other income > 50% of income | |

**Results (31 lenders, 29 scored).**
* Top: PFC 77, REC 73, LIC Housing 69, Muthoot 62, Canara 60.
* Bottom: AB Capital 20, IDFC First 24, AU Bank 24, IndusInd 27, Federal 35.
* Not scored: IREDA and Tata Capital lack enough history.
* Full table: `validation/lender_scores.csv`.

**Limitations (state these when using QIS-L):**
* No provisions or credit cost (bundled into "Expenses"), no CRAR / CET1, no CASA, no NIM on earning assets, no
  slippage or restructured-book data. *Asset quality is the core of lender earnings quality and is mostly
  invisible here.*
* Net NPA is in Screener's quarterly table for only **14 of 31** lenders, and only for ~13 quarters.
* Consolidated bank statements include insurance and AMC subsidiaries (HDFC Bank FY26: financing profit
  −₹40,511 cr against other income ₹1,46,848 cr). That is why margin is measured on *total* income and why
  "Financing Margin %" and any core-vs-other-income split are not used.
* **The Gate is effectively inert:** 0 of 31 fail; only one soft flag trips (Kotak, ROA drop). IndusInd's
  FY25 derivative-accounting lapse is *not* flagged, although it ranks 26th of 29.
* No back-test: 31 companies, and NPA history covers only 3 years.

## 2. Back-test (point-in-time)

**Design** (`qis_engine/backtest.py`):
* **Formation dates:** 1 Sep of 2020–2025. These are the only years with the 6+ years of history Trajectory needs;
  Screener's history starts in FY2015.
* **Statements used:** each company is scored on its latest fiscal year ending ≥ 5 months before formation, so
  FY Mar-t is used from 1 Sep t and Dec-year-end FYs from 1 Jun of the next year.
* **Market cap at formation:** split-adjusted chart price at formation × split-adjusted shares of that FY. No
  current snapshot is used.
* **Point-in-time inputs:** percentiles, sector ranks and the Roychowdhury regression use only companies and years
  available at formation.
* **Outcomes:**
  * 12- and 24-month price return, minus the cohort median (robust to outliers such as Patanjali's relisting).
  * Next-year CFO/PAT and CFO/EBITDA.
  * Next-3-year CFO/PAT, and its change.
* **Cohort sizes:** 96, 116, 122, 125, 125, 135 scored companies.

**Look-ahead test:** for the 2021 and 2023 formations, I deleted every statement after each company's scoring year
and every price after the formation date, then rescored. Level, Trajectory, Gap, QIS, Beneish, Altman, abnormal
discretionary expense, Gate and class were all identical. **The scoring code uses no future data.** The remaining
look-ahead risks are in the data itself (§5).

**Pooled results** (mean over cohorts of the top-minus-bottom quintile median; rank IC = Spearman):

| Score | 12m excess return | 24m excess return | Next-yr CFO/PAT | Next-3-yr CFO/PAT | Δ 3-yr CFO/PAT |
|---|---|---|---|---|---|
| **QIS** (as specified) | −3.4% (t −0.8; 3/6) | +1.4% (2/5) | **+0.29 (t 4.1; 6/6)** | +0.32 (4/4) | −0.45 (0/4) |
| QIS without Gate | −1.8% (3/6) | −0.4% (1/5) | +0.44 (5/6) | +0.36 (4/4) | −0.69 (0/4) |
| QIS among Gate PASS | **+8.8% (t 1.4; 5/6)** | +25.6% (t 1.8; 5/5)* | +0.30 (4/6) | +0.08 (4/4) | −0.64 (0/4) |
| Level only | +6.2% (4/6) | −2.2% (2/5) | **+0.69 (t 6.6; 6/6)** | +0.82 (4/4) | −0.79 (0/4) |
| Trajectory only | −1.6% (2/6) | −7.3% (2/5) | 0.00 (4/6) | −0.05 (1/4) | −0.35 (1/4) |
| Gap only | +1.7% (4/6) | +23.8% (2/5) | +0.25 (5/6) | +0.13 (3/4) | −0.15 (0/4) |

\* 24-month and 3-year windows overlap across cohorts, so their t-statistics overstate significance.

![Quintile spreads by cohort](validation/chart_quintile_spreads.png)
![Which pillar predicts what](validation/chart_pillar_ic.png)

**Gate and flags** (company-years 2020–2025):

| | 12m excess, flag tripped | 12m excess, not tripped | Next-yr CFO/PAT, tripped | Next-yr CFO/PAT, not tripped |
|---|---|---|---|---|
| Beneish M > −2.22 (222) | 0.0% | −2.3% | **1.10** | **1.32** |
| Altman distress (56) | +2.5% | −1.5% | 2.37 | 1.21 |
| Payable-days jump (100) | +5.3% | −2.7% | 1.23 | 1.18 |
| Capex < depreciation while growing (162) | −4.6% | −0.1% | 1.28 | 1.23 |
| Abnormal discretionary expense (67) | −0.4% | −1.3% | **1.07** | **1.28** |
| Other income > 25% of PBT (188) | +2.7% | −2.1% | 1.39 | 1.20 |

* Gate PASS minus FAIL, median 12m excess by cohort: −10.3, −12.2, +6.4, −29.5, −1.1, +2.7 pp, so PASS
  underperformed in 4 of 6 cohorts.
* Next-year CFO/PAT: PASS higher in the last 4 cohorts.
* Reading: Beneish and the discretionary-expense flag do pick out *lower future cash conversion* (their
  earnings-quality meaning holds), but not lower returns. Altman "distress" in this universe mostly catches
  PSUs and utilities with high CFO/PAT, which is a poor fit for its purpose here.

**Classes** (median 12m excess / company-years):

| Class | Median 12m excess | Company-years |
|---|---|---|
| Emerging Quality | +2.7% | 79 |
| Fake Improver | +4.2% | 125 |
| Established Quality | −2.3% | 176 |
| Deteriorating Glamour | −2.3% | 222 |
| Value Trap | −7.3% | 117 |

Value Trap is the worst, as intended. But **Fake Improver did not underperform**, so the label is not validated on
12-month returns. Fake Improvers do have weaker next-year CFO/PAT (1.26) than Emerging (1.35) and Established
(1.39) Quality.

## 3. Case validation

Each case and peer is scored inside the full Nifty 200 cohort on 1 Sep each year, using only data published
by then (`validation/case_validation.csv`).

The QIS percentile is relative to the Nifty 200 non-financials. Before 2020, Trajectory cannot be computed, so a
*partial* score is shown: Gate × mean(Level, Gap).

| Case (event) | Scoring date (FY used) | Gate and reason | Score percentile | Peers (Wipro / HCL) | Separated? |
|---|---|---|---|---|---|
| ZEEL (pledge crash 25 Jan 2019) | Sep 2017 (FY17) | FAIL: Beneish −1.89; other income 49% of PBT | 19 (partial) | 62 / 75 | **Yes** |
| | Sep 2018 (FY18) | FAIL: Beneish −1.57; Sloan 8.7%, 3-yr CFO/PAT 0.45 | 25 (partial) | 83 / 75 | **Yes** |
| ZEEL (SEBI order 12 Jun 2023) | Sep 2022 (FY22) | PASS | 67 (Established Quality) | 27 / 92 | **No** |
| Coffee Day (29–31 Jul 2019) | Sep 2017 (FY17) | PASS (1 soft flag: other income 100% of PBT) | 59 (partial) | 62 / 75 | **No** |
| | Sep 2018 (FY18) | PASS (1 soft flag: other income 96% of PBT; Beneish −2.24, just inside) | 67 (partial) | 83 / 75 | **No** |
| Kore Digital (SEBI order ~23 Sep 2026) | Sep 2025 (FY25) | FAIL: Beneish −0.30 | 19 (Value Trap) | 99 / 96 | **Yes** |
| | Sep 2026 (FY26) | FAIL: Beneish −2.19 | 19 (Value Trap) | 99 / 79 | **Yes** |

**Why the misses happened, and what the data shows:**
* **Coffee Day.** The diversion (₹3,535 cr to MACEL, booked as advances) became visible only in the FY2019
  statements: advances jumped from ₹270 cr to ₹1,189 cr while cash of ₹2,367 cr sat beside ₹7,214 cr of borrowings.
  Those accounts were published long after Jul 2019. Before the event, the only signal was that **other income was
  almost all of PBT**. QIS saw it as one soft flag and needed two.
  * Note: the Sep 2019 row uses FY2019 data on the 5-month-lag assumption; that is a look-ahead for this late filer.
* **ZEEL 2023.** The alleged diversion was through guarantees and letters of comfort for promoter-group loans, which
  are off-balance-sheet (course S7-8: "appears in P&L: mostly no"). Ratio models cannot see it.
* **Kore Digital** was flagged every year from FY2022, before the subsidiaries that SEBI says inflated revenue were
  acquired (31 Dec 2024):
  * Beneish +0.83 and +1.61 in FY22–23
  * payable days 75 → 286 → 668
  * abnormal discretionary expense in the bottom percentile

  As an SME with very high sales growth it would also be flagged by Beneish's growth term, so the flag is right
  here but not specific.
* **Wipro false positive (Sep 2022):** Beneish −2.17 on post-COVID growth, then the Gate failed it. HCL Tech passed
  every year.

## 4. Sensitivity to weights (`validation/sensitivity.xlsx`)

* **Cross-section today (66 weight sets on a 0.1 grid):**
  * Spearman correlation with the base QIS is 0.92–1.00 (median 0.98). Among Gate-PASS companies only it is
    0.69–1.00 (median 0.90).
  * Top-20 overlap with the base is 60–100% (median 80%); top-quintile overlap 57–100%.
  * Extreme single-pillar weights change the list most (Trajectory-only: 60% overlap).
  * Classes never change, because they depend on the pillar scores, not the weights.
* **Back-test by weight set:**
  * With the Gate applied, the 12m return spread lies between −11.8% and +2.5% and is positive for only 7% of
    weight sets.
  * Among Gate-PASS companies it lies between −1.4% and +18.8%, is positive for 99% of sets, and has t > 2 for
    38% of sets.
  * The forward CFO/PAT spread is positive for every set (+0.03 to +0.57). It is largest when Level dominates.
  * These are in-sample results on 6 cohorts. **They show which conclusions are robust; they must not be used to pick
    "optimal" weights.**
* **Other choices:**
  * Beneish threshold: −1.78 instead of −2.22 cuts today's Gate failures from 55 to 39 of 140 fully scored.
  * Trajectory blend: moving it between 100% Δ and 50/50 Δ/consistency changes Trajectory ranks very little
    (Spearman ≥ 0.97).

## 5. Look-ahead and other bias risks

| Risk | Severity | Effect / mitigation |
|---|---|---|
| **Survivorship / selection** | HIGH | Universe = Nifty 200 list of Nov 2026 applied back to 2020. Dropped, delisted and failed firms are missing, and members were partly selected because their prices rose. Inflates average returns; cross-sectional spreads are less affected but not immune. |
| **Restated financials** | MEDIUM | Screener shows latest restated figures, not as-first-reported numbers. |
| **Publication lag** | MEDIUM | 5 months assumed; late filers break it (Coffee Day FY2019). |
| **Design snooping** | MEDIUM | Thresholds and the 100% core-share cap were set after seeing FY2026 data; weights are tested on the same cohorts. |
| **Small sample** | HIGH | 6 cohorts; overlapping 24m / 3y windows. |
| **Price-only returns** | MEDIUM | Dividends are excluded, which penalises high-yield PSUs and oil marketers. |
| Corporate actions | LOW–MEDIUM | Demergers may not be fully adjusted; excess returns are measured vs the cohort median. |
| Sector labels | LOW | Current NSE labels are used for all past dates. |
| Weekly prices | LOW | Prices can be up to 3 weeks stale at formation and exit. |
| Market-cap snapshot | none in back-test | Formation market cap is built from price × shares at that date. |

## 6. What the evidence suggests changing (not implemented; your call)

1. **Make Beneish a soft flag, or use −1.78.** At −2.22 it mostly flags growth and, as a hard veto, destroys the
   score's return signal. It still adds information on future cash conversion.
2. **Make "other income ≥ ~75% of PBT" a hard flag.** It was Coffee Day's only pre-event signal.
3. **Add a cash-plus-debt flag** (large cash balance alongside rising borrowings and rising advances: the Coffee
   Day / Satyam pattern) and a related-party-advances flag from annual-report notes. Ratios alone cannot see
   ZEEL-type off-balance-sheet guarantees.
4. **Re-think Trajectory** (no predictive power here). Options: shorter windows, or acceleration in Level rather
   than window differences. Or present QIS honestly as a *cash-quality screen with a valuation overlay* rather than an
   "inflection" detector.
5. For QIS-L, source provisions, CRAR and NPA from annual reports or RBI data before using it for decisions.

## Reproduce

```bash
python tools/run_validation.py --db qis.db --out validation   # back-test, sensitivity, lenders, cases, charts
python -m pytest tests/                                        # formula unit tests
```
