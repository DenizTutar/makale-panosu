import os
import re

from collector.http import Http

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")


def fixture(name: str) -> bytes:
    with open(os.path.join(FIXTURES, name), "rb") as f:
        return f.read()


def with_total(feed: bytes, total: int) -> bytes:
    """Same real arXiv feed, different totalResults (to build multi-page scenarios)."""
    return re.sub(rb"(<opensearch:totalResults[^>]*>)\d+", rb"\g<1>" + str(total).encode(), feed)


class FakeHttp(Http):
    """Http with the network replaced by a list of (predicate, body-or-exception) rules.
    A rule given as a list is consumed one item per matching request."""

    def __init__(self, rules):
        super().__init__(retries=2, backoff=(0,), sleep=lambda s: None, clock=lambda: 0.0)
        self.rules = rules
        self.urls = []

    def _fetch_once(self, url):
        self.urls.append(url)
        for pred, resp in self.rules:
            if pred(url):
                if isinstance(resp, list):
                    resp = resp.pop(0) if len(resp) > 1 else resp[0]
                if isinstance(resp, Exception):
                    raise resp
                return resp
        raise AssertionError(f"unexpected url {url}")
