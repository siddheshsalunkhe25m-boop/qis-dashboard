"""Data service for the QIS dashboard.

Loading order (never fails offline):
  1. snapshot  dashboard/snapshot/  (pickles written after every successful scoring run)
  2. qis.db    re-scored with the engine only when the database is newer than the snapshot
  3. if both are missing / broken, the app shows a clear message instead of a traceback.

Live refresh goes through the qis_data layer (requests to Screener.in, 1 request/second).
Every failure is caught and reported; the cached data stays on screen.
"""
from __future__ import annotations

import json
import os
import pickle
import shutil
import socket
import subprocess
import sys
import time
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone

import numpy as np
import pandas as pd

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)

from qis_engine.config import Config  # noqa: E402
from qis_engine.engine import _gate_reason, classify  # noqa: E402

DB = os.environ.get("QIS_DB", os.path.join(ROOT, "qis.db"))
UNIVERSE = os.path.join(ROOT, "data", "ind_nifty200list.csv")
SNAP_DIR = os.path.join(ROOT, "dashboard", "snapshot")
SNAP = os.path.join(SNAP_DIR, "bundle.pkl")
ACTIONS = os.path.join(ROOT, "dashboard", "actions.json")
CALC_XLSX = os.path.join(ROOT, "QIS_calculation.xlsx")
DB_GZ = os.path.join(ROOT, "qis.db.gz")   # compressed copy shipped for hosted deployments (GitHub file limit)


def _bootstrap_db():
    """Hosted copies (e.g. Streamlit Community Cloud) ship qis.db.gz instead of the 200 MB database.
    Unpack it once; date it just before the snapshot so the app opens from the snapshot without re-scoring."""
    if os.path.exists(DB) or not os.path.exists(DB_GZ):
        return
    import gzip
    tmp = DB + ".part"
    try:
        with gzip.open(DB_GZ, "rb") as src, open(tmp, "wb") as dst:
            shutil.copyfileobj(src, dst, 1 << 20)
        os.replace(tmp, DB)
        if os.path.exists(SNAP):
            t = os.path.getmtime(SNAP) - 60
            os.utime(DB, (t, t))
    except OSError:
        if os.path.exists(tmp):
            os.remove(tmp)


DOCS = {"Method (QIS_METHOD.md)": os.path.join(ROOT, "QIS_METHOD.md"),
        "Validation report (VALIDATION_REPORT.md)": os.path.join(ROOT, "VALIDATION_REPORT.md")}


@dataclass
class Bundle:
    scores: pd.DataFrame          # one row per company (engine output)
    annual: pd.DataFrame          # (symbol, fy) annual ratios and 3-yr windows
    panel: pd.DataFrame           # (symbol, fy) Screener input line items
    sources: pd.DataFrame         # symbol × input key -> Screener line item + URL
    companies: pd.DataFrame       # company attributes
    lenders: pd.DataFrame | None  # QIS-L scores
    data_as_of: str               # latest fetch time in the data
    built_at: str                 # when this bundle was scored
    origin: str = "snapshot"      # snapshot | database
    notes: list = field(default_factory=list)


# ----------------------------------------------------------------- loading
def _db_mtime():
    return os.path.getmtime(DB) if os.path.exists(DB) else 0.0


def _data_as_of():
    import sqlite3
    try:
        con = sqlite3.connect(DB)
        v = con.execute("SELECT MAX(fetched_at) FROM audit_log WHERE http_status=200").fetchone()[0]
        con.close()
        return v or "unknown"
    except Exception:  # noqa: BLE001
        return "unknown"


def score_database() -> Bundle:
    """Full engine run on qis.db (≈20 s). Writes a fresh snapshot."""
    from qis_engine import run
    from qis_engine.lender import score as lender_score
    res = run(DB)
    scores = res.scores.copy()
    scores.attrs = {}
    try:
        lenders = lender_score(DB)
    except Exception:  # noqa: BLE001  lenders are optional
        lenders = None
    b = Bundle(scores, res.annual, res.panel, res.sources, res.companies, lenders, _data_as_of(),
               datetime.now(timezone.utc).isoformat(timespec="seconds"), "database")
    save_snapshot(b)
    return b


def save_snapshot(b: Bundle):
    os.makedirs(SNAP_DIR, exist_ok=True)
    tmp = SNAP + ".tmp"
    with open(tmp, "wb") as f:
        pickle.dump(replace(b, origin="snapshot", notes=[]), f)
    os.replace(tmp, SNAP)


def load_snapshot() -> Bundle | None:
    try:
        with open(SNAP, "rb") as f:
            b = pickle.load(f)
        b.origin = "snapshot"
        return b
    except Exception:  # noqa: BLE001
        return None


def load_bundle() -> Bundle:
    """Snapshot if it is current; re-score when the database is newer; fall back to the
    snapshot (with a note) if re-scoring fails. Raises RuntimeError only if nothing is usable."""
    _bootstrap_db()
    snap = load_snapshot()
    snap_t = os.path.getmtime(SNAP) if snap else 0.0
    if snap and snap_t >= _db_mtime():
        return snap
    if os.path.exists(DB):
        try:
            return score_database()
        except Exception as e:  # noqa: BLE001
            if snap:
                snap.notes.append(f"Could not re-score the database ({type(e).__name__}: {e}); showing the last snapshot.")
                return snap
            raise RuntimeError(f"Scoring failed and no snapshot exists: {e}") from e
    if snap:
        snap.notes.append("Database file not found; showing the last snapshot.")
        return snap
    raise RuntimeError("No data: neither qis.db nor dashboard/snapshot/bundle.pkl was found.")


# ----------------------------------------------------------------- settings (re-score without re-running the engine)
@dataclass
class Settings:
    w_level: float = 0.35
    w_traj: float = 0.35
    w_gap: float = 0.30
    beneish_threshold: float = -2.22
    beneish_hard: bool = True

    def is_default(self):
        return self == Settings()


def apply_settings(scores: pd.DataFrame, s: Settings) -> pd.DataFrame:
    """Recompute Gate, QIS and class from stored pillar scores and flags.
    Weights are normalised to sum to 1. Beneish can be a hard or a soft flag."""
    d = scores.copy()
    tot = s.w_level + s.w_traj + s.w_gap
    wl, wt, wg = (s.w_level / tot, s.w_traj / tot, s.w_gap / tot) if tot > 0 else (1 / 3, 1 / 3, 1 / 3)
    cfg = Config(w_level=wl, w_traj=wt, w_gap=wg, beneish_threshold=s.beneish_threshold)
    bm = pd.to_numeric(d["BENEISH_M"], errors="coerce")
    d["F_BENEISH"] = [None if pd.isna(m) else bool(m > s.beneish_threshold) for m in bm]
    t = lambda x: x is True or x == True  # noqa: E731,E712
    soft = ["F_PAYABLES", "F_CAPEX", "F_DISX", "F_OTHER_INCOME"] + ([] if s.beneish_hard else ["F_BENEISH"])
    hard = ["F_ALTMAN"] + (["F_BENEISH"] if s.beneish_hard else [])
    d["SOFT_FLAGS"] = d[soft].apply(lambda r: int(sum(t(x) for x in r)), axis=1)
    d["HARD_FLAGS"] = d[hard].apply(lambda r: int(sum(t(x) for x in r)), axis=1)
    d["GATE"] = np.where((d.HARD_FLAGS > 0) | (d.SOFT_FLAGS >= cfg.soft_fail_count), "FAIL", "PASS")
    d["GATE_REASON"] = [_gate_reason(r, cfg) for _, r in d.iterrows()]
    if not s.beneish_hard:
        d["GATE_REASON"] = d["GATE_REASON"].str.replace("HARD Beneish", "soft Beneish", regex=False)
    for c in ("LEVEL", "TRAJECTORY", "GAP"):
        d[c] = pd.to_numeric(d[c], errors="coerce")
    d["QIS"] = np.where(d[["LEVEL", "TRAJECTORY", "GAP"]].notna().all(axis=1),
                        (d.GATE == "PASS") * (wl * d.LEVEL + wt * d.TRAJECTORY + wg * d.GAP), np.nan)
    d["CLASS"] = [classify(r, cfg) for _, r in d.iterrows()]
    d["QIS_RANK"] = d["QIS"].rank(ascending=False, method="min")
    return d


# ----------------------------------------------------------------- actions (Watchlist / Deep-dive / Avoid)
ACTION_CHOICES = ["Watchlist", "Deep-dive", "Avoid"]


def load_actions() -> dict:
    try:
        with open(ACTIONS, encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return {}


def save_action(symbol: str, action: str | None, note: str = "", store: dict | None = None) -> tuple[dict, bool]:
    """Persist to dashboard/actions.json; returns (actions, saved_to_disk)."""
    acts = store if store is not None else load_actions()
    if action:
        acts[symbol] = {"action": action, "note": note.strip(),
                        "updated": datetime.now().strftime("%Y-%m-%d %H:%M")}
    else:
        acts.pop(symbol, None)
    try:
        tmp = ACTIONS + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(acts, f, indent=1)
        os.replace(tmp, ACTIONS)
        return acts, True
    except OSError:
        return acts, False


# ----------------------------------------------------------------- live refresh
def screener_reachable(timeout=4.0) -> bool:
    try:
        socket.create_connection(("www.screener.in", 443), timeout=timeout).close()
    except OSError:
        return False
    try:
        import requests
        r = requests.get("https://www.screener.in/", timeout=timeout,
                         headers={"User-Agent": "Mozilla/5.0"})
        return r.status_code < 500
    except Exception:  # noqa: BLE001
        return False


def refresh_live(symbols=None, max_age_days=7.0, force=False, progress=None) -> dict:
    """Refetch stale (or given) companies from Screener.in, then re-score.
    Returns a summary dict; never raises (errors are returned in 'error')."""
    replay = os.environ.get("QIS_REPLAY")          # test hook: serve requests from a capture file
    if not replay and not screener_reachable():
        return {"ok": False, "error": "Screener.in is not reachable from this machine (offline, proxy or firewall). "
                                      "Nothing was changed; the cached data is still shown."}
    try:
        from qis_data import DataLayer
        backup = DB + ".bak"
        if os.path.exists(DB):
            shutil.copy2(DB, backup)       # roll back if the run corrupts the cache
        dl = DataLayer(DB, UNIVERSE, replay=replay)
        todo = list(symbols) if symbols else (list(dl.universe) if force else dl.stale_symbols(None, max_age_days))
        if not todo:
            return {"ok": True, "fetched": [], "message": "Everything is fresh (fetched within "
                                                          f"{max_age_days:.0f} days). Nothing to refresh."}
        counts = {"ok": 0, "partial": 0, "failed": 0}          # per-company outcomes
        t0 = time.time()
        for i, sym in enumerate(todo, 1):
            if progress:
                eta = (time.time() - t0) / max(i - 1, 1) * (len(todo) - i + 1) if i > 1 else None
                progress(i, len(todo), sym, eta)
            res = dl.refresh([sym], force=True)
            for k in counts:
                counts[k] += res[k]
        if counts["ok"] + counts["partial"] == 0:
            shutil.copy2(backup, DB)       # nothing usable came back: keep the old cache
            return {"ok": False, "error": f"All {len(todo)} fetches failed; the cache was left unchanged.",
                    **{f"n_{k}": v for k, v in counts.items()}}
        b = score_database()
        return {"ok": True, "fetched": todo, **{f"n_{k}": v for k, v in counts.items()}, "data_as_of": b.data_as_of}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}: {e}. The cached data is still shown."}


# ----------------------------------------------------------------- calculation workbook
def calc_workbook_status() -> tuple[bool, str]:
    """(is_current, message) for the live-formula calculation workbook."""
    if not os.path.exists(CALC_XLSX):
        return False, "not built yet"
    if os.path.getmtime(CALC_XLSX) < _db_mtime():
        return False, "older than the data; rebuild to match"
    return True, "matches the current data"


def build_calc_workbook() -> tuple[bool, str]:
    """Rebuild QIS_calculation.xlsx from qis.db. Recalculates with LibreOffice when available;
    otherwise Excel recalculates on open (fullCalcOnLoad)."""
    try:
        from openpyxl import load_workbook
        from openpyxl.workbook.properties import CalcProperties

        from qis_engine import run
        from qis_engine.workbook import build
        tmp = CALC_XLSX + ".building.xlsx"
        build(run(DB), tmp, f"Built {datetime.now():%Y-%m-%d %H:%M} from qis.db (data as of {_data_as_of()[:10]}).")
        wb = load_workbook(tmp)
        wb.calculation = CalcProperties(fullCalcOnLoad=True)
        wb.save(tmp)
        soffice = shutil.which("soffice") or shutil.which("libreoffice")
        msg = "built; Excel will calculate the formulas when you open it"
        if soffice:
            out = os.path.dirname(tmp)
            r = subprocess.run([soffice, "--headless", "--calc", "--convert-to", "xlsx", "--outdir",
                                os.path.join(out, "_recalc"), tmp], capture_output=True, timeout=600)
            conv = os.path.join(out, "_recalc", os.path.basename(tmp))
            if r.returncode == 0 and os.path.exists(conv):
                shutil.move(conv, tmp)
                msg = "built and recalculated"
        os.replace(tmp, CALC_XLSX)
        return True, msg
    except Exception as e:  # noqa: BLE001
        return False, f"{type(e).__name__}: {e}"
