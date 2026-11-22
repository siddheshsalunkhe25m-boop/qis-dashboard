"""SQLite cache: companies, tidy facts, prices, raw responses and the audit log.

One file holds everything, so the app works offline and the submission has a
single verifiable data file. Raw responses are kept (gzip) so the parse can be
re-run offline without refetching.
"""
from __future__ import annotations

import gzip
import hashlib
import sqlite3
from contextlib import contextmanager

SCHEMA = """
CREATE TABLE IF NOT EXISTS companies (
  symbol TEXT PRIMARY KEY,
  company_name TEXT, nse_industry TEXT, isin TEXT,
  screener_id TEXT, warehouse_id TEXT, page_url TEXT,
  layout TEXT,              -- 'lender' | 'standard'  (from Screener layout)
  fin_tag TEXT,             -- 'financial_lender' | 'financial_other' | 'non_financial'
  year_end_month INTEGER, n_annual_years INTEGER, first_fy INTEGER, last_fy INTEGER,
  latest_basis TEXT,        -- basis of the latest annual column: consolidated | standalone
  last_attempt_at TEXT, last_success_at TEXT,
  status TEXT,              -- ok | partial | failed
  error TEXT
);
CREATE TABLE IF NOT EXISTS facts (
  symbol TEXT NOT NULL, statement TEXT NOT NULL, parent TEXT NOT NULL DEFAULT '',
  line_item TEXT NOT NULL, period_label TEXT NOT NULL,
  period_end TEXT, fiscal_year INTEGER, period_type TEXT, period_months INTEGER,
  basis TEXT, value REAL, unit TEXT NOT NULL, source TEXT,
  source_url TEXT, fetched_at TEXT,
  PRIMARY KEY (symbol, statement, parent, line_item, period_label, unit)
);
CREATE INDEX IF NOT EXISTS ix_facts_item ON facts(line_item, fiscal_year);
CREATE TABLE IF NOT EXISTS prices (
  symbol TEXT NOT NULL, date TEXT NOT NULL, metric TEXT NOT NULL, value REAL,
  source TEXT NOT NULL, source_url TEXT, fetched_at TEXT,
  PRIMARY KEY (symbol, date, metric, source)
);
CREATE TABLE IF NOT EXISTS raw_responses (
  url TEXT PRIMARY KEY, symbol TEXT, kind TEXT, http_status INTEGER,
  fetched_at TEXT, sha256 TEXT, body_gz BLOB
);
CREATE TABLE IF NOT EXISTS audit_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id TEXT, mode TEXT, symbol TEXT, kind TEXT, url TEXT,
  http_status INTEGER, ok INTEGER, attempt INTEGER, bytes INTEGER,
  fetched_at TEXT, elapsed_ms INTEGER, note TEXT
);
CREATE TABLE IF NOT EXISTS runs (
  run_id TEXT PRIMARY KEY, mode TEXT, started_at TEXT, finished_at TEXT,
  n_companies INTEGER, n_ok INTEGER, n_partial INTEGER, n_failed INTEGER
);
"""

FACT_COLS = ["symbol", "statement", "parent", "line_item", "period_label", "period_end",
             "fiscal_year", "period_type", "period_months", "basis", "value", "unit",
             "source", "source_url", "fetched_at"]
COMPANY_COLS = ["symbol", "company_name", "nse_industry", "isin", "screener_id", "warehouse_id",
                "page_url", "layout", "fin_tag", "year_end_month", "n_annual_years", "first_fy",
                "last_fy", "latest_basis", "last_attempt_at", "last_success_at", "status", "error"]


class Store:
    def __init__(self, path: str):
        self.path = path
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)

    @contextmanager
    def tx(self):
        try:
            yield self.conn
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise

    # ---------------- audit + raw
    def log_request(self, run_id, mode, symbol, kind, resp):
        self.conn.execute(
            "INSERT INTO audit_log(run_id,mode,symbol,kind,url,http_status,ok,attempt,bytes,"
            "fetched_at,elapsed_ms,note) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (run_id, mode, symbol, kind, resp.url, resp.status, int(resp.ok), resp.attempts,
             len(resp.text or ""), resp.fetched_at, resp.elapsed_ms, resp.error))
        if resp.ok:
            body = (resp.text or "").encode("utf-8")
            self.conn.execute(
                "INSERT OR REPLACE INTO raw_responses VALUES (?,?,?,?,?,?,?)",
                (resp.url, symbol, kind, resp.status, resp.fetched_at,
                 hashlib.sha256(body).hexdigest(), gzip.compress(body)))
        self.conn.commit()

    def raw(self, url):
        r = self.conn.execute("SELECT * FROM raw_responses WHERE url=?", (url,)).fetchone()
        return None if r is None else (gzip.decompress(r["body_gz"]).decode("utf-8"), r["fetched_at"])

    # ---------------- companies
    def get_company(self, symbol):
        r = self.conn.execute("SELECT * FROM companies WHERE symbol=?", (symbol,)).fetchone()
        return dict(r) if r else None

    def upsert_company(self, rec: dict):
        old = self.get_company(rec["symbol"]) or {}
        merged = {c: rec.get(c, old.get(c)) for c in COMPANY_COLS}
        self.conn.execute(
            f"INSERT OR REPLACE INTO companies({','.join(COMPANY_COLS)}) "
            f"VALUES ({','.join('?' * len(COMPANY_COLS))})",
            [merged[c] for c in COMPANY_COLS])

    # ---------------- facts / prices
    def replace_facts(self, symbol, facts):
        self.conn.execute("DELETE FROM facts WHERE symbol=?", (symbol,))
        self.conn.executemany(
            f"INSERT OR REPLACE INTO facts({','.join(FACT_COLS)}) VALUES ({','.join('?' * len(FACT_COLS))})",
            [[symbol if c == "symbol" else f.get(c) for c in FACT_COLS] for f in facts])

    def replace_prices(self, symbol, source, rows, source_url, fetched_at):
        self.conn.execute("DELETE FROM prices WHERE symbol=? AND source=?", (symbol, source))
        self.conn.executemany(
            "INSERT OR REPLACE INTO prices VALUES (?,?,?,?,?,?,?)",
            [(symbol, d, m, v, source, source_url, fetched_at) for d, m, v in rows])

    def start_run(self, run_id, mode, started_at, n):
        self.conn.execute("INSERT OR REPLACE INTO runs VALUES (?,?,?,?,?,?,?,?)",
                          (run_id, mode, started_at, None, n, 0, 0, 0))
        self.conn.commit()

    def finish_run(self, run_id, finished_at, n_ok, n_partial, n_failed):
        self.conn.execute("UPDATE runs SET finished_at=?, n_ok=?, n_partial=?, n_failed=? WHERE run_id=?",
                          (finished_at, n_ok, n_partial, n_failed, run_id))
        self.conn.commit()
