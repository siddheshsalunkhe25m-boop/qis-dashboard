"""Command line for the AI layer.

  python -m qis_ai status
  python -m qis_ai explain APLAPOLLO
  python -m qis_ai memo APLAPOLLO [--out memo.md]
  python -m qis_ai screen "emerging quality in capital goods"
  python -m qis_ai anomalies [--top 15]
  python -m qis_ai appendix
Set ANTHROPIC_API_KEY to use the model; otherwise template text is produced.
"""
import argparse
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)


def _ctx():
    from dashboard import service as S
    from qis_engine.config import Config
    from qis_ai.features import Context
    b = S.load_bundle()
    return Context(S.apply_settings(b.scores, S.Settings()), b.annual, b.panel, Config(), b.data_as_of)


def main(argv=None):
    from qis_ai import AIClient, anomaly_briefing, deep_dive_memo, explain_improvement, nl_screen
    from qis_ai.appendix import export
    ap = argparse.ArgumentParser(prog="python -m qis_ai")
    ap.add_argument("cmd", choices=["status", "explain", "memo", "screen", "anomalies", "appendix"])
    ap.add_argument("arg", nargs="?")
    ap.add_argument("--top", type=int, default=15)
    ap.add_argument("--out")
    ap.add_argument("--show-tags", action="store_true", help="keep [F#] fact IDs in the printed text")
    a = ap.parse_args(argv)
    client = AIClient()
    if a.cmd == "status":
        print(client.status(), "| log:", client.log.path)
        return
    if a.cmd == "appendix":
        print(export(client.log))
        return
    ctx = _ctx()
    if a.cmd in ("explain", "memo"):
        sym = (a.arg or "").upper()
        if sym not in ctx.sc.index:
            sys.exit(f"unknown or unscored symbol {sym!r}")
        res = (explain_improvement if a.cmd == "explain" else deep_dive_memo)(sym, ctx, client)
    elif a.cmd == "screen":
        res = nl_screen(a.arg or "", ctx, client)
    else:
        res = anomaly_briefing(ctx, client, a.top)
    text = res.text if a.show_tags else res.clean
    print(f"[{res.badge()}] {res.verification.summary()}")
    if res.note:
        print("note:", res.note)
    print()
    print(text)
    if a.cmd == "screen" and res.data is not None:
        print()
        print(res.data[["company", "sector", "class", "gate", "QIS", "LEVEL", "TRAJECTORY", "GAP"]].round(1).to_string())
    if a.out:
        with open(a.out, "w", encoding="utf-8") as fh:
            fh.write(res.clean)
        print("written", a.out)


if __name__ == "__main__":
    main()
