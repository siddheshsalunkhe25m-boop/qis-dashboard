"""Build the workbook, recalculate it in LibreOffice and prove every formula cell
equals the Python engine's value.

  python tools/crosscheck_workbook.py --db qis.db --out QIS_calculation.xlsx
"""
import argparse
import json
import math
import os
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from openpyxl import load_workbook  # noqa: E402

from qis_engine import run  # noqa: E402
from qis_engine.workbook import build  # noqa: E402

RECALC = os.environ.get("RECALC", "/root/.claude/skills/synced/6ad66e98-9505-4642-9fc6-b677e5613133_"
                        "19d03043-9910-464f-87bf-e50b2b07ff2e/xlsx/scripts/recalc.py")


def same(a, b, rel=1e-7, abs_=1e-7):
    na = a is None or a == "" or (isinstance(a, float) and math.isnan(a))
    nb = b is None or b == "" or (isinstance(b, float) and math.isnan(b))
    if na or nb:
        return na and nb
    if isinstance(a, bool) or isinstance(b, bool) or isinstance(a, str) or isinstance(b, str):
        return a == b
    a, b = float(a), float(b)
    return abs(a - b) <= max(abs_, rel * max(abs(a), abs(b)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="qis.db")
    ap.add_argument("--out", default="QIS_calculation.xlsx")
    ap.add_argument("--note", default="")
    a = ap.parse_args()
    res = run(a.db)
    layout = build(res, a.out, a.note)
    rc = subprocess.run([sys.executable, RECALC, a.out, "300"], capture_output=True, text=True)
    try:
        out = json.loads(rc.stdout[rc.stdout.index("{"):])
    except ValueError:
        print(rc.stdout[-2000:], rc.stderr[-2000:])
        return 2
    print("recalc:", {k: out.get(k) for k in ("status", "total_formulas", "total_errors")})
    if out.get("total_errors"):
        print(json.dumps(out.get("error_summary"), indent=1)[:3000])
    wb = load_workbook(a.out, data_only=True)
    an, sc = wb["Annual"], wb["Scores"]
    mism, n = [], 0
    for (s, fy), r in layout["rows"].items():
        for k, col in layout["annual_cols"].items():
            pv = res.annual.at[(s, fy), k]
            xv = an[f"{col}{r}"].value
            n += 1
            if not same(xv, None if pv != pv else pv):
                mism.append(("Annual", s, fy, k, pv, xv))
    first = layout["scores_first_row"]
    skip = {"SYMBOL", "NAME", "SECTOR", "LATEST_FY", "GATE_REASON"}
    for i, s in enumerate(res.scores.index):
        r = first + i
        for k, col in layout["scores_cols"].items():
            if k in skip or k.startswith("BC_") or k.startswith("BP_"):
                continue
            pv = res.scores.at[s, k] if k in res.scores.columns else None
            if isinstance(pv, float) and math.isnan(pv):
                pv = None
            xv = sc[f"{col}{r}"].value
            if k in ("ALT_MODEL",) and pv is None:
                continue
            n += 1
            if not same(xv, pv):
                mism.append(("Scores", s, None, k, pv, xv))
    print(f"compared {n} cells; mismatches: {len(mism)}")
    for m in mism[:40]:
        print("  ", m)
    return 0 if not mism and not out.get("total_errors") else 1


if __name__ == "__main__":
    sys.exit(main())
