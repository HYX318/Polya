"""Authorised reading may propose, but never independently approve, a local bibliography."""
from research import graph, literature, manage, paper, sources
from test_research import FACT, TEXT, OfflineCase
from workspace import Problem


def reading(**overrides):
    bib = dict(title="Synthetic Note", authors=["A. Example"], year="2020", version="version 1", doi="")
    return dict(summary="READING_SENTINEL", evidence=[FACT], bibliography=dict(bib, **overrides))


class LocalBibliography(OfflineCase):
    def register(self, **fields):
        manage.add_source(self.store, None, filename=self.source_file, allow_api=True, **fields)

    def test_first_reading_persists_a_candidate_then_one_independent_check_per_finding(self):
        self.register()
        self.queue["literature"] = [dict(reading(), evidence=[FACT, FACT])]
        pending = self.run_job(steps=2)
        self.assertEqual(self.roles(), ["literature"])
        self.assertFalse(sources.complete_metadata(pending["sources"]["Local1"]))
        self.assertEqual(pending["literature"][0]["bibliography"]["fields"]["year"], "2020")
        with self.assertRaisesRegex(Problem, "书目信息"):
            paper.bibliography(pending, ["Local1"])
        state = self.run_job(steps=3)
        self.assertEqual(self.roles(), ["literature", "source_review", "source_review"])
        doc = state["sources"]["Local1"]
        self.assertEqual(doc["title"], "Synthetic Note")
        self.assertEqual(doc["version"], "version 1")
        first = graph.usable(state, "E1")
        self.assertEqual(graph.usable(state, "E2")["status"], "verified")
        self.assertEqual(doc["metadata_receipt"]["reading_call"], first["reading_call"])
        self.assertEqual(doc["metadata_receipt"]["review_call"], first["review_call"])
        self.assertIn("author = {A. Example}", paper.bibliography(state, ["Local1"]))
        for role, packet, request in self.requests:
            self.assertNotIn(self.source_file.name, request["input"])
            if role == "source_review":
                self.assertNotIn("SENTINEL", request["input"])
                self.assertEqual(packet["evidence"]["source"]["title"], "Synthetic Note")

    def test_missing_or_invented_fields_cannot_pass_local_checks(self):
        self.register()
        doc = self.state()["sources"]["Local1"]
        pages = sources.pages_for(self.store, doc)
        for bad in (dict(title="Invented"), dict(authors=["A. Example", "Nobody"]),
                    dict(year=""), dict(year="2021"), dict(doi="10.1234/test"), dict(version="v4")):
            with self.subTest(bad=bad):
                proposal = literature.propose_bibliography(doc, pages, reading(**bad)["bibliography"], 42)
                self.assertIn("error", proposal)
        self.queue["literature"] = [reading(year="2021")]
        state = self.run_job(steps=7)
        self.assertEqual(state["evidence"]["E1"]["status"], "disputed")
        self.assertNotIn("source_review", self.roles())
        self.assertEqual(self.roles()[-1], "plan")
        self.assertFalse(self.requests[-1][1]["evidence"])
        self.assertFalse(state["sources"]["Local1"]["year"])

    def test_ambiguous_identity_does_not_promote_even_a_located_candidate(self):
        self.register()
        self.queue["literature"] = [reading()]
        self.queue["source_review"] = [lambda p, s: dict(self.reply("source_review", p, s), identity="uncertain")]
        state = self.run_job(steps=4)
        self.assertEqual(state["evidence"]["E1"]["status"], "disputed")
        self.assertFalse(literature.verified(state))
        self.assertFalse(state["sources"]["Local1"]["title"])

    def test_known_fields_are_preserved_and_untagged_copy_has_an_explicit_fingerprint(self):
        self.source_file.write_text(TEXT.replace(", version 1", " DOI 10.1234/abc"))
        self.register(title="Synthetic Note")
        self.queue["literature"] = [reading(title="Never overwrite", version="", doi="10.1234/abc")]
        state = self.run_job(steps=4)
        doc = state["sources"]["Local1"]
        self.assertEqual(doc["title"], "Synthetic Note")
        self.assertEqual(doc["doi"], "10.1234/abc")
        self.assertEqual(doc["url"], "https://doi.org/10.1234/abc")
        self.assertEqual(doc["version"], "Local copy SHA-256 " + doc["files"][doc["original"]][:16])
        self.assertNotIn("title", doc["metadata_receipt"]["fields"])
        self.assertEqual(graph.usable(state, "E1")["identity_checks"]["version_source"], "local_digest")
        manage.add_source(self.store, "Local1", replace=True, allow_api=False)
        self.assertEqual(self.state()["sources"]["Local1"]["metadata_receipt"], doc["metadata_receipt"])
        self.source_file.write_text("Other material")
        manage.add_source(self.store, "Local1", filename=self.source_file, replace=True)
        replaced = self.state()["sources"]["Local1"]
        self.assertEqual(replaced["title"], "Synthetic Note")
        self.assertFalse(any(replaced[k] for k in ("authors", "version", "year", "doi", "url")))
        self.assertNotIn("metadata_receipt", replaced)

    def test_only_first_block_collects_metadata_even_if_the_claim_is_in_a_later_block(self):
        self.source_file.write_text(TEXT.replace("\f", "\f" + "x" * sources.PAGE_LIMIT + " "))
        self.register()
        self.queue["literature"] = [dict(reading(), evidence=[]), dict(summary="body", evidence=[]),
                                    dict(summary="source", evidence=[FACT])]
        state = self.run_job(steps=6)
        self.assertEqual(self.roles(), ["literature", "literature", "literature", "source_review"])
        schemas = [request["text"]["format"]["schema"] for role, _, request in self.requests if role == "literature"]
        self.assertEqual(["bibliography" in s["properties"] for s in schemas], [True, False, False])
        self.assertEqual(graph.usable(state, "E1")["status"], "verified")
