"""Offline tests of the live HTTP layer and refresh logic (no network needed).

  python tools/test_transport.py
"""
import os
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import requests  # noqa: E402

from qis_data import config  # noqa: E402
from qis_data.pipeline import DataLayer  # noqa: E402
from qis_data.transport import LiveTransport  # noqa: E402


class FakeResp:
    def __init__(self, status, text="", headers=None, url=""):
        self.status_code, self.text, self.headers, self.url = status, text, headers or {}, url

    @property
    def ok(self):
        return self.status_code < 400


class FakeSession:
    """Returns scripted responses; records call times."""

    def __init__(self, script):
        self.script, self.calls, self.headers = list(script), [], {}

    def get(self, url, timeout=None):
        self.calls.append((time.monotonic(), url))
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return FakeResp(*item, url=url)


def run():
    config.BACKOFF_BASE_SEC = 0.05  # keep the test fast
    log = []
    cb = lambda r, k, s: log.append((r.status, r.attempts, r.error))  # noqa: E731

    # 1. 429 then 503 then 200 -> retried, succeeds on 3rd attempt, every attempt logged
    s = FakeSession([(429, "", {"Retry-After": "0"}), (503,), (200, "ok")])
    t = LiveTransport(min_interval=0.2, on_request=cb, session=s)
    r = t.get("https://www.screener.in/company/TCS/consolidated/")
    assert r.ok and r.attempts == 3, r
    assert [x[0] for x in log] == [429, 503, 200], log
    # 2. rate limit: consecutive calls >= min_interval apart
    gaps = [b[0] - a[0] for a, b in zip(s.calls, s.calls[1:])]
    assert all(g >= 0.19 for g in gaps), gaps
    # 3. 403 / 404 not retried
    for st in (403, 404):
        s = FakeSession([(st,)])
        r = LiveTransport(min_interval=0, session=s).get("https://www.screener.in/x/")
        assert r.status == st and r.attempts == 1 and len(s.calls) == 1
    # 4. network error retried up to MAX_RETRIES, then returned as status 0 (no exception)
    s = FakeSession([requests.ConnectionError("boom")] * (config.MAX_RETRIES + 1))
    r = LiveTransport(min_interval=0, session=s).get("https://www.screener.in/x/")
    assert r.status == 0 and r.attempts == config.MAX_RETRIES + 1 and "ConnectionError" in r.error
    # 5. headers: browser-like User-Agent set on the session
    s = FakeSession([])
    LiveTransport(min_interval=0, session=s)
    assert s.headers["User-Agent"].startswith("Mozilla/5.0")
    print("transport: retries, backoff, rate limit, no-retry on 403/404, UA  OK")

    # 6. refresh(): only stale / failed / partial / missing companies are refetched
    here = os.path.dirname(__file__)
    cap = os.path.join(here, "..", "fixtures", "screener_capture_2026-11-22.json")
    uni = os.path.join(here, "..", "data", "ind_nifty200list.csv")
    with tempfile.TemporaryDirectory() as d:
        dl = DataLayer(os.path.join(d, "t.db"), uni, replay=cap)
        res = dl.refresh(["TCS", "HDFCBANK", "ABB"])
        assert sorted(res["fetched"]) == ["ABB", "HDFCBANK", "TCS"]
        assert dl.refresh(["TCS", "HDFCBANK", "ABB"])["fetched"] == []          # all fresh
        old = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
        dl.store.conn.execute("UPDATE companies SET last_success_at=? WHERE symbol='TCS'", (old,))
        dl.store.conn.execute("UPDATE companies SET status='partial' WHERE symbol='ABB'")
        dl.store.conn.commit()
        assert sorted(dl.stale_symbols(["TCS", "HDFCBANK", "ABB"])) == ["ABB", "TCS"]
        assert dl.stale_symbols(["TCS"], max_age_days=60) == []                  # within window
        res = dl.refresh(["TCS", "HDFCBANK", "ABB"])
        assert sorted(res["fetched"]) == ["ABB", "TCS"]
        # offline: works with no transport calls once cached
        n = len(dl.long(["TCS"]))
        assert n > 1000
        # a symbol that is not in the capture fails cleanly, no exception
        res = dl.refresh(["INFY"])
        assert res["failed"] == 1
        c = dl.store.get_company("INFY")
        assert c["status"] == "failed" and "not captured" in c["error"]
        aud = dl.audit()
        assert aud.url.notna().all() and aud.fetched_at.notna().all()
    print("refresh: staleness, failed/partial retry, offline reads, clean failure  OK")


if __name__ == "__main__":
    run()
