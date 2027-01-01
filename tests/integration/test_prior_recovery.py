"""Real checkpoints and ledger, synthetic cross-page source and offline reviewers."""

from copy import deepcopy
from unittest.mock import patch

from polya.core.errors import Problem
from polya.research import (
    contracts,
    graph,
    literature,
    lookup,
    manage,
    paper,
    prior_review,
    provenance,
    report,
    sources,
)

from tests.fixtures.research import FACT, OfflineCase
from tests.fixtures.scenarios import focus

START = "Deﬁnition 1.2. An integer is even if"
END = "it is twice another integer. This convention includes zero."
NOTE = r"We follow the definition of even in \cite{Note}, Definition 1.2."
FIRST = dict(FACT, page="pdf:3", quote=START, locator="Deﬁnition 1.2.", relation="direct")
SECOND = dict(FACT, page="pdf:4", quote=END, locator="twice another integer", relation="bridge")


class PriorRecovery(OfflineCase):
    def setUp(self):
        super().setUp()
        self.configure(literature_mode="on_demand")
        self.queue["explore"] = [focus()]
        self.pages = {
            1: "Synthetic Note\nA. Example, 2020, version 1",
            2: "Preface and preliminary notation.",
            3: "Introduction. " * 155 + "\n" + START,
            4: END + "\nLemma 1.3. UNRELATED_TEXT",
            5: "A different unrelated page.",
            9: "We use the sum of two equal integers in this example.",
            10: "A continuation about the factorization of their sum.",
        }
        path = self.base / "source-on-disk.pdf"
        path.write_bytes(b"%PDF-synthetic")
        with patch("polya.manuscript.pdf_reference.extract_pages", return_value=self.pages):
            self.add(filename=path)

    def request_page(self, query):
        return self.audit(decision="lookup", source="Note", query=query, reason="Trace this convention.")

    def audit(self, **overrides):
        return lambda p, schema: dict(self.reply("prior_review", p, schema), **overrides)

    def give_credit(self, *ids):
        return self.audit(
            comparisons=[dict(id="Note", assessment="credit", reason="The definition is shared.")],
            credits=[dict(id=k, kind="definition", step="even", distinction="Use the same convention.") for k in ids],
        )

    def source_verdict(self, **changes):
        def answer(p, schema):
            return dict(dict(self.reply("source_review", p, schema), relation="related"), **changes)

        return answer

    def pair(self, **last):
        self.queue["literature"] = [dict(summary="reading", evidence=[FIRST, SECOND])]
        self.queue["source_review"] = [
            self.source_verdict(definition="continued"),
            self.source_verdict(**{"definition": "continued", **last}),
        ]

    def writer(self, p, schema):
        return dict(self.reply("write", p, schema), setting=NOTE)

    def test_new_lookup_quotes_each_physical_page_and_credits_only_the_definition(self):
        self.queue["prior_review"] = [self.request_page("pdf:3"), self.give_credit("E1", "E2")]
        self.pair()
        self.queue["write"] = [self.writer]
        s = self.run_job()
        self.assertEqual(s["stage"], "compile")
        self.assertEqual(self.roles().count("literature"), 1)
        self.assertEqual(self.roles().count("source_review"), 2)
        self.assertEqual(s["claims"]["T"]["uses"], [])
        self.assertEqual([r["page"] for r in provenance.plan(s)], ["pdf:3", "pdf:4"])
        for eid, proposal in (("E1", "direct"), ("E2", "bridge")):
            e = graph.usable(s, eid, comparison=True)
            self.assertEqual((e["relation"], e["proposed_relation"]), ("related", proposal))
            self.assertEqual(e["review"]["definition"], "continued")
            self.assertEqual(self.pages[int(e["page"][4:])][e["start"] : e["end"]], e["quote"])
            with self.assertRaises(Problem):
                graph.usable(s, eid)
        for role, p, body in self.requests:
            if role == "literature":
                self.assertEqual(list(p["pages"]), ["pdf:3", "pdf:4"])
                self.assertNotIn("UNRELATED_TEXT", str(p["pages"]))
            if role == "source_review":
                raw = p["evidence"]
                self.assertNotIn("Trace this convention", body["input"])
                self.assertNotIn("relation", raw)
                self.assertEqual(set(raw["adjacent_pages"]), {"pdf:3", "pdf:4"} - {raw["page"]})
            if role == "prior_review" and p["originals"]:
                self.assertEqual(p["allowed_credits"], {"E1": ["definition"], "E2": ["definition"]})
                self.assertEqual(p["joint_definitions"], [{"pdf:3": ["E1"], "pdf:4": ["E2"]}])
            if role == "paper_review":
                self.assertEqual(len(p["originals"]), 2)
                self.assertTrue(all("adjacent_pages" in r for r in p["originals"]))
            self.assertNotIn("source-on-disk.pdf", body["input"])
        c = s["claims"]["T"]
        row = provenance.current(s, c)
        partial = deepcopy(row)
        partial["audit"]["credits"].pop()
        with self.assertRaisesRegex(Problem, "跨页定义"):
            provenance.check(s, c, partial)
        for kind in ("method", "application", "same", "stronger", "extension"):
            bad = deepcopy(row)
            bad["audit"]["credits"][0]["kind"] = kind
            with self.subTest(kind=kind), self.assertRaisesRegex(Problem, "未核实该署引用途"):
                provenance.check(s, c, bad)
        tex, bib = paper.read_draft(self.store, s)
        self.assertIn(NOTE, tex)
        self.assertEqual(bib.count("@misc{Note,"), 1)
        paper.verify_paper(s)
        self.store.verify(s)
        text = report.markdown(s, report.status(self.store))
        self.assertIn("实际研读页　pdf:3、pdf:4", text)
        self.assertIn("已核实定义出处", text)
        self.assertIn("研读初判　direct　独立核对　related", text)
        self.network.assert_not_called()

    def test_uncertain_continuation_cannot_be_credited_from_only_the_first_page(self):
        self.queue["prior_review"] = [self.request_page("pdf:3"), self.give_credit("E1")]
        self.pair(identity="uncertain")
        s = self.run_job("needs_input")
        self.assertEqual(s["prior_lookups"][0]["status"], "unverified")
        self.assertEqual(s["evidence"]["E2"]["status"], "disputed")
        self.assertEqual(s["prior_reviews"][-1]["unresolved"], ["Note"])
        self.assertEqual(self.requests[-1][1]["originals"], [])
        self.assertNotIn("write", self.roles())

    def test_same_request_for_the_second_page_reuses_the_pair_instead_of_changing_items(self):
        self.queue["prior_review"] = [
            self.request_page("pdf:3"),
            self.request_page("第 4 页"),
            self.give_credit("E1", "E2"),
        ]
        self.pair()
        self.queue["write"] = [self.writer]
        s = self.run_job()
        self.assertEqual(self.roles().count("literature"), 1)
        self.assertEqual(self.roles().count("source_review"), 2)
        self.assertEqual(s["prior_lookups"][1]["reused_from"], s["prior_lookups"][0]["call"])
        self.assertEqual(list(s["evidence"]), ["E1", "E2"])
        self.assertEqual(s["prior_lookups"][0]["ids"], s["prior_lookups"][1]["ids"])
        damaged = deepcopy(s["evidence"]["E2"])
        damaged["comparison_windows"]["pdf:3"]["digest"] = "wrong"
        with self.assertRaisesRegex(Problem, "片段已改变"):
            sources.raw_evidence(self.store, s, damaged)

    def test_separate_definitions_are_not_joined_and_partial_rereads_cannot_split_a_pair(self):
        w = {"pdf:3": {}, "pdf:4": {}}
        first = dict(source="Note", status="verified", comparison_windows=w, review={"definition": "confirmed"})
        state = dict(
            evidence={"E1": dict(first, page="pdf:3", reading_call=4), "E2": dict(first, page="pdf:4", reading_call=4)}
        )
        self.assertEqual(provenance.joint_definitions(state, ["E1", "E2"]), [])
        state["evidence"]["E2"].update(reading_call=12, review={"definition": "continued"})
        self.assertEqual(provenance.joint_definitions(state, ["E1", "E2"]), [{"pdf:3": ["E1"], "pdf:4": ["E2"]}])
        state["evidence"]["E2"]["source"] = "AnotherNote"
        self.assertEqual(provenance.joint_definitions(state, ["E1", "E2"]), [])

    def test_new_reviews_require_an_explicit_definition_check_even_for_previously_used_results(self):
        e = dict(id="E1", relation="direct", review={"relation": "direct", "identity": "match"})
        claim = dict(uses=[{"id": "E1", "mode": "direct"}])
        self.assertIn("application", provenance.credit_kinds(e, claim))
        self.assertNotIn("definition", provenance.credit_kinds(e, claim))
        self.assertIn("definition", provenance.credit_kinds(e, claim, legacy=True))
        e["review"]["definition"] = "absent"
        self.assertNotIn("definition", provenance.credit_kinds(e, claim, legacy=True))

    def test_definition_requires_identity_and_independent_positive_confirmation(self):
        for relation in ("direct", "bridge"):
            for changes in (
                dict(identity="uncertain"),
                dict(definition="uncertain"),
                dict(definition="absent"),
                dict(definition="continued"),
                dict(relation="method"),
                dict(relation="unverified"),
            ):
                v = dict(identity="match", relation="related", definition="confirmed")
                v.update(changes)
                item = dict(relation=relation, review=v)
                with self.subTest(proposed=relation, review=v):
                    self.assertEqual(literature._verdict(item, comparison=True), "disputed")
                    self.assertEqual(item["relation"], relation)
            item = dict(relation=relation, review=dict(identity="match", relation="related", definition="confirmed"))
            self.assertEqual(literature._verdict(item, comparison=False), "disputed")
            self.assertEqual(item["relation"], relation)

    def test_ordinary_requests_get_only_one_local_adjacent_continuation(self):
        self.queue["prior_review"] = [
            self.request_page("Missing 1"),
            self.request_page("Missing 2"),
            self.request_page("pdf:9"),
            self.request_page("pdf:10"),
            self.request_page("pdf:5"),
        ]
        self.queue["literature"] = [dict(summary="no candidate", evidence=[])] * 2
        s = self.run_job("needs_input")
        rows = s["prior_lookups"]
        self.assertEqual(len(rows), prior_review.MAX_LOOKUPS + 1)
        self.assertEqual(rows[-1]["followup_of"], rows[-2]["call"])
        self.assertEqual(set(rows[-1]["windows"]), {"pdf:9", "pdf:10"})
        reviews = [p for role, p, _ in self.requests if role == "prior_review"]
        self.assertEqual(reviews[-2]["continuation_pages"], {"Note": ["pdf:10"]})
        self.assertEqual(reviews[-1]["continuation_pages"], {})
        self.assertEqual(reviews[-1]["lookups_left"], 0)
        self.assertEqual(self.roles().count("literature"), 2)
        self.network.assert_not_called()

    def make_old_stop(self, *, identity="match"):
        self.queue["prior_review"] = [
            self.request_page("Missing 1"),
            self.request_page("Missing 2"),
            self.request_page("pdf:3"),
            self.audit(decision="need_source", reason="The definition needs the next page."),
        ]
        self.queue["literature"] = [dict(summary="old single page", evidence=[FIRST])]
        self.queue["source_review"] = [self.source_verdict(identity=identity)]
        original = self.store.checkpoint

        def legacy(s, *args, **kwargs):
            if s["stage"] == "needs_input":
                s["engine"] = "previous"
            return original(s, *args, **kwargs)

        with (
            patch.object(lookup, "comparison", side_effect=lookup.find),
            patch.object(contracts, "PRIOR_SOURCE_REVIEW", contracts.SCHEMAS["source_review"]),
            patch.object(literature, "_verdict", return_value="disputed"),
            patch.object(self.store, "checkpoint", side_effect=legacy),
        ):
            old = self.run_job("needs_input")
        self.assertEqual(old["prior_lookups"][-1]["status"], "unverified")
        return old

    def upgrade(self):
        with patch("polya.research.manage.subprocess.run") as tests:
            tests.return_value.returncode = 0
            return manage.upgrade(self.store)

    def test_upgrade_keeps_history_and_reopens_only_the_missing_continuation(self):
        old = self.make_old_stop()
        rev = self.store.load()[0]
        ledger = report.calls(self.store)
        self.assertEqual(self.upgrade(), rev + 1)
        new = self.state()
        self.assertEqual(new["stage"], "prior_lookup")
        self.assertEqual(self.store.control()["status"], "paused")
        self.assertEqual(new["claims"], old["claims"])
        self.assertEqual(new["evidence"], old["evidence"])
        self.assertEqual(new["prior_reviews"], old["prior_reviews"])
        self.assertEqual(new["prior_lookups"][:-1], old["prior_lookups"])
        self.assertEqual(new["open"], [])
        self.assertEqual(new["failures"][-1]["reason"], old["open"][-1]["reason"])
        self.assertEqual(new["prior_lookups"][-1]["query"], "pdf:4")
        self.assertIn("Deﬁnition 1.2", new["prior_lookups"][-1]["reason"])
        self.assertTrue(new["prior_lookups"][-1]["definition_pages"])
        self.assertIn("本机续读", report.markdown(new, report.status(self.store)))
        self.assertEqual(self.store.load(rev)[1], old)
        self.assertEqual(report.calls(self.store), ledger)
        self.assertFalse(prior_review.recover(self.store, rev + 1, new))
        self.pair()
        self.queue["prior_review"] = [self.give_credit("E2", "E3")]
        self.queue["write"] = [self.writer]
        s = self.run_job()
        self.assertEqual(s["stage"], "compile")
        self.assertEqual(s["evidence"]["E1"], old["evidence"]["E1"])
        self.assertEqual(s["evidence"]["E1"]["status"], "disputed")
        self.assertEqual(self.roles().count("prove"), 1)
        self.assertEqual(self.roles().count("referee"), 1)
        self.assertEqual(self.roles().count("source_review"), 3)
        self.assertEqual(self.roles().count("literature"), 2)
        self.assertEqual(s["prior_reviews"][-1]["unresolved"], [])
        self.assertEqual(s["prior_reviews"][-1]["evidence"], ["E2", "E3"])
        paper.verify_paper(s)
        self.network.assert_not_called()

    def test_no_recovery_for_unverified_identity_or_another_workspace_stop(self):
        old = self.make_old_stop(identity="uncertain")
        self.upgrade()
        new = self.state()
        self.assertEqual(new["stage"], "needs_input")
        self.assertEqual(new["prior_lookups"], old["prior_lookups"])
        self.assertEqual(new["open"], old["open"])

    def test_migration_respects_permissions_proof_change_and_original_ledger(self):
        old = self.make_old_stop()
        rev = self.store.load()[0]
        for change in (
            "disabled",
            "model",
            "claim",
            "other",
            "old",
            "already_read",
            "not_exhausted",
            "wrong_item",
            "other_stop",
        ):
            s = deepcopy(old)
            if change == "disabled":
                s["sources"]["Note"]["allow_api"] = False
            elif change == "model":
                s["sources"]["Note"]["purpose"] = "model"
            elif change == "claim":
                s["claims"]["T"]["receipt"]["digest"] = "different"
            elif change == "other":
                s["open"][-1]["stage"] = "referee"
            elif change == "old":
                s["prior_reviews"][-1]["revision"] -= 1
            elif change == "not_exhausted":
                s["prior_lookups"].pop(0)
            elif change == "wrong_item":
                s["evidence"]["E1"]["quote"] = "An integer is even if"
            elif change == "other_stop":
                s["open"][-1]["reason"] = "A different manual stop"
            else:
                s["prior_lookups"][-1]["windows"]["pdf:4"] = {}
            with self.subTest(change=change):
                self.assertFalse(prior_review.recover(self.store, rev, s))
                self.assertEqual(s["stage"], "needs_input")
        old["evidence"]["E1"]["review"]["reason"] = "a forged verdict"
        with self.assertRaisesRegex(Problem, "调用记录"):
            prior_review.recover(self.store, rev, old)
