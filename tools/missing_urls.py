"""List URLs the last replay run asked for but the capture did not contain.

  python tools/missing_urls.py qis.db  > missing.json
Feed the list to the browser (fetch each URL anonymously, 1/s), merge, and re-run the
refresh; repeat until nothing is missing (standalone schedules appear only after the
standalone page has been captured).
"""
import json
import sqlite3
import sys

db = sys.argv[1]
con = sqlite3.connect(db)
run = con.execute("SELECT run_id FROM runs ORDER BY started_at DESC LIMIT 1").fetchone()[0]
rows = con.execute("SELECT DISTINCT symbol, kind, url FROM audit_log WHERE run_id=? AND note='not captured'",
                   (run,)).fetchall()
print(json.dumps([{"symbol": s, "kind": k, "url": u} for s, k, u in rows]))
