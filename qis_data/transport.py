"""HTTP layer: a live transport (requests) and a replay transport (captured file).

Both return the same Response object, so the pipeline cannot tell them apart.
Every attempt is reported to an optional `on_request` callback, which the
pipeline uses to write the audit log.
"""
from __future__ import annotations

import json
import random
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit, urlunsplit

from . import config


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def canonical_url(url: str) -> str:
    """Normalise a URL so the same request always has the same key.

    Path segments are re-quoted (M&M -> M%26M); query params are sorted and
    blank values kept (Screener's `consolidated=` flag is presence-based).
    """
    if url.startswith("/"):
        url = config.BASE_URL + url
    s = urlsplit(url)
    path = quote(unquote(s.path), safe="/")
    query = urlencode(sorted(parse_qsl(s.query, keep_blank_values=True)))
    host = s.netloc.lower()
    if host == "screener.in" or host.endswith(".screener.in"):
        host = "www.screener.in"
    return urlunsplit(("https", host, path, query, ""))


@dataclass
class Response:
    url: str            # canonical URL that was requested
    final_url: str      # after redirects
    status: int         # HTTP status; 0 = network error / not captured
    text: str
    fetched_at: str     # ISO-8601 UTC
    attempts: int = 1
    error: str | None = None
    elapsed_ms: int = 0

    @property
    def ok(self) -> bool:
        return self.status == 200

    def json(self):
        return json.loads(self.text)


class RateLimiter:
    def __init__(self, min_interval: float):
        self.min_interval = min_interval
        self._last = 0.0

    def wait(self):
        gap = time.monotonic() - self._last
        if gap < self.min_interval:
            time.sleep(self.min_interval - gap)
        self._last = time.monotonic()


class LiveTransport:
    """requests-based fetcher: browser-like headers, 1 req/s, retries with backoff."""

    mode = "live"

    def __init__(self, min_interval=config.MIN_INTERVAL_SEC, max_retries=config.MAX_RETRIES,
                 timeout=config.TIMEOUT_SEC, on_request=None, session=None):
        import requests  # local import keeps replay mode dependency-free

        self._requests = requests
        self.session = session or requests.Session()
        self.session.headers.update(config.DEFAULT_HEADERS)
        self.limiter = RateLimiter(min_interval)
        self.max_retries = max_retries
        self.timeout = timeout
        self.on_request = on_request

    def get(self, url: str, kind: str = "", symbol: str = "") -> Response:
        url = canonical_url(url)
        attempt = 0
        while True:
            attempt += 1
            self.limiter.wait()
            t0 = time.monotonic()
            fetched_at = now_iso()
            try:
                r = self.session.get(url, timeout=self.timeout)
                resp = Response(url, r.url, r.status_code, r.text, fetched_at, attempt,
                                None if r.ok else f"HTTP {r.status_code}",
                                int((time.monotonic() - t0) * 1000))
                retry_after = r.headers.get("Retry-After")
            except self._requests.RequestException as e:  # network error, timeout
                resp = Response(url, url, 0, "", fetched_at, attempt, f"{type(e).__name__}: {e}",
                                int((time.monotonic() - t0) * 1000))
                retry_after = None
            if self.on_request:
                self.on_request(resp, kind, symbol)
            retryable = resp.status == 0 or resp.status in config.RETRY_STATUSES
            if not retryable or attempt > self.max_retries:
                return resp
            delay = config.BACKOFF_BASE_SEC * 2 ** (attempt - 1) + random.uniform(0, 0.5)
            if retry_after and retry_after.isdigit():
                delay = max(delay, float(retry_after))
            time.sleep(delay)


class ReplayTransport:
    """Serves responses from a capture file instead of the network.

    The capture is a JSON file {"captured_at", "responses": [{url, status, body,
    fetched_at, ...}]} produced by tools/capture_screener.js in a browser. Any
    URL the pipeline asks for that is not in the capture returns status 0 with
    error "not captured", so mismatches show up as failures rather than passing
    silently.
    """

    mode = "replay"

    def __init__(self, capture_path: str, on_request=None):
        with open(capture_path, encoding="utf-8") as f:
            cap = json.load(f)
        self.captured_at = cap.get("captured_at")
        self.store = {}
        for r in cap["responses"]:
            self.store[canonical_url(r["url"])] = r
        self.on_request = on_request

    def get(self, url: str, kind: str = "", symbol: str = "") -> Response:
        url = canonical_url(url)
        r = self.store.get(url)
        if r is None:
            resp = Response(url, url, 0, "", now_iso(), 1, "not captured")
        else:
            st = int(r.get("status", 0))
            resp = Response(url, r.get("final_url") or url, st, r.get("body") or "",
                            r.get("fetched_at") or self.captured_at, 1,
                            None if st == 200 else f"HTTP {st}")
        if self.on_request:
            self.on_request(resp, kind, symbol)
        return resp
