"""The retrieval step is local, bounded and reproducible on the authorised corpus."""

import json
import unittest
from unittest.mock import patch

from polya.core.storage import digest
from polya.research import prior_search, sources


class LocalPriorSearch(unittest.TestCase):
    def setUp(self):
        self.pages = {}
        self.state = dict(brief={}, sources={}, evidence={})
        self.claim = dict(statement="The periodic orbit.", candidate=dict(derivation="Use a factorization."))

    def document(self, key, *pages, **options):
        meta = sources.record(key, "Synthetic study", "A. Author", "2020", "1", allow_api=True)
        self.state["sources"][key] = dict(meta, access="full_text" if pages else "unavailable", **options)
        self.pages[key] = {f"pdf:{n + 1}": text for n, text in enumerate(pages)}

    def collect(self, evidence=()):
        def read(store, doc):
            self.assertTrue(sources.readable(doc))
            self.assertEqual(sources.purpose(doc, {}), "reference")
            return self.pages[doc["id"]]

        with patch("polya.research.sources.pages_for", side_effect=read):
            scope, leads = prior_search.collect(None, self.state, self.claim, evidence)
        return scope, {r["source"]["id"]: r for r in leads}

    def test_rare_present_terms_survive_long_derivations_and_pdf_line_breaks(self):
        self.document("A", "A time-periodic orbit exists.", "Use a factori-\nzation and a change of variable.")
        self.document("B", "model-only factorization", purpose="model")
        self.document("C", "not authorised", allow_api=False)
        self.claim["candidate"]["derivation"] += " " + " ".join(
            "unmatched" + chr(97 + i) * 3 + chr(97 + j) for i in range(6) for j in range(10)
        )
        self.claim["candidate"]["derivation"] += r" \cite{SecretKey} \ref{cl:NotATerm}"
        scope, results = self.collect()
        self.assertEqual((scope["references"], scope["originals"]), (1, 1))
        self.assertEqual(set(results), {"A"})
        self.assertEqual(scope["terms"]["method"], ["factorization"])
        ex = results["A"]["excerpts"]
        self.assertEqual(ex["result"]["page"], "pdf:1")
        self.assertEqual(ex["method"]["page"], "pdf:2")
        for match in scope["entries"][0]["matches"]:
            text = self.pages["A"][match["page"]][match["start"] : match["start"] + match["length"]]
            self.assertEqual(match["digest"], digest(text))
            self.assertEqual(ex[match["axis"]]["text"], text)
        self.assertNotIn("change of variable", json.dumps(scope))
        self.assertNotIn("SecretKey", json.dumps(results))

    def test_ranking_bounds_each_query_and_preserves_dependencies_and_author_requests(self):
        for n in range(10):
            self.document("D" + str(n), "A periodic orbit follows from factorization.")
        self.document("Chosen", "Cover page only", required=True)
        self.document("Premise", "A different argument")
        self.document("Background", "Background convention")
        self.document("Supplement", "Additional statement")
        self.state.update(
            evidence={"E8": dict(source="Premise")},
            inquiries=[dict(source="Background", purpose="reference", status="found")],
            prior_supplied=["Supplement"],
        )
        scope, leads = self.collect(["E8"])
        self.assertEqual(scope["references"], 14)
        self.assertEqual(set(leads), {"D0", "D1", "D2", "D3", "Chosen", "Premise", "Background", "Supplement"})
        self.state["sources"] = dict(reversed(list(self.state["sources"].items())))
        self.assertEqual(self.collect(["E8"]), (scope, leads))

    def test_chinese_bigrams_and_overlapping_windows_preserve_physical_offsets(self):
        self.document("D", "x " * 698 + "强单调映射泛收敛" + " y" * 1600, title="")
        self.claim["statement"] = "强单调映射的收敛"
        scope, leads = self.collect()
        hit = leads["D"]["excerpts"]["result"]
        self.assertGreater(hit["start"], 0)
        self.assertIn("强单调映射泛收敛", hit["text"])
        self.assertLessEqual(len(hit["text"]), 1400)
        self.assertIn("收敛", scope["terms"]["result"])
        self.assertEqual(len(leads["D"]["header"]["pdf:1"]), 600)

    def test_a_catalogue_hit_alone_is_never_an_original(self):
        self.document("Index", title="Periodic orbits")
        self.document("Text", "the and for let proof implies assert")
        scope, leads = self.collect()
        self.assertFalse(leads["Index"]["available"])
        self.assertTrue(leads["Text"]["available"])
        self.assertEqual(scope["originals"], 1)
        self.assertTrue(all(not r["matches"] for r in scope["entries"]))
