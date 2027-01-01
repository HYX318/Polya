"""Synthetic lookup histories. No network, model, or research workspace required."""

import json
import unittest
from copy import deepcopy

from polya.core.errors import Problem
from polya.core.storage import digest
from polya.research import background, lookup


class ReferenceBackground(unittest.TestCase):
    def setUp(self):
        self.files = {}
        self.reads = []
        self.state = dict(brief={}, sources={}, inquiries=[])

    def read_artifact(self, name, checksum):
        self.reads.append(name)
        self.assertEqual(digest(self.files[name]), checksum)
        return self.files[name]

    def document(self, key, pages, **fields):
        raw = json.dumps(pages).encode()
        self.files[key] = raw
        doc = dict(id=key, access="full_text", allow_api=True, pages=key, files={key: digest(raw)})
        doc.update(fields)
        self.state["sources"][key] = doc

    def request(self, key, regions, **options):
        pages = json.loads(self.files[key])
        windows = {
            page: dict(start=start, end=end, digest=digest(pages[page][start:end]))
            for page, (start, end) in regions.items()
        }
        record = dict(
            source=key,
            purpose="reference",
            intent="context",
            status="found",
            windows=windows,
            reason="private reason",
            review="private verdict",
        )
        record.update(options)
        self.state["inquiries"].append(record)
        return record

    def test_definition_across_two_pages_survives_reverse_lookup_and_restart(self):
        pages = {"pdf:2": "earlier mention" * 180, "pdf:3": "a" * 2527 + "(1.3)  (1.4)", "pdf:4": "(1.5)" + "b" * 3180}
        self.document("Paper", pages)
        self.request("Paper", {"pdf:2": (0, 1600), "pdf:3": (0, 1600)})
        self.request("Paper", {"pdf:4": (0, 3185)})
        self.request("Paper", {"pdf:3": (0, 2539)})
        before = deepcopy(self.state)
        restored = json.loads(json.dumps(self.state, sort_keys=True))
        result = background.collect(self, restored)
        self.assertEqual(self.reads, ["Paper"])
        self.assertEqual(result, [dict(source="Paper", pages={k: pages[k] for k in ("pdf:3", "pdf:4")})])
        self.assertEqual(list(result[0]["pages"]), ["pdf:3", "pdf:4"])
        self.assertEqual(restored, before)

    def test_adjacent_pages_outrank_an_unrelated_intervening_request(self):
        size = lookup.MAX_CHARS
        self.document("P", {"pdf:9": "A" * size, "pdf:10": "B" * size})
        self.document("Q", {"pdf:1": "unrelated"})
        self.request("P", {"pdf:10": (0, size)})
        self.request("Q", {"pdf:1": (0, 9)})
        self.request("P", {"pdf:9": (0, size)})
        # The actual JSON transport sorts keys inside each object.
        result = json.loads(json.dumps(background.collect(self, self.state), sort_keys=True))
        self.assertEqual([k for b in result for k in b["pages"]], ["pdf:9", "pdf:10"])
        self.assertEqual(sum(len(s) for b in result for s in b["pages"].values()), 2 * size)
        self.assertEqual(self.reads, ["P"])

    def test_overlapping_windows_are_merged_but_hidden_gaps_stay_hidden(self):
        self.document("A", {"text:1": "αβγδεPRIVATEζ"})
        first = self.request("A", {"text:1": (0, 3)})
        self.request("A", {"text:1": (2, 5)})
        self.assertEqual(background.collect(self, self.state), [dict(source="A", pages={"text:1": "αβγδε"})])
        last = self.request("A", {"text:1": (12, 13)})
        chosen = dict(self.state, inquiries=[first, last])
        self.assertEqual(
            background.collect(self, chosen),
            [dict(source="A", pages={"text:1": "αβγ"}), dict(source="A", pages={"text:1": "ζ"})],
        )

    def test_adjacent_page_numbers_do_not_imply_contiguous_text(self):
        self.document("A", {"pdf:3": "BEGIN_NOT_AT_END", "pdf:4": "LIMITATION_END"})
        for end, start in [(5, 0), (16, 11), (5, 11)]:
            self.state["inquiries"] = []
            self.request("A", {"pdf:3": (0, end)})
            self.request("A", {"pdf:4": (start, 14)})
            blocks = background.collect(self, self.state)
            self.assertEqual([list(block["pages"]) for block in blocks], [["pdf:3"], ["pdf:4"]])

    def test_duplicate_window_does_not_displace_another_source_with_identical_page_number(self):
        self.document("A", {"pdf:7": "unrelatedFirst"})
        self.document("B", {"pdf:7": "Second"})
        self.request("A", {"pdf:7": (9, 14)})
        self.request("B", {"pdf:7": (2, 5)})
        self.request("B", {"pdf:7": (0, 6)})
        self.assertEqual(
            background.collect(self, self.state),
            [dict(source="B", pages={"pdf:7": "Second"}), dict(source="A", pages={"pdf:7": "First"})],
        )

    def test_only_confirmed_reference_context_windows_are_read(self):
        self.document("A", {"text:1": "PRIVATE"})
        for options in (
            dict(intent="citation"),
            dict(purpose="model"),
            dict(status="missing"),
            dict(status="pending"),
            dict(status="unavailable"),
        ):
            self.request("A", {"text:1": (0, 7)}, **options)
        self.assertEqual(background.collect(self, self.state), [])
        self.assertFalse(self.reads)

    def test_revocation_or_purpose_change_blocks_reuse_before_opening_any_artifact(self):
        self.document("A", {"text:1": "PRIVATE"})
        self.request("A", {"text:1": (0, 7)})
        for change in (dict(allow_api=False), dict(purpose="model"), dict(id="B")):
            state = deepcopy(self.state)
            state["sources"]["A"].update(change)
            with self.subTest(change=change), self.assertRaises(Problem):
                background.collect(self, state)
        self.assertFalse(self.reads)

    def test_window_integrity_and_size_checked_for_both_lookups(self):
        self.document("A", {"pdf:1": "a" * (lookup.MAX_CHARS + 1), "pdf:2": "b"})
        old = self.request("A", {"pdf:1": (0, lookup.MAX_CHARS + 1)})
        latest = self.request("A", {"pdf:2": (0, 1)})
        with self.assertRaises(Problem):
            background.collect(self, self.state)
        old["windows"]["pdf:1"].update(end=1, digest="wrong")
        with self.assertRaises(Problem):
            background.collect(self, self.state)
        old["windows"] = None
        with self.assertRaises(Problem):
            background.collect(self, self.state)
        self.state["inquiries"] = [latest]
        latest["windows"]["pdf:2"]["start"] = -1
        with self.assertRaises(Problem):
            background.collect(self, self.state)
