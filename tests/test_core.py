"""Merging, de-duplication, keyword filtering, failure handling, determinism."""
import copy
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

from collector import core
from collector.http import FetchError
from collector.sources import parse_arxiv_feed
from tests.helpers import fixture

NOW = datetime(2026, 11, 29, 6, 0, tzinfo=timezone.utc)


def cfg(fields, **kw):
    raw = {"history_days": 30, "lookback_days": 10, "stale_after_hours": 26, "fields": fields}
    raw.update(kw)
    return core.validate_config(raw)


def arxiv_rec(id_, cats, title="A study", abstract="Text.", date="2026-11-25", version=1, **extra):
    r = {"id": f"arxiv:{id_}", "source": "arxiv", "title": title, "abstract": abstract, "authors": ["A. B."],
         "date": date, "version": version, "categories": cats, "primary_category": cats[0],
         "abs_url": f"https://arxiv.org/abs/{id_}", "pdf_url": f"https://arxiv.org/pdf/{id_}"}
    r.update(extra)
    return r


class FakeFetch:
    """Stands in for the network: (field name, source) -> records or an exception."""

    def __init__(self, table):
        self.table = table
        self.calls = []

    def __call__(self, http, field, source, start, end):
        self.calls.append((field["name"], source, start, end))
        resp = self.table.get((field["name"], source), [])
        if isinstance(resp, Exception):
            raise resp
        return copy.deepcopy(resp)


def go(config, data, table, now=NOW):
    fetch = FakeFetch(table)
    new, ok = core.run(config, data, http=None, now=now, fetch=fetch, log=lambda *_: None)
    return new, ok, fetch


class DedupTest(unittest.TestCase):
    def test_new_version_is_not_a_new_paper(self):
        c = cfg([{"name": "SE", "arxiv": {"categories": ["cs.SE"]}}])
        v1 = arxiv_rec("2611.00001", ["cs.SE"], title="Old title")
        data, _, _ = go(c, core.empty_data(), {("SE", "arxiv"): [v1]})
        later = NOW + timedelta(days=1)
        v2 = arxiv_rec("2611.00001", ["cs.SE"], title="New title", version=2)
        data2, _, _ = go(c, data, {("SE", "arxiv"): [v2, v1]}, now=later)
        self.assertEqual(len(data2["papers"]), 1)
        p = data2["papers"][0]
        self.assertEqual((p["title"], p["version"]), ("New title", 2))
        self.assertEqual(p["added_at"], core.iso(NOW))  # still "added" at its first appearance

    def test_running_twice_the_same_day_adds_nothing(self):
        c = cfg([{"name": "SE", "arxiv": {"categories": ["cs.SE", "cs.PL"]}}])
        _, recs = parse_arxiv_feed(fixture("arxiv_page1.xml"))
        _, recs2 = parse_arxiv_feed(fixture("arxiv_page2.xml"))
        table = {("SE", "arxiv"): recs + recs2}
        d1, _, _ = go(c, core.empty_data(), table)
        d2, _, _ = go(c, d1, table, now=NOW + timedelta(hours=3))
        self.assertEqual(len(d1["papers"]), 6)
        self.assertEqual([p["id"] for p in d1["papers"]], [p["id"] for p in d2["papers"]])
        self.assertEqual(len({p["id"] for p in d2["papers"]}), len(d2["papers"]))

    def test_paper_in_two_fields_appears_once_with_both_tags(self):
        c = cfg([{"name": "SE", "arxiv": {"categories": ["cs.SE"]}},
                 {"name": "NLP", "arxiv": {"categories": ["cs.CL"]}}])
        r = arxiv_rec("2611.00002", ["cs.CL", "cs.SE"])
        d, _, _ = go(c, core.empty_data(), {("SE", "arxiv"): [r], ("NLP", "arxiv"): [r]})
        self.assertEqual(len(d["papers"]), 1)
        self.assertEqual(d["papers"][0]["fields"], ["SE", "NLP"])

    def test_popular_paper_keeps_upvotes_when_seen_again_via_arxiv(self):
        c = cfg([{"name": "AI", "huggingface": {}}, {"name": "ML", "arxiv": {"categories": ["cs.LG"]}}])
        hf = arxiv_rec("2611.00003", ["cs.LG"], hf_upvotes=50, hf_date="2026-11-26")
        plain = arxiv_rec("2611.00003", ["cs.LG"])
        d, _, _ = go(c, core.empty_data(), {("AI", "huggingface"): [hf], ("ML", "arxiv"): [plain]})
        self.assertEqual(d["papers"][0]["hf_upvotes"], 50)
        self.assertEqual(d["papers"][0]["fields"], ["AI", "ML"])


class UpvoteThresholdTest(unittest.TestCase):
    def test_paper_joins_once_it_crosses_the_threshold(self):
        c = cfg([{"name": "AI", "huggingface": {"min_upvotes": 10}}])
        low = arxiv_rec("2611.20001", ["cs.LG"], hf_upvotes=4, hf_date="2026-11-28")
        d, ok, _ = go(c, core.empty_data(), {("AI", "huggingface"): [low]})
        self.assertTrue(ok)
        self.assertEqual(d["papers"], [])
        later = NOW + timedelta(days=1)
        high = dict(low, hf_upvotes=15)
        d2, _, _ = go(c, d, {("AI", "huggingface"): [high]}, now=later)
        self.assertEqual([(p["id"], p["hf_upvotes"]) for p in d2["papers"]], [("arxiv:2611.20001", 15)])

    def test_threshold_change_refetches_and_retags(self):
        no_min = cfg([{"name": "AI", "huggingface": {}}])
        with_min = cfg([{"name": "AI", "huggingface": {"min_upvotes": 10}}])
        self.assertNotEqual(core.unit_key(no_min["fields"][0], "huggingface"),
                            core.unit_key(with_min["fields"][0], "huggingface"))
        recs = [arxiv_rec("2611.2", ["cs.LG"], hf_upvotes=3), arxiv_rec("2611.3", ["cs.LG"], hf_upvotes=30)]
        d, _, _ = go(no_min, core.empty_data(), {("AI", "huggingface"): recs})
        self.assertEqual(len(d["papers"]), 2)
        d2, _, _ = go(with_min, d, {("AI", "huggingface"): recs}, now=NOW + timedelta(days=1))
        self.assertEqual([p["id"] for p in d2["papers"]], ["arxiv:2611.3"])

    def test_bad_threshold(self):
        for bad in (-1, "10", 1.5, True):
            with self.assertRaises(core.ConfigError):
                cfg([{"name": "AI", "huggingface": {"min_upvotes": bad}}])
        with self.assertRaises(core.ConfigError):
            cfg([{"name": "X", "arxiv": {"categories": ["cs.SE"], "min_upvotes": 5}}])

    def test_existing_unit_keys_do_not_change(self):
        # Adding the option must not force a refetch for fields that do not use it.
        f = cfg([{"name": "SE", "arxiv": {"categories": ["cs.SE"]}}])["fields"][0]
        self.assertEqual(core.unit_key(f, "arxiv"), "arxiv:" + __import__("hashlib").sha1(
            json.dumps({"s": "arxiv", "c": ["cs.SE"], "i": [], "e": []}, sort_keys=True).encode()).hexdigest()[:12])


class KeywordTest(unittest.TestCase):
    def test_include(self):
        p = {"title": "Transformers for proofs", "abstract": "We study..."}
        self.assertTrue(core.keywords_match(p, ["transformer"], []))
        self.assertTrue(core.keywords_match(p, ["TRANSFORMERS"], []))
        self.assertFalse(core.keywords_match(p, ["former"], []))  # must start at a word boundary
        self.assertTrue(core.keywords_match(p, [], []))

    def test_phrase_spans_line_breaks_and_abstract(self):
        p = {"title": "X", "abstract": "a deep   learning approach"}
        self.assertTrue(core.keywords_match(p, ["deep learning"], []))
        self.assertFalse(core.keywords_match(p, ["deep reinforcement"], []))

    def test_exclude_wins(self):
        p = {"title": "Deep learning survey", "abstract": ""}
        self.assertFalse(core.keywords_match(p, ["deep learning"], ["survey"]))

    def test_filter_applied_in_run(self):
        c = cfg([{"name": "Math", "arxiv": {"categories": ["math.OC"]},
                  "include": ["neural network"], "exclude": ["quantum"]}])
        recs = [arxiv_rec("2611.10001", ["math.OC"], title="Neural network training as control"),
                arxiv_rec("2611.10002", ["math.OC"], title="Convex duality"),
                arxiv_rec("2611.10003", ["math.OC"], abstract="A quantum neural network.")]
        d, _, _ = go(c, core.empty_data(), {("Math", "arxiv"): recs})
        self.assertEqual([p["id"] for p in d["papers"]], ["arxiv:2611.10001"])


class FailureTest(unittest.TestCase):
    def setUp(self):
        self.c = cfg([{"name": "SE", "arxiv": {"categories": ["cs.SE"]}},
                      {"name": "Bio", "biorxiv": {}}])
        bio = {"id": "biorxiv:10.1/x", "source": "biorxiv", "title": "Cells", "abstract": "", "authors": [],
               "date": "2026-11-25", "version": 1, "biorxiv_category": "cell biology",
               "abs_url": "u", "pdf_url": "u"}
        self.first, ok, _ = go(self.c, core.empty_data(),
                               {("SE", "arxiv"): [arxiv_rec("2611.00001", ["cs.SE"])], ("Bio", "biorxiv"): [bio]})
        self.assertTrue(ok)

    def test_broken_source_keeps_its_papers_and_reports_failure(self):
        later = NOW + timedelta(days=1)
        d, ok, _ = go(self.c, self.first, {("SE", "arxiv"): FetchError("HTTP 503"),
                                           ("Bio", "biorxiv"): []}, now=later)
        self.assertFalse(ok)
        self.assertEqual(sorted(p["id"] for p in d["papers"]), ["arxiv:2611.00001", "biorxiv:10.1/x"])
        self.assertFalse(d["sources"]["arxiv"]["ok"])
        self.assertEqual(d["sources"]["arxiv"]["last_success"], core.iso(NOW))  # not moved forward
        self.assertIn("HTTP 503", d["sources"]["arxiv"]["errors"][0])

    def test_empty_answer_counts_as_failure(self):
        later = NOW + timedelta(days=1)
        d, ok, _ = go(self.c, self.first, {("SE", "arxiv"): [arxiv_rec("2611.00009", ["cs.SE"])],
                                           ("Bio", "biorxiv"): []}, now=later)
        self.assertFalse(ok)
        self.assertFalse(d["sources"]["biorxiv"]["ok"])
        self.assertTrue(d["sources"]["arxiv"]["ok"])
        self.assertIn("biorxiv:10.1/x", [p["id"] for p in d["papers"]])
        self.assertIn("arxiv:2611.00009", [p["id"] for p in d["papers"]])

    def test_unexpected_crash_fails_only_that_unit(self):
        later = NOW + timedelta(days=1)
        d, ok, _ = go(self.c, self.first, {("SE", "arxiv"): KeyError("doi"),
                                           ("Bio", "biorxiv"): [dict(self.first["papers"][0])]}, now=later)
        self.assertFalse(ok)
        self.assertIn("KeyError", d["sources"]["arxiv"]["errors"][0])
        self.assertTrue(d["sources"]["biorxiv"]["ok"])
        self.assertEqual(len(d["papers"]), 2)

    def test_backfilled_old_papers_are_not_marked_new(self):
        c2 = cfg(self.c_raw_fields() + [{"name": "PL", "arxiv": {"categories": ["cs.PL"]}}])
        later = NOW + timedelta(days=1)
        old = arxiv_rec("2611.50001", ["cs.PL"], date="2026-11-05")
        recent = arxiv_rec("2611.50002", ["cs.PL"], date="2026-11-29")
        d, _, _ = go(c2, self.first, {("PL", "arxiv"): [old, recent],
                                      ("SE", "arxiv"): [arxiv_rec("2611.00001", ["cs.SE"])],
                                      ("Bio", "biorxiv"): [dict(self.first["papers"][0])]}, now=later)
        by = {p["id"]: p for p in d["papers"]}
        self.assertEqual(by["arxiv:2611.50001"]["added_at"], "2026-11-05T00:00:00Z")
        self.assertEqual(by["arxiv:2611.50002"]["added_at"], core.iso(later))

    def c_raw_fields(self):
        return [{"name": "SE", "arxiv": {"categories": ["cs.SE"]}}, {"name": "Bio", "biorxiv": {}}]

    def test_gap_is_closed_from_last_success(self):
        # Two missed days: the next window starts lookback_days before the last success, not "24h ago".
        later = NOW + timedelta(days=3)
        _, _, fetch = go(self.c, self.first, {}, now=later)
        starts = {(f, s): st for f, s, st, _ in fetch.calls}
        self.assertEqual(starts[("SE", "arxiv")], NOW - timedelta(days=10))

    def test_first_run_and_changed_field_fetch_full_history(self):
        self.assertTrue(all(st == NOW - timedelta(days=30) for _, _, st, _ in go(self.c, core.empty_data(), {})[2].calls))
        changed = cfg([{"name": "SE", "arxiv": {"categories": ["cs.SE", "cs.PL"]}}, {"name": "Bio", "biorxiv": {}}])
        later = NOW + timedelta(days=1)
        _, _, fetch = go(changed, self.first, {}, now=later)
        starts = {(f, s): st for f, s, st, _ in fetch.calls}
        self.assertEqual(starts[("SE", "arxiv")], later - timedelta(days=30))
        self.assertEqual(starts[("Bio", "biorxiv")], NOW - timedelta(days=10))


class RetentionAndConfigTest(unittest.TestCase):
    def test_old_papers_fall_off_and_removed_fields_disappear(self):
        c = cfg([{"name": "SE", "arxiv": {"categories": ["cs.SE"]}},
                 {"name": "PL", "arxiv": {"categories": ["cs.PL"]}}])
        d, _, _ = go(c, core.empty_data(), {("SE", "arxiv"): [arxiv_rec("2611.1", ["cs.SE"], date="2026-11-01"),
                                                              arxiv_rec("2611.2", ["cs.SE"])],
                                            ("PL", "arxiv"): [arxiv_rec("2611.3", ["cs.PL"])]})
        self.assertEqual(len(d["papers"]), 3)
        only_se = cfg([{"name": "SE", "arxiv": {"categories": ["cs.SE"]}}])
        d2, _, _ = go(only_se, d, {("SE", "arxiv"): [arxiv_rec("2611.2", ["cs.SE"])]}, now=NOW + timedelta(days=5))
        self.assertEqual([p["id"] for p in d2["papers"]], ["arxiv:2611.2"])

    def test_revision_of_unknown_paper_is_ignored(self):
        c = cfg([{"name": "Bio", "biorxiv": {}}])
        rev = {"id": "biorxiv:10.1/old", "source": "biorxiv", "title": "Old", "abstract": "", "authors": [],
               "date": None, "version": 3, "biorxiv_category": "genomics", "abs_url": "u", "pdf_url": "u"}
        d, ok, _ = go(c, core.empty_data(), {("Bio", "biorxiv"): [rev]})
        self.assertTrue(ok)
        self.assertEqual(d["papers"], [])

    def test_bad_configs(self):
        for bad in ([], [{"name": "X"}], [{"name": "X", "arxiv": {"categories": ["cs.*"]}}],
                    [{"name": "X", "arxiv": {}}], [{"name": "X", "arxiv": {"categories": ["cs.SE"]}, "typo": 1}],
                    [{"name": "X", "huggingface": {}}, {"name": "X", "huggingface": {}}]):
            with self.assertRaises(core.ConfigError, msg=bad):
                cfg(bad)
        with self.assertRaises(core.ConfigError):
            cfg([{"name": "X", "huggingface": {}}], history_days=0)

    def test_real_config_file_is_valid(self):
        here = os.path.dirname(os.path.dirname(__file__))
        c = core.load_config(os.path.join(here, "config.yaml"))
        self.assertGreaterEqual(len(c["fields"]), 1)


class DeterminismAndIOTest(unittest.TestCase):
    def test_same_input_same_output(self):
        c = cfg([{"name": "SE", "arxiv": {"categories": ["cs.SE", "cs.PL"]}}])
        _, recs = parse_arxiv_feed(fixture("arxiv_page1.xml"))
        a, _, _ = go(c, core.empty_data(), {("SE", "arxiv"): recs})
        b, _, _ = go(c, core.empty_data(), {("SE", "arxiv"): list(reversed(recs))})
        self.assertEqual(json.dumps(a, sort_keys=True), json.dumps(b, sort_keys=True))

    def test_write_and_read_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "data", "papers.json")
            data = {"papers": [{"id": "x", "title": "Ölçüm"}], "units": {}, "sources": {}}
            core.write_data(path, data)
            self.assertEqual(core.load_data(path)["papers"][0]["title"], "Ölçüm")
            self.assertEqual(os.listdir(os.path.dirname(path)), ["papers.json"])  # no temp file left

    def test_corrupt_data_file_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "papers.json")
            with open(path, "w") as f:
                f.write("{half")
            with self.assertRaises(ValueError):
                core.load_data(path)


if __name__ == "__main__":
    unittest.main()
