"""End-to-end prior-work review, from an uncited proof to the exact article passage."""

import json
import zipfile
from copy import deepcopy
from io import BytesIO
from unittest.mock import patch

from polya.api.research_files import resource
from polya.core.errors import Problem
from polya.core.storage import digest, encode
from polya.research import graph, manage, paper, prior_review, provenance, report

from tests.fixtures.research import FACT, TARGET, OfflineCase, review
from tests.fixtures.scenarios import focus, propose

ACK = r"We adapt the factorization in Lemma 1 of \cite{Note} to two equal inputs."
DEFINITION = r"We follow the convention of \cite{Note} for the meaning of even."


class PriorWorkReview(OfflineCase):
    def setUp(self):
        super().setUp()
        self.configure(literature_mode="on_demand")

    def reply(self, role, packet, schema):
        if role == "explore":
            return focus()
        return super().reply(role, packet, schema)

    def audit(self, **changes):
        def answer(packet, schema):
            return dict(self.reply("prior_review", packet, schema), **changes)

        return answer

    def check_source(self, kind="method", relation="method", *, identity="match"):
        self.add()
        self.queue["prior_review"] = [
            self.audit(
                decision="lookup",
                source="Note",
                query="Lemma 1",
                method="uncertain",
                reason="Look up the factorization.",
            ),
            self.audit(
                result={"same": "known", "stronger": "known", "extension": "extension"}.get(kind, "elementary"),
                method="adapted" if kind == "method" else "elementary",
                comparisons=[dict(id="Note", assessment="credit", reason="A matching factorization.")],
                credits=[dict(id="E1", kind=kind, step="factoring", distinction="Here the inputs coincide.")],
            ),
        ]
        self.queue["literature"] = [dict(summary="READING_SENTINEL", evidence=[dict(FACT, relation=relation)])]
        self.queue["source_review"] = [
            lambda p, s: dict(
                self.reply("source_review", p, s),
                relation=relation,
                identity=identity,
                definition="confirmed" if kind == "definition" else "absent",
            )
        ]

    def writer(self, *, proof="", setting="", introduction=""):
        def answer(packet, schema):
            result = self.reply("write", packet, schema)
            result["claims"][0]["proof"] += "\n" + proof
            result["setting"] += "\n" + setting
            if introduction:
                result["introduction"] += "\n" + introduction
            return result

        return answer

    def test_uncited_method_recovered_verified_credited_and_checked_after_polish(self):
        self.check_source()
        self.queue["write"] = [self.writer(proof=ACK)]
        s = self.run_job()
        self.assertEqual(s["stage"], "compile")
        self.assertEqual(
            self.roles()[3:10],
            [
                "referee",
                "prior_review",
                "literature",
                "source_review",
                "prior_review",
                "write",
                "paper_review",
            ],
        )
        proof = s["claims"]["T"]
        self.assertEqual(proof["uses"], [])
        self.assertEqual(proof["receipt"]["audit"]["checks"]["citations"], "none")
        self.assertNotIn(r"\cite", proof["candidate"]["derivation"])
        self.assertEqual(s["prior_lookups"][0]["status"], "verified")
        self.assertEqual(provenance.plan(s)[0]["kind"], "method")
        self.assertEqual(s["evidence"]["E1"]["review"]["relation"], "method")
        self.assertEqual(self.roles().count("paper_review"), 2)
        for role, packet, body in self.requests:
            if role in {"prior_review", "source_review", "paper_review"}:
                self.assertEqual(body["model"], "test-reader")
                for token in ("SENTINEL", "AUTHOR_SELF_EVALUATION", "note.txt", "FOCUS_REASON", "PLAN_REASON"):
                    self.assertNotIn(token, body["input"])
            if role == "prior_review":
                self.assertEqual(packet["claim"]["derivation"], proof["candidate"]["derivation"])
                self.assertEqual(packet["compare_ids"], ["Note"])
                self.assertIn("text:2", str(packet["search"]))
            if role == "source_review":
                self.assertEqual(packet["claim"]["statement"], TARGET["statement"])
                self.assertNotIn("Look up the factorization", body["input"])
            if role == "paper_review":
                self.assertEqual(packet["source_ids"], ["E1"])
                self.assertNotIn("distinction", packet["attribution_plan"][0])
                self.assertIn(ACK, packet["manuscript"])
        self.network.assert_not_called()
        tex, bib = paper.read_draft(self.store, s)
        self.assertIn(ACK, tex)
        self.assertIn("@misc{Note,", bib)
        self.assertEqual(s["paper"]["math"]["audit"]["attributions"][0]["passage"], ACK)
        paper.verify_paper(s)
        files = report.documents(report.snapshot(self.store))
        self.assertIn(ACK, files["report.md"].decode())
        self.assertEqual(json.loads(files["proofs.json"])["prior_reviews"], s["prior_reviews"])
        self.assertEqual(json.loads(files["literature.json"])["prior_lookups"], s["prior_lookups"])

    def test_definition_is_credited_near_the_setting_but_never_a_premise(self):
        self.check_source("definition", "related")
        self.queue["write"] = [self.writer(introduction=DEFINITION), self.writer(setting=DEFINITION)]
        s = self.run_job()
        self.assertEqual(s["stage"], "compile")
        self.assertEqual(self.roles().count("write"), 2)
        self.assertIn("定义", str(s["failures"]))
        with self.assertRaisesRegex(Problem, "独立核查"):
            graph.usable(s, "E1")
        self.assertEqual(graph.usable(s, "E1", comparison=True)["source"], "Note")
        self.assertEqual(provenance.plan(s)[0]["kind"], "definition")
        paper.verify_paper(s)

    def test_definition_repeated_in_proof_is_rejected_with_specific_feedback(self):
        self.check_source("definition", "related")
        self.queue["write"] = [self.writer(proof=DEFINITION, setting=DEFINITION), self.writer(setting=DEFINITION)]
        s = self.run_job()
        writes = [p for role, p, _ in self.requests if role == "write"]
        self.assertEqual(len(writes), 2)
        self.assertEqual(writes[0]["citation_targets"], {"definition_sources": ["Note"], "proof_sources": {"T": []}})
        self.assertIn("T: 陈述或证明多引 ['Note']", writes[1]["revision"]["problem"])
        self.assertEqual(s["stage"], "compile")
        paper.verify_paper(s)

    def test_mixed_credits_only_require_method_in_its_own_proof(self):
        from polya.research import attribution

        plan = [
            dict(claim="L", kind="definition", source="Note"),
            dict(claim="T", kind="definition", source="Note"),
            dict(claim="T", kind="method", source="Note"),
        ]
        targets = attribution.citation_targets(["L", "T"], plan)
        self.assertEqual(targets, {"definition_sources": ["Note"], "proof_sources": {"L": [], "T": ["Note"]}})
        items = [dict(id="L", statement="", proof=DEFINITION), dict(id="T", statement="", proof=r"\cite{E1}")]
        feedback = attribution.citation_feedback(items, targets)
        self.assertIn("L: 陈述或证明多引 ['Note']", feedback)
        self.assertIn("T: 陈述或证明多引 ['E1']，证明缺引 ['Note']", feedback)
        items[0]["proof"], items[1]["proof"] = "", ACK
        self.assertEqual(attribution.citation_feedback(items, targets), "")

    def test_prior_result_must_be_cited_where_the_proof_uses_it(self):
        self.check_source("stronger", "related")
        credit = r"Lemma 1 of \cite{Note} covers unequal inputs as well."
        self.queue["write"] = [self.writer(introduction=credit), self.writer(proof=credit)]
        s = self.run_job()
        self.assertEqual(s["stage"], "compile")
        self.assertEqual(self.roles().count("write"), 2)
        self.assertEqual(self.roles().count("prove"), 1)
        self.assertIn("引用", str(s["failures"]))
        record = provenance.current(s, s["claims"]["T"])
        self.assertEqual(record["audit"]["result"], "known")
        self.assertEqual(provenance.plan(s)[0]["kind"], "stronger")
        paper.verify_paper(s)

    def test_no_original_does_not_support_a_negative_search_result(self):
        self.queue["prior_review"] = [self.audit(result="unmatched")]
        s = self.run_job("needs_input")
        self.assertIn("没有实际比对", s["prior_reviews"][-1]["blocked"])
        self.assertEqual(s["goal_status"], "reviewed")
        self.assertNotIn("prior", s["claims"]["T"])
        self.assertNotIn("write", self.roles())
        self.assertIsNone(s["paper"])
        with self.assertRaisesRegex(Problem, "缺少独立文献溯源"):
            provenance.plan(s)

    def test_lookup_cannot_use_private_or_model_only_documents(self):
        self.add(allow_api=False)
        manage.add_source(self.store, "ModelOnly", filename=self.source_file, allow_api=True, purpose="model")
        self.queue["prior_review"] = [self.audit(decision="lookup", source="ModelOnly", query="Lemma 1")]
        s = self.run_job("needs_input")
        row = s["prior_reviews"][0]
        self.assertEqual(row["scope"]["references"], 0)
        self.assertIn("授权", row["blocked"])
        role, packet, body = self.requests[-1]
        self.assertEqual(role, "prior_review")
        self.assertEqual(packet["compare_ids"], [])
        self.assertNotIn("Synthetic Note", body["input"])
        self.assertNotIn("note.txt", body["input"])
        self.assertNotIn("literature", self.roles())
        self.network.assert_not_called()

    def test_supplement_missing_reference_and_authorize_without_discarding_math(self):
        self.queue["prior_review"] = [
            self.audit(decision="need_source", result="uncertain", reason="Please provide the note on even sums.")
        ]
        blocked = self.run_job("needs_input")
        receipt = blocked["claims"]["T"]["receipt"]
        self.add(allow_api=False)
        self.assertEqual(self.state()["stage"], "needs_input")
        self.assertEqual(self.state()["claims"], blocked["claims"])
        manage.add_source(self.store, "Note", allow_api=True, replace=True)
        pending = self.state()
        self.assertEqual(pending["stage"], "prior_review")
        self.assertEqual(pending["open"], [])
        self.assertEqual(pending["claims"]["T"]["receipt"], receipt)
        self.assertEqual(self.roles().count("prior_review"), 1)
        self.queue["prior_review"] = [self.audit(result="unmatched")]
        s = self.run_job(steps=1)
        self.assertEqual(s["stage"], "write")
        self.assertEqual(s["claims"]["T"]["receipt"], receipt)
        self.assertEqual(self.roles().count("prove"), 1)
        self.assertEqual(self.requests[-1][1]["compare_ids"], ["Note"])
        self.assertEqual(self.roles().count("prior_review"), 2)

    def test_change_of_an_existing_authorized_original_still_invalidates_math(self):
        self.add()
        self.queue["prior_review"] = [self.audit(decision="need_source", result="uncertain")]
        self.run_job("needs_input")
        self.source_file.write_text("A different edition of the note.")
        self.add(allow_api=True, replace=True)
        s = self.state()
        self.assertEqual(s["claims"], {})
        self.assertEqual(s["stage"], "collect")

    def approve_search(self):
        self.configure(tools=dict(self.config["tools"], crossref=True), public_queries=["integer pairs"])
        self.network.side_effect = None
        self.network.return_value = json.dumps(dict(message=dict(items=[]))).encode()

    def test_late_public_search_preserves_proofs_and_never_repeats_completed_queries(self):
        initial = self.run_job(steps=5)
        self.assertEqual(initial["stage"], "prior_review")
        self.approve_search()
        self.network.assert_not_called()
        searched = self.run_job(steps=1)
        self.assertEqual(self.network.call_count, 1)
        self.assertIn("query.bibliographic=integer+pairs", self.network.call_args.args[0])
        self.assertEqual(searched["claims"], initial["claims"])
        self.assertEqual(searched["stage"], "prior_review")
        self.assertEqual(self.roles(), ["explore", "plan", "prove", "referee"])
        result = self.run_job(steps=1)
        self.assertEqual(result["stage"], "write")
        self.assertEqual(
            result["prior_reviews"][0]["scope"]["public"], [dict(provider="crossref", query="integer pairs", count=0)]
        )
        self.assertEqual(self.network.call_count, 1)
        self.assertEqual(self.roles().count("prove"), 1)

    def test_changed_public_scope_after_missing_source_resumes_review_only(self):
        self.queue["prior_review"] = [self.audit(decision="need_source", method="uncertain")]
        blocked = self.run_job("needs_input")
        self.approve_search()
        manage.sync(self.store, rescan=True)
        self.network.assert_not_called()
        self.assertEqual(self.state()["claims"], blocked["claims"])
        self.assertEqual(self.state()["stage"], "prior_review")
        self.assertEqual(self.state()["open"], [])
        final = self.run_job(steps=2)
        self.assertEqual(final["stage"], "write")
        self.assertEqual(self.roles().count("explore"), 1)
        self.assertEqual(self.roles().count("prior_review"), 2)
        self.assertEqual(self.network.call_count, 1)
        # A normal, explicit full rescan still starts over.
        manage.sync(self.store, rescan=True)
        self.assertEqual(self.state()["stage"], "collect")
        self.assertFalse(self.state()["claims"])

    def test_public_scope_expansion_invalidates_earlier_lemma_comparisons_only(self):
        self.queue["plan"] = [
            dict(propose(), claims=[dict(TARGET, id="L", kind="lemma"), dict(TARGET, depends_on=["L"])])
        ]
        before = self.run_job(steps=8)
        self.assertIn("prior", before["claims"]["L"])
        self.approve_search()
        after = self.run_job(steps=1)
        self.assertNotIn("prior", after["claims"]["L"])
        for key in ("T", "L"):
            self.assertEqual(before["claims"][key]["receipt"], after["claims"][key]["receipt"])
        s = self.run_job(steps=2)
        self.assertEqual([r["claim"] for r in s["prior_reviews"]], ["L", "L", "T"])
        self.assertEqual(s["stage"], "write")
        self.assertEqual(self.network.call_count, 1)

    def test_public_queries_are_author_selected_and_titles_do_not_prove_novelty(self):
        tools = dict(self.config["tools"], crossref=True)
        self.configure(tools=tools, public_queries=["parity"])
        self.network.side_effect = None
        self.network.return_value = json.dumps(
            dict(
                message=dict(
                    items=[
                        dict(
                            title=["Even integers"],
                            author=[dict(family="Example", given="A.")],
                            DOI="10.1000/test",
                            issued={"date-parts": [[2020]]},
                        )
                    ]
                )
            )
        ).encode()
        self.queue["prior_review"] = [self.audit(method="unmatched")]
        s = self.run_job("needs_input")
        self.assertEqual(self.network.call_count, 1)
        url = self.network.call_args.args[0]
        self.assertIn("query.bibliographic=parity", url)
        self.assertNotIn("even", url)
        scope = s["prior_reviews"][0]["scope"]
        self.assertEqual(scope["public"], [dict(provider="crossref", query="parity", count=1)])
        self.assertEqual(scope["originals"], 0)
        self.assertFalse(scope["entries"][0]["available"])
        self.assertIn("没有实际比对", s["prior_reviews"][0]["blocked"])
        self.assertNotIn("write", self.roles())

    def test_known_result_and_method_are_independently_compared(self):
        self.check_source("same", "related")
        self.run_job(steps=9)
        s = self.state()
        c = s["claims"]["T"]
        row = provenance.current(s, c)
        known = row["audit"]
        self.assertEqual(known["result"], "known")
        self.assertEqual(known["method"], "elementary")
        for kind in ("method", "application"):
            bad = dict(known, credits=[dict(known["credits"][0], kind=kind)])
            with self.subTest(kind=kind), self.assertRaises(Problem):
                provenance.check(s, c, dict(row, audit=bad))
        extension = dict(known, result="extension", credits=[dict(known["credits"][0], kind="extension")])
        provenance.check(s, c, dict(row, audit=extension))
        with self.assertRaisesRegex(Problem, "用途不一致"):
            provenance.check(s, c, dict(row, audit=dict(extension, result="known")))

    def test_empty_comparisons_or_unverified_credit_cannot_clear_a_result(self):
        self.add()
        s = self.run_job(steps=6)
        c = s["claims"]["T"]
        row = provenance.current(s, c)
        self.assertEqual(row["scope"]["originals"], 1)
        changes = [
            dict(comparisons=[]),
            dict(comparisons=row["audit"]["comparisons"] * 2),
            dict(comparisons=[dict(id="Note", assessment="uncertain", reason="Incomplete.")]),
            dict(comparisons=[dict(id="Note", assessment="credit", reason="This was borrowed.")]),
            dict(result="known"),
            dict(method="uncertain"),
            dict(method="adapted"),
            dict(credits=[dict(id="E999", kind="same", step="sum", distinction="independent")]),
        ]
        for change in changes:
            audit = dict(row["audit"], **change)
            with self.subTest(change=change), self.assertRaises(Problem):
                provenance.check(s, c, dict(row, audit=audit))

    def test_actual_premise_cannot_be_omitted_from_attribution(self):
        self.add()
        self.queue["explore"] = [focus("Note"), focus()]
        self.queue["plan"] = [propose("E1")]
        self.queue["prior_review"] = [
            self.audit(credits=[], comparisons=[dict(id="Note", assessment="distinct", reason="No borrowing alleged.")])
        ]
        s = self.run_job("needs_input")
        self.assertEqual(s["claims"]["T"]["uses"][0]["id"], "E1")
        self.assertIn("遗漏", s["prior_reviews"][-1]["blocked"])
        self.assertNotIn("write", self.roles())

    def test_each_lemma_has_its_own_review_and_credit_location(self):
        self.check_source()
        self.queue["plan"] = [
            dict(
                propose(),
                claims=[
                    dict(TARGET, id="L", kind="lemma", statement="Every multiple of four is even."),
                    dict(TARGET, depends_on=["L"]),
                ],
            )
        ]

        def misplaced(packet, schema):
            result = self.reply("write", packet, schema)
            self.assertEqual(packet["attribution_plan"][0]["claim"], "L")
            result["claims"][-1]["proof"] += "\n" + ACK
            return result

        self.queue["write"] = [misplaced, self.writer(proof=ACK)]
        s = self.run_job()
        self.assertEqual(s["stage"], "compile")
        self.assertEqual([p["claim"]["id"] for role, p, _ in self.requests if role == "prior_review"], ["L", "L", "T"])
        self.assertEqual(self.roles().count("write"), 3)
        self.assertEqual(self.roles().count("prove"), 2)
        self.assertEqual([r["claim"] for r in provenance.plan(s)], ["L"])
        self.assertEqual(s["claims"]["T"]["uses"], [])
        self.assertIn("引用", s["failures"][0]["reason"])
        self.assertEqual(
            [r["part"] for r in s["reviews"] if r["role"] == "paper_review"], ["body", "article", "article"]
        )
        paper.verify_paper(s)
        graph.invalidate(s, ["T"])
        self.assertIn("prior", s["claims"]["L"])
        self.assertNotIn("prior", s["claims"]["T"])
        graph.invalidate(s, ["L"])
        self.assertFalse(any(c.get("prior") for c in s["claims"].values()))

    def test_budget_pause_before_review_does_not_start_writing_or_reprove(self):
        self.configure(stage_budgets={"prior_review": {"max_calls": 0}})
        s = self.run_job()
        self.assertEqual(s["stage"], "prior_review")
        self.assertIn("prior_review max_calls", self.store.control()["reason"])
        self.assertEqual(self.roles(), ["explore", "plan", "prove", "referee"])
        self.configure(stage_budgets={"prior_review": {"max_calls": 1}})
        updated = self.run_job(steps=1)
        self.assertEqual(updated["stage"], "write")
        self.assertEqual(updated["claims"]["T"]["receipt"], s["claims"]["T"]["receipt"])
        self.assertEqual(self.roles().count("prove"), 1)
        self.assertEqual(report.status(self.store)["usage"]["by_role"]["prior_review"]["calls"], 1)

    def test_counterexample_review_also_checks_prior_work_before_closing(self):
        self.queue["prove"] = [
            dict(outcome="counterexample", derivation="Take zero as a counterexample.", issue="", source_map=[])
        ]
        s = self.run_job("refuted")
        self.assertEqual(self.roles()[-1], "prior_review")
        self.assertEqual(self.requests[-1][1]["claim"]["form"], "counterexample")
        self.assertIn("prior", s["claims"]["T"])
        self.assertIsNone(s["paper"])
        graph.verify_refutation(s)
        self.assertEqual(provenance.plan(s), [])

    def test_unverified_identity_cannot_be_silently_dismissed(self):
        self.check_source(identity="uncertain")
        self.queue["prior_review"].pop()
        s = self.run_job("needs_input")
        self.assertEqual(s["evidence"]["E1"]["status"], "disputed")
        self.assertEqual(s["prior_lookups"][0]["status"], "unverified")
        self.assertIn("未能定位或核实", s["prior_reviews"][-1]["blocked"])
        self.assertNotIn("write", self.roles())

    def test_failed_lookup_can_be_corrected_but_not_repeated_forever(self):
        self.add()
        self.queue["prior_review"] = [
            self.audit(decision="lookup", source="Note", query=f"Missing {i}")
            for i in range(prior_review.MAX_LOOKUPS + 1)
        ]
        s = self.run_job("needs_input")
        self.assertEqual(len(s["prior_lookups"]), prior_review.MAX_LOOKUPS)
        self.assertTrue(all(row["status"] == "missing" for row in s["prior_lookups"]))
        self.assertIn("上限", s["open"][-1]["reason"])
        self.assertNotIn("literature", self.roles())
        self.assertNotIn("write", self.roles())

    def test_a_claim_without_registered_evidence_cannot_get_a_green_citation_check(self):
        def false_green(packet, schema):
            result = review(packet)
            result["checks"]["citations"] = "ok"
            return result

        self.queue["referee"] = [false_green]
        self.queue["paper_review"] = [false_green]
        s = self.run_job()
        self.assertEqual(s["stage"], "compile")
        self.assertEqual(self.roles().count("referee"), 2)
        self.assertEqual(self.roles().count("paper_review"), 3)
        self.assertEqual([f["invalid"] for f in s["failures"]], ["referee", "paper_review"])
        self.assertTrue(all("登记引文" in f["reason"] for f in s["failures"]))
        self.assertEqual(s["paper"]["math"]["audit"]["checks"]["citations"], "none")

    def test_empty_or_invented_attribution_passages_are_rejected(self):
        self.check_source()
        self.queue["write"] = [self.writer(proof=ACK)] * 3

        def audit(passage):
            def answer(packet, schema):
                result = review(packet)
                result["attributions"][0]["passage"] = passage
                return result

            return answer

        self.queue["paper_review"] = [audit(r"\cite{Note}"), audit(r"A completely fabricated explanation \cite{Note}.")]
        s = self.run_job()
        self.assertEqual(s["stage"], "compile")
        self.assertIn("差异说明", s["failures"][0]["reason"])
        self.assertIn("未在本版", s["failures"][1]["reason"])
        self.assertEqual(self.roles().count("write"), 3)
        self.assertEqual(self.roles().count("prove"), 1)
        paper.verify_paper(s)

    def test_review_and_evidence_receipts_are_bound_to_this_proof(self):
        self.check_source()
        s = self.run_job(steps=9)
        self.assertEqual(s["stage"], "write")
        for field in ("audit", "scope", "binding", "proof", "statement", "source", "ledger"):
            modified = deepcopy(s)
            row = modified["prior_reviews"][-1]
            claim = modified["claims"]["T"]
            if field == "audit":
                row["audit"]["credits"][0]["step"] = "elsewhere"
            elif field == "scope":
                row["scope"]["references"] += 1
            elif field == "binding":
                claim["prior"]["binding"] = ""
            elif field == "proof":
                claim["receipt"]["digest"] = "other"
            elif field == "statement":
                claim["statement"] += " A different claim."
            elif field == "source":
                modified["sources"]["Note"]["allow_api"] = False
            else:
                row["audit"]["method_basis"] = "forged opinion"
                claim["prior"]["binding"] = provenance.binding(modified, claim, row)
            with self.subTest(field=field), self.assertRaises(Problem):
                self.store.verify(modified)
        graph.invalidate(s, ["T"])
        self.assertNotIn("prior", s["claims"]["T"])
        with self.assertRaises(Problem):
            provenance.plan(s)

    @staticmethod
    def wording_objection(packet, schema):
        result = review(packet, kind="citation", message="Explain the two equal inputs.")
        result["checks"].update(inference="ok", citations="issue")
        result["findings"][0]["check"] = "citations"
        result["attributions"][0].update(assessment="misleading", reason="Clarify the restricted inputs.")
        return result

    def test_misleading_credit_is_rewritten_without_another_vote_on_the_same_text(self):
        self.check_source()
        draft = self.writer(proof=r"We use the result of \cite{Note}.")
        self.queue["write"] = [draft, draft, self.writer(proof=ACK)]
        self.queue["paper_review"] = [self.wording_objection]
        s = self.run_job(steps=11)
        self.assertEqual(s["stage"], "write")
        self.assertIn(s["paper"]["digest"], s["rejected_layouts"])
        self.assertIn("署引", s["reviews"][-1]["blocked"])
        self.assertIn("Clarify", str(s["paper_feedback"]))
        self.run_job(steps=1)
        self.assertEqual(self.roles().count("paper_review"), 1)
        final = self.run_job()
        self.assertEqual(final["claims"], s["claims"])
        self.assertEqual(final["stage"], "compile")
        self.assertEqual(self.roles().count("prove"), 1)
        self.assertIn(ACK, paper.read_draft(self.store, final)[0])

    def test_substantive_gap_in_addition_to_bad_credit_returns_to_prover(self):
        self.check_source()

        def objection(packet, schema):
            result = self.wording_objection(packet, schema)
            result["checks"]["inference"] = "issue"
            result["findings"].extend(review(packet, kind="gap")["findings"])
            return result

        self.queue["write"] = [self.writer(proof=ACK)]
        self.queue["paper_review"] = [objection]
        s = self.run_job(steps=11)
        self.assertEqual(s["stage"], "prove")
        self.assertNotIn("receipt", s["claims"]["T"])
        self.assertNotIn("prior", s["claims"]["T"])
        self.assertIsNone(s["paper"])

    def test_pre_feature_delivery_is_downloadable_but_cannot_gain_new_approval(self):
        def pages(pdf, preview):
            return [dict(page=1, preview=preview(1, b"page"), sha256=digest(b"page"))]

        self.configure(tools=dict(self.config["tools"], compile=True))
        self.mock("polya.research.paper.compile_article", return_value=(b"pdf", dict(status="success", log="ok")))
        self.mock("polya.research.layout.check_pages", side_effect=pages)
        old = self.run_job("awaiting_acceptance")
        old["engine"] = "legacy"
        old["claims"]["T"].pop("prior")
        old.pop("prior_reviews")
        # Give this disposable fixture the exact historical review format and
        # corresponding ledger entry, including the old vacuous citation check.
        receipt = old["paper"]["math"]
        audit = receipt["audit"]
        audit.pop("attributions")
        audit["checks"]["citations"] = "ok"
        receipt["binding"] = paper.review_binding(old, audit)
        with self.store.db:
            self.store.db.execute(
                "UPDATE calls SET result=?,result_digest=? WHERE id=?", (encode(audit), digest(audit), receipt["call"])
            )
        self.store.checkpoint(old, "old delivery", status="awaiting_acceptance")
        with patch("polya.research.manage.subprocess.run") as tests:
            tests.return_value.returncode = 0
            rev = manage.upgrade(self.store)
        s = self.state()
        self.assertEqual(s["delivery"], old["delivery"])
        self.assertEqual(s["legacy_delivery"], old["delivery"]["digest"])
        self.assertEqual(report.status(self.store)["status"], "awaiting_acceptance")
        bundle = resource(self.store, rev, "delivery", "paper.zip")
        with zipfile.ZipFile(BytesIO(bundle.content)) as archive:
            self.assertEqual(archive.read("main.pdf"), b"pdf")
        with self.assertRaisesRegex(Problem, "缺少文献溯源"):
            manage.accept(self.store, rev)
        manage.sync(self.store, rewrite=True)
        self.assertEqual(self.state()["stage"], "prior_review")
        self.assertNotIn("legacy_delivery", self.state())
        self.assertIsNone(self.state()["delivery"])

    def test_upgrade_retains_draft_bytes_and_math_but_interposes_provenance(self):
        old = self.run_job(steps=7)
        draft = paper.read_draft(self.store, old)
        old["claims"]["T"].pop("prior")
        old.pop("prior_reviews")
        old["engine"] = "previous"
        rev = self.store.checkpoint(old, "legacy", status="paused")
        charged = report.calls(self.store)
        with patch("polya.research.manage.subprocess.run") as tests:
            tests.return_value.returncode = 0
            manage.upgrade(self.store)
        migrated = self.state()
        self.assertEqual(migrated["stage"], "prior_review")
        self.assertEqual(self.store.control()["status"], "paused")
        self.assertEqual(paper.read_draft(self.store, migrated), draft)
        self.assertEqual(self.store.load(rev)[1], old)
        self.assertEqual(migrated["claims"], old["claims"])
        self.assertEqual(report.calls(self.store), charged)
        final = self.run_job(steps=1)
        self.assertEqual(final["stage"], "write")
        self.assertEqual(final["claims"]["T"]["receipt"], old["claims"]["T"]["receipt"])
        self.assertEqual(self.roles()[-1], "prior_review")
