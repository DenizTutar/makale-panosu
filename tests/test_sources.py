"""Parsers and fetchers, run on API responses saved from the real services (tests/fixtures)."""
import json
import unittest
import urllib.error
from datetime import date, datetime, timezone
from unittest import mock

from collector import sources
from collector.http import FetchError
from collector.sources import (ArxivApiError, fetch_arxiv, fetch_biorxiv, fetch_huggingface,
                               parse_arxiv_feed, parse_biorxiv_record, parse_hf_day)
from tests.helpers import FakeHttp, fixture, with_total

T0 = datetime(2026, 11, 20, tzinfo=timezone.utc)
T1 = datetime(2026, 11, 21, 23, 59, tzinfo=timezone.utc)


class ArxivParserTest(unittest.TestCase):
    def test_real_page(self):
        total, recs = parse_arxiv_feed(fixture("arxiv_page1.xml"))
        self.assertEqual(total, 49)
        self.assertEqual(len(recs), 3)
        r = recs[0]
        self.assertEqual(r["id"], "arxiv:2611.29097")
        self.assertEqual(r["source"], "arxiv")
        self.assertEqual(r["version"], 1)
        self.assertEqual(r["date"], "2026-11-21")
        self.assertEqual(r["categories"], ["cs.CL", "cs.SE"])
        self.assertEqual(r["primary_category"], "cs.CL")
        self.assertEqual(r["doi"], "10.1145/3820755.3821485")
        self.assertEqual(r["abs_url"], "https://arxiv.org/abs/2611.29097")
        self.assertEqual(r["pdf_url"], "https://arxiv.org/pdf/2611.29097")
        self.assertEqual(r["authors"][:2], ["Rocker D'Antonio", "Harry Xie"])
        self.assertTrue(r["title"].startswith("Operational Runbooks as Living Documents"))
        self.assertNotIn("\n", r["abstract"])

    def test_revision_keeps_first_version_date_and_base_id(self):
        _, recs = parse_arxiv_feed(fixture("arxiv_page1.xml"))
        r = recs[1]
        self.assertEqual(r["id"], "arxiv:2611.29034")  # no "v2" in the id
        self.assertEqual(r["version"], 2)
        self.assertEqual(r["date"], "2026-11-21")      # <published> = first version
        self.assertTrue(r["updated"].startswith("2026-11-24"))

    def test_real_error_response_is_an_error(self):
        # arXiv answers errors with a normal-looking feed holding one "Error" entry.
        with self.assertRaises(ArxivApiError):
            parse_arxiv_feed(fixture("arxiv_error.xml"))

    def test_garbage_is_an_error(self):
        with self.assertRaises(ArxivApiError):
            parse_arxiv_feed(b"<html>Service Unavailable</html>")

    def test_id_list_response(self):
        _, recs = parse_arxiv_feed(fixture("arxiv_idlist.xml"))
        self.assertEqual(sorted(r["id"] for r in recs), ["arxiv:2611.34051", "arxiv:2611.34232"])


class ArxivPagingTest(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(sources, "ARXIV_PAGE", 3)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.p1 = with_total(fixture("arxiv_page1.xml"), 6)
        self.p2 = with_total(fixture("arxiv_page2.xml"), 6)

    def test_follows_every_page(self):
        http = FakeHttp([(lambda u: "start=0" in u, self.p1), (lambda u: "start=3" in u, self.p2)])
        recs = fetch_arxiv(http, ["cs.PL", "cs.SE"], T0, T1)
        self.assertEqual(len(recs), 6)
        self.assertEqual(len({r["id"] for r in recs}), 6)
        self.assertEqual(len(http.urls), 2)
        self.assertIn("submittedDate%3A%5B202611200000+TO+202611212359%5D", http.urls[0])
        self.assertIn("cat%3Acs.PL+OR+cat%3Acs.SE", http.urls[0])

    def test_does_not_stop_silently_when_more_results_exist(self):
        # Page 2 comes back empty although totalResults says 6: retried, then a hard failure.
        empty = with_total(fixture("arxiv_page1.xml").split(b"<entry>")[0] + b"</feed>", 6)
        http = FakeHttp([(lambda u: "start=0" in u, self.p1), (lambda u: "start=3" in u, empty)])
        with self.assertRaises(FetchError):
            fetch_arxiv(http, ["cs.SE"], T0, T1)
        self.assertEqual(sum("start=3" in u for u in http.urls), 3)  # 1 try + 2 retries

    def test_total_dropping_mid_way_is_not_accepted(self):
        # Page 2 says "0 results, 0 entries": must not end paging as if all 6 had arrived.
        empty0 = with_total(fixture("arxiv_page1.xml").split(b"<entry>")[0] + b"</feed>", 0)
        http = FakeHttp([(lambda u: "start=0" in u, self.p1), (lambda u: "start=3" in u, empty0)])
        with self.assertRaises(FetchError):
            fetch_arxiv(http, ["cs.SE"], T0, T1)

    def test_transient_error_entry_is_retried(self):
        http = FakeHttp([(lambda u: "start=0" in u, [fixture("arxiv_error.xml"), self.p1]),
                         (lambda u: "start=3" in u, self.p2)])
        self.assertEqual(len(fetch_arxiv(http, ["cs.SE"], T0, T1)), 6)

    def test_persistent_error_fails(self):
        http = FakeHttp([(lambda u: True, fixture("arxiv_error.xml"))])
        with self.assertRaises(FetchError):
            fetch_arxiv(http, ["cs.SE"], T0, T1)

    def test_http_error_fails_after_retries(self):
        err = urllib.error.HTTPError("u", 503, "busy", {}, None)
        http = FakeHttp([(lambda u: True, err)])
        with self.assertRaises(FetchError):
            fetch_arxiv(http, ["cs.SE"], T0, T1)
        self.assertEqual(len(http.urls), 3)

    def test_too_wide_query_is_refused_not_truncated(self):
        http = FakeHttp([(lambda u: True, with_total(fixture("arxiv_page1.xml"), 40000))])
        with self.assertRaises(FetchError):
            fetch_arxiv(http, ["cs.SE"], T0, T1)


class BiorxivTest(unittest.TestCase):
    def setUp(self):
        self.real = json.loads(fixture("biorxiv_page.json"))

    def test_record_shape(self):
        rec = parse_biorxiv_record(self.real["collection"][0])
        self.assertEqual(rec["id"], "biorxiv:10.64898/2026.09.22.753490")
        self.assertEqual(rec["version"], 2)
        self.assertIsNone(rec["date"])  # a revision does not tell the paper's own date
        self.assertEqual(rec["biorxiv_category"], "bioinformatics")
        self.assertEqual(rec["abs_url"], "https://www.biorxiv.org/content/10.64898/2026.09.22.753490v2")
        self.assertEqual(rec["authors"][0], "Zhang, Z.")
        firsts = [parse_biorxiv_record(r) for r in self.real["collection"] if r["version"] == "1"]
        self.assertTrue(firsts)
        self.assertTrue(all(r["date"] == "2026-11-20" for r in firsts))

    def _page(self, items, total, cursor):
        return json.dumps({"messages": [{"status": "ok", "cursor": cursor, "count": len(items),
                                         "total": str(total)}], "collection": items}).encode()

    def test_follows_cursor(self):
        coll = self.real["collection"]
        http = FakeHttp([(lambda u: u.endswith("/0"), self._page(coll[:20], 30, 0)),
                         (lambda u: u.endswith("/20"), self._page(coll[20:30], 30, 20))])
        recs = fetch_biorxiv(http, date(2026, 11, 20), date(2026, 11, 20))
        self.assertEqual(len(recs), 30)

    def test_category_parameter(self):
        http = FakeHttp([(lambda u: True, fixture("biorxiv_page.json"))])
        fetch_biorxiv(http, date(2026, 11, 20), date(2026, 11, 20), "cell biology")
        self.assertTrue(http.urls[0].endswith("/2026-11-20/2026-11-20/0?category=cell_biology"))

    def test_cut_off_mid_way_fails(self):
        coll = self.real["collection"]
        none = json.dumps({"messages": [{"status": "no posts found"}], "collection": []}).encode()
        http = FakeHttp([(lambda u: u.endswith("/0"), self._page(coll[:20], 30, 0)),
                         (lambda u: u.endswith("/20"), none)])
        with self.assertRaises(FetchError):
            fetch_biorxiv(http, date(2026, 11, 20), date(2026, 11, 20))

    def test_malformed_record_is_a_fetch_error(self):
        broken = self._page([{"doi": None, "version": "1"}], 1, 0)
        http = FakeHttp([(lambda u: True, broken)])
        with self.assertRaises(FetchError):
            fetch_biorxiv(http, date(2026, 11, 20), date(2026, 11, 20))

    def test_empty_interval_is_empty(self):
        none = json.dumps({"messages": [{"status": "no posts found"}], "collection": []}).encode()
        http = FakeHttp([(lambda u: True, none)])
        self.assertEqual(fetch_biorxiv(http, date(2026, 11, 20), date(2026, 11, 20)), [])


class HuggingFaceTest(unittest.TestCase):
    def test_parse_real_day(self):
        items = parse_hf_day(fixture("hf_day.json"))
        self.assertGreater(len(items), 5)
        ids = [i["arxiv_id"] for i in items]
        self.assertIn("2611.34051", ids)
        self.assertTrue(all(isinstance(i["upvotes"], int) for i in items))
        self.assertEqual(items[0]["hf_date"], "2026-11-27")

    def test_only_arxiv_confirmed_papers_are_kept(self):
        day = json.dumps([{"paper": {"id": "2611.34051", "upvotes": 137, "submittedOnDailyAt": "2026-11-27T00:00:00.000Z"}},
                          {"paper": {"id": "2611.34232", "upvotes": 115, "submittedOnDailyAt": "2026-11-27T00:00:00.000Z"}},
                          {"paper": {"id": "2699.99999", "upvotes": 9, "submittedOnDailyAt": "2026-11-27T00:00:00.000Z"}},
                          {"paper": {"id": "not an id", "upvotes": 3}}]).encode()
        http = FakeHttp([(lambda u: "daily_papers" in u, day),
                         (lambda u: "id_list" in u, fixture("arxiv_idlist.xml"))])
        recs = fetch_huggingface(http, date(2026, 11, 27), date(2026, 11, 27))
        self.assertEqual({r["id"]: r["hf_upvotes"] for r in recs},
                         {"arxiv:2611.34051": 137, "arxiv:2611.34232": 115})
        idlist_url = [u for u in http.urls if "id_list" in u][0]
        self.assertIn("2699.99999", idlist_url)
        self.assertNotIn("not", idlist_url)  # malformed ids never reach arXiv

    def test_pages_through_a_full_day(self):
        full = json.dumps([{"paper": {"id": f"2611.{i:05d}", "upvotes": 1}} for i in range(100)]).encode()
        rest = json.dumps([]).encode()
        http = FakeHttp([(lambda u: "p=0" in u, full), (lambda u: "p=1" in u, rest),
                         (lambda u: "id_list" in u, fixture("arxiv_idlist.xml"))])
        fetch_huggingface(http, date(2026, 11, 27), date(2026, 11, 27))
        self.assertTrue(any("p=1" in u for u in http.urls))


if __name__ == "__main__":
    unittest.main()
