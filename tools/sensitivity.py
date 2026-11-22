"""Sensitivity of QIS results to the pillar weights (and two other design choices).

  python tools/sensitivity.py --db qis.db --bt /tmp/bt.pkl --out sensitivity.xlsx

(a) Current cross-section: every weight triple on a 0.1 grid (66 combinations).
    Spearman correlation with the base QIS ranking, overlap of the top-20 and top-quintile lists.
    Classes do not depend on the weights (they use the pillar scores), so they never change.
(b) Back-test: per weight triple, the pooled top-minus-bottom 12m excess return and the
    forward CFO/PAT spread. These are IN-SAMPLE numbers on 6 cohorts: they describe how
    fragile the result is; they must not be used to pick 'the best' weights.
(c) Other choices: Beneish threshold (−2.22 vs −1.78), Trajectory blend (Δ vs consistency).
"""
import argparse
import itertools
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from qis_engine import run  # noqa: E402
from qis_engine.backtest import pooled, summarise  # noqa: E402

GRID = [(round(a, 1), round(b, 1), round(1 - a - b, 1))
        for a in np.arange(0, 1.01, 0.1) for b in np.arange(0, 1.01 - a, 0.1) if 1 - a - b > -1e-9]
NAMED = {"Base (0.35/0.35/0.30)": (0.35, 0.35, 0.30), "Equal (1/3 each)": (1 / 3, 1 / 3, 1 / 3),
         "Level only": (1, 0, 0), "Trajectory only": (0, 1, 0), "Gap only": (0, 0, 1),
         "No Gap (0.5/0.5/0)": (0.5, 0.5, 0), "No Level (0/0.5/0.5)": (0, 0.5, 0.5),
         "No Trajectory (0.5/0/0.5)": (0.5, 0, 0.5)}


def qis(df, w, gate=True):
    raw = w[0] * df.LEVEL + w[1] * df.TRAJECTORY + w[2] * df.GAP
    return raw * (df.GATE == "PASS") if gate else raw


def overlap(a, b, k):
    ta, tb = set(a.nlargest(k).index), set(b.nlargest(k).index)
    return len(ta & tb) / k


def cross_section(scores):
    s = scores[scores[["LEVEL", "TRAJECTORY", "GAP"]].notna().all(axis=1)]
    base = qis(s, NAMED["Base (0.35/0.35/0.30)"])
    k5 = max(1, len(s) // 5)
    rows = []
    for w in GRID + list(NAMED.values()):
        q = qis(s, w)
        rows.append({"w_level": w[0], "w_traj": w[1], "w_gap": w[2],
                     "name": next((n for n, v in NAMED.items() if np.allclose(v, w)), ""),
                     "spearman_vs_base": q.rank().corr(base.rank()),
                     "spearman_vs_base_PASS_only": q[s.GATE == "PASS"].rank().corr(base[s.GATE == "PASS"].rank()),
                     "top20_overlap": overlap(q + 1e-9 * s.LEVEL, base + 1e-9 * s.LEVEL, 20),
                     "top_quintile_overlap": overlap(q + 1e-9 * s.LEVEL, base + 1e-9 * s.LEVEL, k5)})
    return pd.DataFrame(rows).drop_duplicates(["w_level", "w_traj", "w_gap"])


def backtest_by_weights(bt):
    rows = []
    for w in GRID + list(NAMED.values()):
        d = bt.copy()
        d["S"] = np.where(d.GATE == "PASS", 1000, 0) + qis(d, w, gate=False)
        d["S_PASS"] = qis(d, w, gate=False)
        p_all = pooled(summarise(d, "S", metrics=["XRET_12M", "FWD_CFO_PAT_1Y"])).set_index("outcome")
        p_pass = pooled(summarise(d, "S_PASS", d.GATE == "PASS", metrics=["XRET_12M", "FWD_CFO_PAT_1Y"])).set_index("outcome")
        rows.append({"w_level": w[0], "w_traj": w[1], "w_gap": w[2],
                     "name": next((n for n, v in NAMED.items() if np.allclose(v, w)), ""),
                     "XRET12 Q5-Q1 (all)": p_all.at["XRET_12M", "mean Q5-Q1"], "t": p_all.at["XRET_12M", "t(spread)"],
                     "XRET12 Q5-Q1 (Gate PASS)": p_pass.at["XRET_12M", "mean Q5-Q1"], "t ": p_pass.at["XRET_12M", "t(spread)"],
                     "CFO/PAT 1y Q5-Q1 (all)": p_all.at["FWD_CFO_PAT_1Y", "mean Q5-Q1"],
                     "t  ": p_all.at["FWD_CFO_PAT_1Y", "t(spread)"]})
    return pd.DataFrame(rows).drop_duplicates(["w_level", "w_traj", "w_gap"])


def other_choices(scores, bt):
    s = scores[scores[["LEVEL", "TRAJECTORY", "GAP"]].notna().all(axis=1)].copy()
    out = []
    # Beneish threshold
    for thr in (-2.22, -1.78):
        fb = s.BENEISH_M > thr
        fail = (fb | (s.F_ALTMAN == True)) | (s.SOFT_FLAGS >= 2)  # noqa: E712
        out.append({"choice": f"Beneish threshold {thr}", "Gate FAIL (today)": int(fail.sum()),
                    "scored": len(s)})
    # Trajectory blend
    for wd in (1.0, 0.7, 0.5):
        t = wd * s.TRAJ_DELTA + (1 - wd) * s.CONSISTENCY
        base_t = 0.7 * s.TRAJ_DELTA + 0.3 * s.CONSISTENCY
        out.append({"choice": f"Trajectory = {wd:.1f}·Δ + {1 - wd:.1f}·consistency",
                    "Spearman Trajectory vs base": t.rank().corr(base_t.rank()), "scored": len(s)})
    return pd.DataFrame(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="qis.db")
    ap.add_argument("--bt", default="/tmp/bt.pkl")
    ap.add_argument("--out", default="sensitivity.xlsx")
    a = ap.parse_args()
    scores = run(a.db).scores.copy()
    scores.attrs = {}
    for c in ("LEVEL", "TRAJECTORY", "GAP", "TRAJ_DELTA", "CONSISTENCY", "BENEISH_M"):
        scores[c] = scores[c].astype(float)
    bt = pd.read_pickle(a.bt)
    cs, bw, oc = cross_section(scores), backtest_by_weights(bt), other_choices(scores, bt)
    with pd.ExcelWriter(a.out) as xw:
        cs.to_excel(xw, sheet_name="cross_section_FY26", index=False)
        bw.to_excel(xw, sheet_name="backtest_by_weights", index=False)
        oc.to_excel(xw, sheet_name="other_choices", index=False)
    pd.set_option("display.width", 250)
    print(cs[cs.name != ""].round(3).to_string(index=False))
    print("\nall 66 weight sets: Spearman vs base  min %.2f  median %.2f ; top-20 overlap min %.0f%% median %.0f%%"
          % (cs.spearman_vs_base.min(), cs.spearman_vs_base.median(), 100 * cs.top20_overlap.min(), 100 * cs.top20_overlap.median()))
    print(bw[bw.name != ""].round(3).to_string(index=False))
    print("\nback-test across 66 weight sets: XRET12 spread (all) range %.3f..%.3f, share > 0: %.0f%%; "
          "Gate-PASS spread range %.3f..%.3f, share > 0: %.0f%%"
          % (bw["XRET12 Q5-Q1 (all)"].min(), bw["XRET12 Q5-Q1 (all)"].max(), 100 * (bw["XRET12 Q5-Q1 (all)"] > 0).mean(),
             bw["XRET12 Q5-Q1 (Gate PASS)"].min(), bw["XRET12 Q5-Q1 (Gate PASS)"].max(),
             100 * (bw["XRET12 Q5-Q1 (Gate PASS)"] > 0).mean()))
    print(oc.round(3).to_string(index=False))


if __name__ == "__main__":
    main()
