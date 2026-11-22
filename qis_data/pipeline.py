"""Orchestration: fetch one company, refresh stale ones, export tidy data."""
from __future__ import annotations

import csv
import logging
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

from . import config
from .parse import parse_chart, parse_company_page, parse_schedule
from .store import Store
from .transport import LiveTransport, ReplayTransport, canonical_url, now_iso

log = logging.getLogger("qis_data")


# ----------------------------------------------------------------- universe
def load_universe(csv_path: str) -> dict:
    """Nifty 200 CSV -> {symbol: {company_name, nse_industry, isin}}"""
    out = {}
    with open(csv_path, encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            sym = (row.get("Symbol") or "").strip()
            if sym:
                out[sym] = {"company_name": row.get("Company Name", "").strip(),
                            "nse_industry": row.get("Industry", "").strip(),
                            "isin": row.get("ISIN Code", "").strip()}
    return out


def fin_tag(layout: str | None, nse_industry: str | None) -> str:
    """Three-way tag agreed with the user.

    financial_lender : Screener shows the lender layout (banks, NBFCs, HFCs, IRFC/PFC/REC)
    financial_other  : NSE 'Financial Services' but normal layout (insurers, AMCs,
                       exchanges, brokers, fintechs)
    non_financial    : everything else
    """
    if layout == "lender":
        return "financial_lender"
    if (nse_industry or "") == config.NSE_FINANCIAL_INDUSTRY:
        return "financial_other"
    return "non_financial"


# ----------------------------------------------------------------- URLs
def page_url(symbol: str, consolidated: bool = True) -> str:
    s = quote(symbol, safe="")
    return canonical_url(f"/company/{s}/consolidated/" if consolidated else f"/company/{s}/")


def schedule_url(company_id: str, parent: str, section: str, consolidated: bool) -> str:
    # Screener's flag is presence-based: `consolidated=` (any value, even "false")
    # returns consolidated figures; leaving it out returns standalone. Never send =false.
    q = f"parent={quote(parent, safe='')}&section={section}"
    if consolidated:
        q += "&consolidated="
    return canonical_url(f"/api/company/{company_id}/schedules/?{q}")


def chart_url(company_id: str) -> str:
    return canonical_url(f"/api/company/{company_id}/chart/?q={config.CHART_QUERY}&days={config.CHART_DAYS}")


# ----------------------------------------------------------------- client
class DataLayer:
    """Entry point.

    dl = DataLayer("qis.db", "data/ind_nifty200list.csv")              # live
    dl = DataLayer("qis.db", universe_csv, replay="capture.json")      # offline replay
    dl.refresh()                     # fetch only missing / stale / failed companies
    df = dl.long()                   # tidy long DataFrame
    """

    def __init__(self, db_path: str, universe_csv: str, replay: str | None = None,
                 use_yfinance: bool = False, min_interval: float = config.MIN_INTERVAL_SEC):
        self.store = Store(db_path)
        self.universe = load_universe(universe_csv)
        self.run_id = None
        cb = self._on_request
        self.transport = (ReplayTransport(replay, on_request=cb) if replay
                          else LiveTransport(min_interval=min_interval, on_request=cb))
        self.use_yfinance = use_yfinance

    def _on_request(self, resp, kind, symbol):
        self.store.log_request(self.run_id, self.transport.mode, symbol, kind, resp)

    # ---------------------------------------------------------- one company
    def fetch_company(self, symbol: str, prices: bool = True) -> dict:
        """Fetch + parse + store one company. Returns its companies-table record."""
        uni = self.universe.get(symbol, {})
        attempt_at = now_iso()
        rec = {"symbol": symbol, "last_attempt_at": attempt_at, **uni}
        notes = []

        # 1. page: consolidated first, standalone page only if that 404s.
        #    (A /consolidated/ page with no consolidated data returns 200 with
        #    "(S)" columns; the basis is then recorded per column.)
        resp = self.transport.get(page_url(symbol, True), "page", symbol)
        consolidated_page = True
        if resp.status == 404:
            consolidated_page = False
            resp = self.transport.get(page_url(symbol, False), "page", symbol)
        rec["page_url"] = resp.url
        if not resp.ok:
            return self._fail(rec, f"page {resp.url}: {resp.error}")
        try:
            page = parse_company_page(resp.text)
        except Exception as e:  # noqa: BLE001
            return self._fail(rec, f"parse page: {e}")
        meta = page["meta"]
        # stale consolidated data (e.g. COLPAL consolidated ends 2010): fall back to standalone
        stale_before = datetime.now(timezone.utc).year - config.STALE_CONSOLIDATED_YEARS
        if consolidated_page and (meta["last_fy"] is None or meta["last_fy"] < stale_before):
            r2 = self.transport.get(page_url(symbol, False), "page", symbol)
            if r2.ok:
                try:
                    page2 = parse_company_page(r2.text)
                    if (page2["meta"]["last_fy"] or 0) > (meta["last_fy"] or 0):
                        notes_basis = (f"consolidated data ends FY{meta['last_fy']}; "
                                       f"using standalone page (to FY{page2['meta']['last_fy']})")
                        log.info("%s: %s", symbol, notes_basis)
                        resp, page, meta, consolidated_page = r2, page2, page2["meta"], False
                        rec["page_url"] = r2.url
                except Exception:  # noqa: BLE001
                    pass
        rec.update({k: meta[k] for k in ("screener_id", "warehouse_id", "layout", "year_end_month",
                                         "n_annual_years", "first_fy", "last_fy", "latest_basis")})
        rec["company_name"] = uni.get("company_name") or meta["company_name"]
        rec["fin_tag"] = fin_tag(meta["layout"], uni.get("nse_industry"))
        page_fetched, page_src = resp.fetched_at, resp.url
        facts = [dict(f, source_url=page_src, fetched_at=page_fetched) for f in page["facts"]]
        for name, val, unit in page["top_ratios"]:
            facts.append({"statement": "top-ratios", "parent": "", "line_item": name,
                          "period_label": "snapshot", "period_end": page_fetched[:10],
                          "fiscal_year": None, "period_type": "snapshot", "period_months": None,
                          "basis": None, "value": val, "unit": unit, "source": "page",
                          "source_url": page_src, "fetched_at": page_fetched})

        # 2. schedules (same consolidated rule as Screener's own JS)
        cons_flag = consolidated_page and meta["page_consolidated_flag"]
        cid = meta["screener_id"]
        queue = list(page["schedules"])
        done = set()
        while queue:
            parent, section = queue.pop(0)
            if (parent, section) in done:
                continue
            done.add((parent, section))
            r = self.transport.get(schedule_url(cid, parent, section, cons_flag), "schedule", symbol)
            if not r.ok:
                notes.append(f"schedule '{parent}' ({section}): {r.error}")
                continue
            try:
                js = r.json()
            except ValueError:
                notes.append(f"schedule '{parent}': invalid JSON")
                continue
            sf, nested = parse_schedule(js, section, parent, page["period_map"], page["basis_default"])
            facts += [dict(f, source_url=r.url, fetched_at=r.fetched_at) for f in sf]
            for child in nested:
                if child not in config.RESTRICTED_SCHEDULES:
                    queue.append((child, section))

        # 3. store atomically
        rec["status"] = "partial" if notes else "ok"
        rec["error"] = "; ".join(notes) or None
        rec["last_success_at"] = attempt_at
        with self.store.tx():
            self.store.replace_facts(symbol, facts)
            self.store.upsert_company(rec)

        # 4. prices (do not affect fundamentals status)
        if prices:
            self.fetch_prices(symbol, cid)
        log.info("%s: %s, %d facts%s", symbol, rec["status"], len(facts),
                 f" ({rec['error']})" if rec["error"] else "")
        return rec

    def _fail(self, rec, msg):
        rec.update(status="failed", error=msg)
        with self.store.tx():
            self.store.upsert_company(rec)
        log.warning("%s: FAILED %s", rec["symbol"], msg)
        return rec

    # ---------------------------------------------------------- prices
    def fetch_prices(self, symbol: str, company_id: str | None = None) -> int:
        n = 0
        company_id = company_id or (self.store.get_company(symbol) or {}).get("screener_id")
        if company_id:
            r = self.transport.get(chart_url(company_id), "chart", symbol)
            if r.ok:
                try:
                    rows = parse_chart(r.json())
                    with self.store.tx():
                        self.store.replace_prices(symbol, "screener_chart", rows, r.url, r.fetched_at)
                    n += len(rows)
                except ValueError:
                    log.warning("%s: chart JSON invalid", symbol)
        if self.use_yfinance:
            n += self._fetch_yfinance(symbol)
        return n

    def _fetch_yfinance(self, symbol: str) -> int:
        """Optional: daily OHLCV from Yahoo. Any failure is logged and ignored."""
        from .transport import Response
        ticker = f"{symbol}.NS"
        url = f"yfinance://{ticker}?period=10y&interval=1d"
        fetched = now_iso()
        try:
            import yfinance as yf
            df = yf.Ticker(ticker).history(period="10y", interval="1d", auto_adjust=False)
            if df is None or df.empty:
                raise ValueError("empty result")
            rows = []
            for ts, row in df.iterrows():
                d = ts.date().isoformat()
                for col in ("Open", "High", "Low", "Close", "Adj Close", "Volume"):
                    if col in row and row[col] == row[col]:
                        rows.append((d, col, float(row[col])))
            with self.store.tx():
                self.store.replace_prices(symbol, "yfinance", rows, url, fetched)
            self.store.log_request(self.run_id, "live", symbol, "yfinance",
                                   Response(url, url, 200, "", fetched, 1, None))
            return len(rows)
        except Exception as e:  # noqa: BLE001  (blocked, not installed, delisted ...)
            self.store.log_request(self.run_id, "live", symbol, "yfinance",
                                   Response(url, url, 0, "", fetched, 1, f"{type(e).__name__}: {e}"))
            log.info("%s: yfinance skipped (%s)", symbol, e)
            return 0

    # ---------------------------------------------------------- refresh
    def stale_symbols(self, symbols=None, max_age_days: float = config.STALE_AFTER_DAYS):
        symbols = list(symbols or self.universe)
        cutoff = datetime.now(timezone.utc) - timedelta(days=max_age_days)
        stale = []
        for s in symbols:
            c = self.store.get_company(s)
            if not c or not c.get("last_success_at") or c.get("status") != "ok":
                stale.append(s)
            elif datetime.fromisoformat(c["last_success_at"]) < cutoff:
                stale.append(s)
        return stale

    def refresh(self, symbols=None, max_age_days: float = config.STALE_AFTER_DAYS,
                force: bool = False, prices: bool = True) -> dict:
        """Refetch only companies that are missing, failed/partial, or older than max_age_days."""
        todo = list(symbols or self.universe) if force else self.stale_symbols(symbols, max_age_days)
        self.run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-") + uuid.uuid4().hex[:6]
        self.store.start_run(self.run_id, self.transport.mode, now_iso(), len(todo))
        counts = {"ok": 0, "partial": 0, "failed": 0}
        for i, s in enumerate(todo, 1):
            log.info("[%d/%d] %s", i, len(todo), s)
            try:
                rec = self.fetch_company(s, prices=prices)
            except Exception as e:  # noqa: BLE001  never let one company stop the run
                rec = self._fail({"symbol": s, "last_attempt_at": now_iso(), **self.universe.get(s, {})},
                                 f"unexpected: {type(e).__name__}: {e}")
            counts[rec["status"]] += 1
        self.store.finish_run(self.run_id, now_iso(), counts["ok"], counts["partial"], counts["failed"])
        return {"run_id": self.run_id, "fetched": todo, **counts}

    # ---------------------------------------------------------- outputs
    def long(self, symbols=None, annual_only: bool = False):
        """Tidy long DataFrame joined with company tags."""
        import pandas as pd
        q = ("SELECT f.symbol, c.company_name, c.fin_tag, c.nse_industry, f.statement, f.parent, "
             "f.line_item, f.fiscal_year, f.period_label, f.period_end, f.period_type, f.period_months, "
             "f.basis, f.value, f.unit, f.source, f.source_url, f.fetched_at "
             "FROM facts f LEFT JOIN companies c USING(symbol)")
        cond, args = [], []
        if symbols:
            cond.append(f"f.symbol IN ({','.join('?' * len(symbols))})")
            args += list(symbols)
        if annual_only:
            cond.append("f.period_type='annual'")
        if cond:
            q += " WHERE " + " AND ".join(cond)
        return pd.read_sql_query(q + " ORDER BY f.symbol, f.statement, f.parent, f.line_item, f.period_end",
                                 self.store.conn, params=args)

    def prices(self, symbols=None, source="screener_chart", metric="Price"):
        import pandas as pd
        q = "SELECT * FROM prices WHERE source=? AND metric=?"
        args = [source, metric]
        if symbols:
            q += f" AND symbol IN ({','.join('?' * len(symbols))})"
            args += list(symbols)
        return pd.read_sql_query(q + " ORDER BY symbol, date", self.store.conn, params=args)

    def companies(self):
        import pandas as pd
        return pd.read_sql_query("SELECT * FROM companies ORDER BY symbol", self.store.conn)

    def audit(self):
        import pandas as pd
        return pd.read_sql_query("SELECT * FROM audit_log ORDER BY id", self.store.conn)

    def export(self, out_dir: str):
        """Write tidy facts, companies, prices and audit log as CSV (+ parquet if pyarrow present)."""
        import os
        os.makedirs(out_dir, exist_ok=True)
        tables = {"facts_long": self.long(), "companies": self.companies(),
                  "prices": self.prices(metric="Price"), "audit_log": self.audit()}
        written = []
        for name, df in tables.items():
            p = os.path.join(out_dir, f"{name}.csv")
            df.to_csv(p, index=False)
            written.append(p)
            try:
                df.to_parquet(os.path.join(out_dir, f"{name}.parquet"), index=False)
                written.append(os.path.join(out_dir, f"{name}.parquet"))
            except Exception:  # noqa: BLE001  pyarrow optional
                pass
        return written
