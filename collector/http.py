"""HTTP access with per-host spacing and retries.

Every request goes through one client, one at a time, so the spacing rules of each API hold
for the whole run (arXiv: at most one request every three seconds, one connection at a time).
"""
from __future__ import annotations

import http.client
import time
import urllib.error
import urllib.request
from urllib.parse import urlparse

USER_AGENT = "makale-panosu/1.0 (daily metadata harvest)"

# Seconds between two requests to the same host. Unknown hosts get DEFAULT_INTERVAL.
HOST_INTERVAL = {
    "export.arxiv.org": 3.1,
    "api.biorxiv.org": 1.0,
    "huggingface.co": 0.5,
}
DEFAULT_INTERVAL = 3.0
RETRY_STATUS = {429, 500, 502, 503, 504}


class FetchError(Exception):
    """A request failed for good (after retries). The source counts as failed."""


class Retryable(Exception):
    """Raised by a response validator: the body looks broken, ask again."""


class Http:
    def __init__(self, retries: int = 3, backoff: tuple[float, ...] = (5, 15, 45),
                 timeout: float = 60, sleep=time.sleep, clock=time.monotonic):
        self.retries = retries
        self.backoff = backoff
        self.timeout = timeout
        self._sleep = sleep
        self._clock = clock
        self._last: dict[str, float] = {}
        self.requests = 0

    def _wait(self, host: str) -> None:
        gap = HOST_INTERVAL.get(host, DEFAULT_INTERVAL)
        last = self._last.get(host)
        if last is not None:
            remaining = gap - (self._clock() - last)
            if remaining > 0:
                self._sleep(remaining)
        self._last[host] = self._clock()

    def _fetch_once(self, url: str) -> bytes:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            return resp.read()

    def get(self, url: str, validate=None) -> bytes:
        """GET url. `validate(body)` may raise Retryable to ask again or FetchError to stop."""
        host = urlparse(url).netloc
        last_error = "unknown error"
        for attempt in range(self.retries + 1):
            if attempt:
                self._sleep(self.backoff[min(attempt - 1, len(self.backoff) - 1)])
            self._wait(host)
            self.requests += 1
            try:
                body = self._fetch_once(url)
                if validate is not None:
                    validate(body)
                return body
            except urllib.error.HTTPError as e:
                last_error = f"HTTP {e.code}"
                if e.code not in RETRY_STATUS:
                    break
            except Retryable as e:
                last_error = str(e)
            except (urllib.error.URLError, http.client.HTTPException, TimeoutError, ConnectionError, OSError) as e:
                last_error = f"network error: {e}"
        short = url if len(url) <= 140 else url[:140] + "…"
        raise FetchError(f"{short} -> {last_error} ({attempt + 1} deneme)")
