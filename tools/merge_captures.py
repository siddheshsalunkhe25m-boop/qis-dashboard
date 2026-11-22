"""Merge several browser capture files into one replay file (later responses win per URL).

  python tools/merge_captures.py out.json capture1.json capture2.json ...
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from qis_data.transport import canonical_url  # noqa: E402


def main(out, *ins):
    by_url, meta = {}, []
    for p in ins:
        c = json.load(open(p, encoding="utf-8"))
        meta.append({"file": p, "captured_at": c.get("captured_at"), "n": len(c["responses"])})
        for r in c["responses"]:
            if r.get("status") == 200 or canonical_url(r["url"]) not in by_url:
                by_url[canonical_url(r["url"])] = r
    out_obj = {"captured_at": max(m["captured_at"] for m in meta if m["captured_at"]),
               "note": "merged anonymous Screener captures", "sources": meta,
               "symbols": sorted({r["symbol"] for r in by_url.values()}), "responses": list(by_url.values())}
    json.dump(out_obj, open(out, "w", encoding="utf-8"))
    print(f"{len(by_url)} unique responses, {len(out_obj['symbols'])} symbols -> {out}")


if __name__ == "__main__":
    sys.path.insert(0, ".")
    main(*sys.argv[1:])
