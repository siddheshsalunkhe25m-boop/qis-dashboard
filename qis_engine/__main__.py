"""Command line:

  python -m qis_engine --db qis.db                       # scores -> qis_scores.csv
  python -m qis_engine --db qis.db --xlsx QIS_calculation.xlsx
  python -m qis_engine --db qis.db --w-level 0.4 --w-traj 0.4 --w-gap 0.2
  python -m qis_engine --db qis.db --explain TCS          # step-by-step trace for one company
"""
import argparse
import dataclasses

from .config import Config
from .engine import run
from .explain import explain

COLS = ["company_name", "sector", "latest_fy", "CLASS", "QIS", "GATE", "LEVEL", "TRAJECTORY", "GAP",
        "W_CFO_PAT", "W_SLOAN", "W_CFO_EBITDA", "W_CORE", "W_ROIIC", "PE_NOW", "POCF_NOW", "FCFY_NOW",
        "BENEISH_M", "ALT_MODEL", "ALTMAN", "SOFT_FLAGS", "HARD_FLAGS", "GATE_REASON"]


def main(argv=None):
    ap = argparse.ArgumentParser(prog="qis_engine")
    ap.add_argument("--db", default="qis.db")
    ap.add_argument("--csv", default="qis_scores.csv")
    ap.add_argument("--xlsx", help="also write the live-formula calculation workbook")
    ap.add_argument("--explain", metavar="SYMBOL")
    for f in dataclasses.fields(Config):
        if f.type in ("float", "int", float, int):
            ap.add_argument("--" + f.name.replace("_", "-"), type=float, dest=f.name)
    a = ap.parse_args(argv)
    over = {f.name: (int(getattr(a, f.name)) if f.type in ("int", int) else getattr(a, f.name))
            for f in dataclasses.fields(Config) if getattr(a, f.name, None) is not None}
    cfg = Config(**over)
    res = run(a.db, cfg)
    if a.explain:
        print(explain(res, a.explain))
        return
    out = res.scores[COLS].sort_values("QIS", ascending=False)
    out.to_csv(a.csv)
    print(out[["CLASS", "QIS", "GATE", "LEVEL", "TRAJECTORY", "GAP"]].round(1).head(25).to_string())
    print(f"\n{len(out)} companies -> {a.csv}")
    print(out.CLASS.value_counts().to_string())
    if a.xlsx:
        from .workbook import build
        build(res, a.xlsx)
        print(f"workbook -> {a.xlsx} (recalculate in Excel or with LibreOffice)")


if __name__ == "__main__":
    main()
