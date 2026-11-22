"""Regenerate every validation output from qis.db.

  python tools/run_validation.py --db qis.db --out validation/

Writes:
  backtest_results.xlsx   cohort panel (every company × formation date with scores and
                          outcomes), pooled tests per score variant, per-cohort tables,
                          Gate / flag / class tables, bias register
  sensitivity.xlsx        weight grid (cross-section and back-test), other design choices
  lender_scores.csv       QIS-L for banks / NBFCs
  case_validation.csv     ZEEL, Coffee Day, Kore Digital vs Wipro, HCL Tech
  chart_quintile_spreads.png, chart_pillar_ic.png
"""
import argparse
import os
import subprocess
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from qis_engine.backtest import Backtest, pooled, summarise  # noqa: E402
from qis_engine.lender import score as lender_score  # noqa: E402

BIASES = [
    ("Survivorship / selection", "HIGH",
     "Universe is the Nifty 200 list of Nov 2026 applied to 2020-2025. Companies that were dropped, delisted or failed "
     "are missing; members were partly selected BECAUSE their prices rose. Inflates average returns; cross-sectional "
     "comparisons are less affected but not immune."),
    ("Restated financials", "MEDIUM",
     "Screener shows the latest restated figures (mergers, Ind AS, reclassifications), not as-first-reported numbers."),
    ("Publication lag", "MEDIUM",
     "Statements assumed public 5 months after year-end (SEBI LODR deadline is 60 days for results). Late filers break "
     "this: Coffee Day's FY2019 accounts were published long after Sep 2019, so its 2019 row uses unavailable data."),
    ("Sector labels", "LOW", "Current NSE industry labels are applied to all past dates."),
    ("Design snooping", "MEDIUM",
     "Thresholds and the core-share cap were chosen after looking at FY2026 data, and the weight grid is evaluated on "
     "the same 6 cohorts. Treat weight-sensitivity results as fragility evidence, not as an optimisation."),
    ("Price-only returns", "MEDIUM", "Screener's chart is split-adjusted price, not total return: dividends are excluded, "
     "which penalises high-yield stocks (PSUs, oil marketers)."),
    ("Weekly prices", "LOW", "Chart points are ~weekly; formation and exit prices can be up to 3 weeks stale."),
    ("Corporate actions", "LOW-MEDIUM",
     "Demergers (e.g. Tata Motors, Vedanta, Reliance/Jio Financial) may not be fully adjusted in the price series; "
     "PATANJALI's 2019-20 relisting jump is in the data. Excess returns are measured vs the cohort median to limit this."),
    ("Small sample", "HIGH",
     "Only 6 annual cohorts (2020-2025) have all three pillars; 24-month and 3-year outcomes overlap across cohorts, so "
     "their t-statistics overstate significance."),
    ("Market-cap snapshot", "NONE in back-test",
     "The back-test never uses today's market cap: formation market cap = chart price at formation × split-adjusted shares."),
]


def charts(sm_all, sm_pass, ic_tbl, out_dir):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    blue, orange = "#2a78d6", "#eb6834"
    ink, ink2, grid, surf = "#0b0b0b", "#52514e", "#e6e5e1", "#fcfcfb"
    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 9, "axes.edgecolor": grid,
                         "axes.labelcolor": ink2, "xtick.color": ink2, "ytick.color": ink2})

    # 1. per-cohort top-minus-bottom spreads
    fig, axes = plt.subplots(1, 2, figsize=(11, 3.8), facecolor=surf)
    x = np.arange(len(sm_all))
    labs = [str(f)[:4] for f in sm_all.formation]
    for ax, col, title, fmt in ((axes[0], "XRET_12M_Q5-Q1", "12-month excess return, top minus bottom quintile", "{:+.0%}"),
                                (axes[1], "FWD_CFO_PAT_1Y_Q5-Q1", "Next-year CFO/PAT, top minus bottom quintile", "{:+.2f}")):
        ax.set_facecolor(surf)
        a = sm_all[col].values
        b = sm_pass.set_index("formation").reindex(sm_all.formation)[col].values
        ax.bar(x - 0.2, a, 0.38, color=blue, label="QIS (all scored)", edgecolor=surf, linewidth=2)
        ax.bar(x + 0.2, b, 0.38, color=orange, label="QIS among Gate PASS", edgecolor=surf, linewidth=2)
        ax.axhline(0, color=ink2, linewidth=0.8)
        ax.set_xticks(x, [f"Sep {l}" for l in labs])
        ax.set_title(title, color=ink, fontsize=10, loc="left")
        ax.grid(axis="y", color=grid, linewidth=0.6)
        ax.set_axisbelow(True)
        for s in ("top", "right"):
            ax.spines[s].set_visible(False)
        ax.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _, fmt=fmt: fmt.format(v)))
        ax.legend(frameon=False, fontsize=8, loc="upper left")
    fig.text(0.01, 0.01, "Formation dates 1 Sep; quintiles of QIS within each cohort; medians. Source: Screener.in, qis_engine back-test.",
             color=ink2, fontsize=7)
    fig.tight_layout(rect=(0, 0.04, 1, 1))
    fig.savefig(os.path.join(out_dir, "chart_quintile_spreads.png"), dpi=160, facecolor=surf)
    plt.close(fig)

    # 2. pillar ICs
    fig, axes = plt.subplots(1, 2, figsize=(11, 3.4), facecolor=surf)
    order = ["Level", "Trajectory", "Gap", "QIS (ungated)", "QIS"]
    for ax, col, title in ((axes[0], "XRET_12M", "Rank IC with 12-month excess return"),
                           (axes[1], "FWD_CFO_PAT_1Y", "Rank IC with next-year CFO/PAT")):
        ax.set_facecolor(surf)
        v = ic_tbl.loc[order, col].values
        ax.barh(np.arange(len(order)), v, color=blue, height=0.6, edgecolor=surf, linewidth=2)
        ax.axvline(0, color=ink2, linewidth=0.8)
        ax.set_yticks(np.arange(len(order)), order)
        ax.invert_yaxis()
        for i, val in enumerate(v):
            ax.text(val + (0.008 if val >= 0 else -0.008), i, f"{val:+.2f}", va="center",
                    ha="left" if val >= 0 else "right", color=ink, fontsize=8)
        lim = max(0.1, np.nanmax(np.abs(v)) * 1.35)
        ax.set_xlim(-lim, lim)
        ax.set_title(title, color=ink, fontsize=10, loc="left")
        ax.grid(axis="x", color=grid, linewidth=0.6)
        ax.set_axisbelow(True)
        for s in ("top", "right"):
            ax.spines[s].set_visible(False)
    fig.text(0.01, 0.01, "Mean Spearman correlation across 6 cohorts (2020-2025). Source: Screener.in, qis_engine back-test.",
             color=ink2, fontsize=7)
    fig.tight_layout(rect=(0, 0.05, 1, 1))
    fig.savefig(os.path.join(out_dir, "chart_pillar_ic.png"), dpi=160, facecolor=surf)
    plt.close(fig)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="qis.db")
    ap.add_argument("--out", default="validation")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    here = os.path.dirname(__file__)

    # ---------------- back-test
    bt = Backtest(a.db)
    res = bt.run(range(2020, 2026))
    for c in ("LEVEL", "TRAJECTORY", "GAP", "QIS", "QIS_RAW", "QIS_RANK_KEY"):
        res[c] = pd.to_numeric(res[c], errors="coerce")
    res.attrs = {}
    pkl = os.path.join(a.out, "backtest_panel.pkl")
    res.to_pickle(pkl)
    variants = {"QIS": ("QIS_RANK_KEY", None), "QIS (ungated)": ("QIS_RAW", None),
                "QIS among Gate PASS": ("QIS_RAW", res.GATE == "PASS"),
                "Level": ("LEVEL", None), "Trajectory": ("TRAJECTORY", None), "Gap": ("GAP", None)}
    pooled_tbls, cohort_tbls, ic = [], {}, {}
    for name, (col, sub) in variants.items():
        sm = summarise(res, col, sub)
        cohort_tbls[name] = sm
        p = pooled(sm)
        p.insert(0, "score", name)
        pooled_tbls.append(p)
        ic[name] = p.set_index("outcome")["mean rank IC"]
    pooled_all = pd.concat(pooled_tbls)
    ic_tbl = pd.DataFrame(ic).T
    charts(cohort_tbls["QIS"], cohort_tbls["QIS among Gate PASS"], ic_tbl, a.out)
    r = res[res.QIS_RAW.notna()]
    gate = r.groupby(["formation", "GATE"])[["XRET_12M", "FWD_CFO_PAT_1Y"]].median().unstack()
    flags = []
    for f in ["F_BENEISH", "F_ALTMAN", "F_PAYABLES", "F_CAPEX", "F_DISX", "F_OTHER_INCOME"]:
        t, n = r[r[f] == True], r[r[f] == False]  # noqa: E712
        flags.append({"flag": f, "tripped (company-years)": len(t), "median 12m excess if tripped": t.XRET_12M.median(),
                      "median 12m excess if not": n.XRET_12M.median(), "median next-yr CFO/PAT if tripped": t.FWD_CFO_PAT_1Y.median(),
                      "median next-yr CFO/PAT if not": n.FWD_CFO_PAT_1Y.median()})
    classes = r.groupby("CLASS").agg(company_years=("XRET_12M", "size"), median_12m_excess=("XRET_12M", "median"),
                                     mean_12m_excess=("XRET_12M", "mean"), median_next_yr_cfo_pat=("FWD_CFO_PAT_1Y", "median"))
    keep = ["formation", "company_name", "sector", "latest_fy", "LEVEL", "TRAJECTORY", "GAP", "GATE", "GATE_REASON", "QIS",
            "QIS_RAW", "CLASS", "BENEISH_M", "ALTMAN", "MCAP_NOW", "PRICE_AT_FORMATION", "RET_12M", "XRET_12M", "RET_24M",
            "XRET_24M", "NOW_CFO_PAT_3Y", "FWD_CFO_PAT_1Y", "FWD_CFO_EBITDA_1Y", "FWD_CFO_PAT_3Y", "D_CFO_PAT_3Y"]
    with pd.ExcelWriter(os.path.join(a.out, "backtest_results.xlsx")) as xw:
        pd.DataFrame({"Read me": [
            "Point-in-time back-test of the QIS (qis_engine/backtest.py). Values computed in Python; every row of 'panel' "
            "can be re-derived with: python -m qis_engine --explain style trace via Backtest.scores_as_of(date).",
            "Formation dates: 1 Sep 2020..2025. Each company scored on its latest FY ending >= 5 months earlier.",
            "Market cap at formation = split-adjusted chart price × split-adjusted shares of that FY (no current data).",
            "Outcomes: RET = price return to +12m/+24m; XRET = RET minus cohort median; FWD_CFO_PAT_1Y = CFO/PAT in FY t+1; "
            "FWD_CFO_PAT_3Y = ΣCFO/ΣPAT over t+1..t+3; D_CFO_PAT_3Y = change in 3-yr CFO/PAT from t to t+3.",
            "Quintiles per cohort (5 = top). 'QIS' ranks Gate-fails at the bottom, ordered by their ungated score.",
            "t-stats treat the 6 cohorts as independent observations; overlapping 24m / 3y windows overstate them.",
            "See sheet 'bias_register' before quoting any number."]}).to_excel(xw, sheet_name="README", index=False)
        pooled_all.to_excel(xw, sheet_name="pooled_tests", index=False)
        for name, sm in cohort_tbls.items():
            sm.to_excel(xw, sheet_name=("cohort_" + name.replace(" ", "_").replace("(", "").replace(")", ""))[:31], index=False)
        gate.to_excel(xw, sheet_name="gate_pass_vs_fail")
        pd.DataFrame(flags).to_excel(xw, sheet_name="flags", index=False)
        classes.to_excel(xw, sheet_name="classes")
        res[keep].rename_axis("ticker").reset_index().to_excel(xw, sheet_name="panel", index=False)
        pd.DataFrame(BIASES, columns=["risk", "severity", "what it does / mitigation"]).to_excel(
            xw, sheet_name="bias_register", index=False)

    # ---------------- sensitivity, lenders, cases
    subprocess.run([sys.executable, os.path.join(here, "sensitivity.py"), "--db", a.db, "--bt", pkl,
                    "--out", os.path.join(a.out, "sensitivity.xlsx")], check=True, capture_output=True)
    lender_score(a.db).drop(columns=[]).to_csv(os.path.join(a.out, "lender_scores.csv"))
    subprocess.run([sys.executable, os.path.join(here, "case_validation.py"), "--db", a.db,
                    "--out", os.path.join(a.out, "case_validation.csv")], check=True, capture_output=True)
    pd.set_option("display.width", 250)
    print(pooled_all.round(3).to_string(index=False))
    print("\nwritten to", a.out, sorted(os.listdir(a.out)))


if __name__ == "__main__":
    main()
