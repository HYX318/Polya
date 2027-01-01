"""Offline vertical slices using the real Responses adapter with only HTTP replaced."""

import json
import shutil
import unittest
from pathlib import Path

from polya.core.errors import Problem
from polya.core.storage import store_json
from polya.research import graph, manage, meter, report, settings
from polya.research.store import Store

from tests.fixtures.polish import rejection
from tests.fixtures.research import (
    BRIEF,
    DRAFT,
    FACT,
    POLISHED,
    TARGET,
    OfflineCase,
    review,
)


class ResearchPipeline(OfflineCase):
    @unittest.skipUnless(
        all(shutil.which(t) for t in ("pdflatex", "latexmk", "bibtex", "pdftotext", "pdftoppm")),
        "TeX and Poppler integration",
    )
    def test_true_adapter_and_real_build_with_source(self):
        self.add(required=True)
        self.config["tools"]["compile"] = True
        self.configure()
        state = self.run_job("awaiting_acceptance")
        self.assertEqual(
            self.roles(),
            [
                "literature",
                "source_review",
                "explore",
                "plan",
                "prove",
                "referee",
                "prior_review",
                "write",
                "paper_review",
                "polish",
                "polish_review",
                "paper_review",
            ],
        )
        self.assertEqual(state["goal_status"], "reviewed")
        self.assertEqual(state["evidence"]["E1"]["status"], "verified")
        self.assertEqual(state["build"]["warnings"], [])
        self.assertEqual(len(state["build"]["pages"]), 1)
        preview = self.home / state["build"]["pages"][0]["preview"]
        self.assertTrue(preview.read_bytes().startswith(b"\x89PNG"))
        dest = self.home / state["delivery"]["base"]
        self.assertTrue((dest / "main.pdf").read_bytes().startswith(b"%PDF-"))
        self.assertIn("Synthetic Note", (dest / "references.bib").read_text())
        self.assertIn(POLISHED, (dest / "main.tex").read_text())
        self.assertIn(r"\cite{Note}", (dest / "main.tex").read_text())
        self.assertEqual(self.requests[-1][1]["manuscript"], (dest / "main.tex").read_text())
        self.assertIn(DRAFT, self.requests[8][1]["manuscript"])
        for role, _packet, body in self.requests:
            reader = role in settings.REVIEWERS
            self.assertEqual(body["model"], "test-reader" if reader else "test-writer")
            self.assertEqual(body["reasoning"], dict(effort="low" if reader else "high"))
            self.assertEqual(body["max_output_tokens"], 8192)
            self.assertFalse(body["store"])
            self.assertTrue(body["text"]["format"]["strict"])
            self.assertFalse({"previous_response_id", "conversation", "tools"}.intersection(body))
            self.assertNotIn("secret-synthetic-token", body["input"])
            if role in {"referee", "paper_review", "source_review", "prior_review"}:
                self.assertNotIn("SENTINEL", body["input"])
                self.assertNotIn("AUTHOR_SELF_EVALUATION", body["input"])
                self.assertIn(FACT["quote"], body["input"])
        usage = meter.summary(self.store)
        self.assertEqual(usage["total_tokens"], 480)
        self.assertEqual(usage["cost_nano"], 1080000)
        self.assertEqual(usage["reasoning_tokens"], 60)
        folder = Path(report.export(self.store))
        self.assertIn("Lemma 1", (folder / "report.md").read_text())
        self.assertIn('"evidence:E1" -> "claim:T"', (folder / "dependencies.dot").read_text())
        self.assertEqual(len(json.loads((folder / "calls.json").read_text())), 12)
        self.run_job("awaiting_acceptance")
        self.assertEqual(len(self.roles()), 12)
        original_preview = preview.read_bytes()
        preview.write_bytes(b"replaced")
        self.assertEqual(report.status(self.store)["status"], "conflict")
        self.assertIsNone(report.status(self.store)["delivery"])
        preview.write_bytes(original_preview)
        self.assertIsNotNone(report.status(self.store)["delivery"])
        (dest / "main.tex").write_text("external")
        self.assertIsNone(report.status(self.store)["delivery"])

    def test_checkpoint_resume_no_subscription_no_unapproved_build(self):
        state = self.run_job(steps=4)
        self.assertEqual(state["stage"], "prove")
        self.assertEqual(state["claims"]["T"]["status"], "pending")
        self.store.db.close()
        self.store = Store(self.home)
        self.addCleanup(self.store.db.close)
        state = self.run_job()
        self.assertEqual(state["stage"], "compile")
        self.assertIn("tools.compile", self.store.control()["reason"])
        self.assertFalse(any((self.home / "paper").iterdir()))
        self.assertEqual(self.roles().count("plan"), 1)
        self.assertEqual(self.roles().count("paper_review"), 2)
        self.assertTrue(state["paper"]["polishing"]["receipt"])
        self.assertEqual(state["paper"]["math"]["digest"], state["paper"]["digest"])
        history = self.store.history()
        draft = next(r for r in history if r["event"] == "write → paper_review")
        difference = report.compare(self.store, draft["revision"], history[-1]["revision"])
        self.assertIn(DRAFT, difference)
        self.assertIn(POLISHED, difference)
        old_usage = meter.summary(self.store)
        manage.restore(self.store, draft["revision"])
        self.assertEqual(self.state()["stage"], "paper_review")
        self.assertEqual(meter.summary(self.store), old_usage)
        self.run_job()
        self.assertEqual(self.roles().count("write"), 1)
        self.assertEqual(self.roles().count("paper_review"), 4)

    def test_gap_specific_repair_clean_context_and_standard_steps(self):
        self.queue["referee"] = [lambda p, _: review(p, kind="gap"), lambda p, _: review(p, kind="standard")]
        state = self.run_job()
        calls = [(r, b["input"]) for r, _, b in self.requests if r in {"referee", "prove"}]
        self.assertEqual([r for r, _ in calls], ["prove", "referee", "prove", "referee"])
        self.assertIn("GAP_SENTINEL", calls[2][1])
        for _, prompt in calls[1::2]:
            for excluded in (
                "GAP_SENTINEL",
                "ROUTE_SENTINEL",
                "AUTHOR_SELF_EVALUATION",
                "COVERAGE_SENTINEL",
                "revisions",
                "receipt",
                "decision",
                "STYLE_SENTINEL",
            ):
                self.assertNotIn(excluded, prompt)
        self.assertEqual(state["claims"]["T"]["status"], "reviewed")
        self.assertEqual(state["retries"], {"proof.T": 1})
        self.assertEqual(state["failures"][0]["affected"], ["T"])
        self.assertEqual(len(state["reviews"]), 4)

    def test_gap_exhaustion_preserves_partial_work_without_paper(self):
        self.queue["referee"] = [lambda p, _: review(p, kind="gap")] * 3
        state = self.run_job("partial")
        self.assertEqual(state["goal_status"], "gap")
        self.assertEqual(state["claims"]["T"]["status"], "gap")
        self.assertIsNone(state["delivery"])
        self.assertIsNone(state["paper"])
        self.assertNotIn("write", self.roles())
        self.assertEqual(self.roles().count("prove"), 3)
        self.assertIn("GAP_SENTINEL", (Path(report.export(self.store)) / "report.md").read_text())
        self.run_job("partial")
        self.assertEqual(self.roles().count("prove"), 3)
        rev = next(r["revision"] for r in self.store.history() if r["stage"] == "referee")
        self.assertIn(DRAFT, self.store.load(rev)[1]["claims"]["T"]["candidate"]["derivation"])

    def test_refuted_only_after_review_or_pause_for_scope_change(self):
        self.queue["prove"] = [dict(outcome="counterexample", derivation="Synthetic witness.", issue="", source_map=[])]
        candidate = self.run_job(steps=5)
        self.assertEqual(candidate["goal_status"], "candidate")
        state = self.run_job("refuted")
        self.assertEqual(state["claims"]["T"]["status"], "refuted")
        self.assertIsNone(state["delivery"])
        self.assertNotIn("write", self.roles())
        manage.restore(self.store, 1)
        self.queue["prove"] = [
            dict(outcome="change_goal", derivation="", issue="Needs extra assumption.", source_map=[])
        ]
        state = self.run_job("needs_input")
        self.assertEqual(state["brief"], BRIEF)
        self.assertEqual(state["open"][-1]["cause"], "change_goal")
        changed = dict(BRIEF, goal="A different goal.")
        store_json(self.home / "brief.json", changed)
        with self.assertRaisesRegex(Problem, "accept-goal-change"):
            manage.sync(self.store)
        manage.sync(self.store, accept_goal=True)
        self.assertEqual(self.state()["brief"]["goal"], changed["goal"])
        self.assertEqual(self.state()["goal_status"], "conjecture")

    def test_no_unaudited_or_cyclic_claim_can_pass(self):
        self.configure(max_revisions=0)
        self.queue["referee"] = [lambda p, _: dict(review(p), inspected=[])]
        s = self.run_job("partial")
        self.assertEqual(s["claims"]["T"]["status"], "candidate")
        self.assertNotIn("write", self.roles())
        with self.assertRaises(Problem):
            graph.verify_claims(s)
        with self.assertRaises(Problem):
            graph.verify_review(
                dict(review(dict(inspect_ids=["T"], source_ids=[]), kind="gap"), decision="clear"), ["T"], []
            )
        with self.assertRaisesRegex(Problem, "循环"):
            graph.order({"T": dict(depends_on=["L"]), "L": dict(depends_on=["T"])})
        manage.restore(self.store, 1)
        self.queue["plan"] = [
            dict(route="R", notation=[], claims=[dict(TARGET, cases=[])], decision="prove", reason="omit zero")
        ]
        s = self.run_job("partial")
        self.assertIn("情形", s["open"][0]["reason"])
        self.assertFalse(s["claims"])

    def test_polish_targeted_revision_and_final_math_rejection(self):
        wrong = "Apparently $2n$ is even."

        def edit(packet, schema):
            item = next(t for t in packet["targets"] if DRAFT in t["text"])
            return dict(edits=[dict(id=item["id"], text=item["text"].replace(DRAFT, wrong))])

        def reject(packet, schema):
            pid = next(t["id"] for t in packet["passages"] if "after" in t)
            return rejection(packet, schema, "It is clear that", "Apparently", "inference", pid)

        self.queue["polish"] = [edit]
        self.queue["polish_review"] = [reject]
        self.queue["paper_review"] = [lambda p, _: review(p), lambda p, _: review(p, kind="error")]
        state = self.run_job()
        self.assertEqual(self.roles().count("prove"), 2)
        self.assertEqual(self.roles().count("referee"), 2)
        self.assertEqual(self.roles().count("write"), 2)
        self.assertEqual(self.roles().count("paper_review"), 4)
        polish_calls = [p for r, p, _ in self.requests if r == "polish"]
        self.assertIn("repair", polish_calls[1])
        for role, packet, body in self.requests:
            if role == "polish_review":
                self.assertNotIn("repair", packet)
            if role == "paper_review":
                self.assertNotIn("GAP_SENTINEL", body["input"])
        self.assertEqual(state["stage"], "compile")
        self.assertEqual(state["failures"][0]["stage"], "paper_review")

    def test_noop_polish_no_second_math_review_for_identical_bytes(self):
        self.queue["polish"] = [dict(edits=[])]
        s = self.run_job()
        self.assertEqual(s["stage"], "compile")
        self.assertEqual(self.roles().count("paper_review"), 1)
        self.assertNotIn("polish_review", self.roles())
        self.assertEqual(s["paper"]["parent"], s["paper"]["digest"])

    def test_replanning_has_a_finite_loop_bound(self):
        self.queue["referee"] = [lambda p, _: review(p, kind="error", decision="rethink")]
        s = self.run_job("partial")
        self.assertEqual(self.roles().count("explore"), 2)
        self.assertEqual(self.roles().count("prove"), 1)
        self.assertIn("重复", s["open"][0]["reason"])
        self.assertNotIn("write", self.roles())

    def test_unverified_sources_cannot_enter_derivation(self):
        self.add()
        self.configure(max_revisions=0)
        self.queue["literature"] = [dict(summary="no evidence", evidence=[dict(FACT, page="pdf:11")])]
        self.queue["plan"] = [
            dict(
                route="R",
                notation=[],
                decision="prove",
                reason="bad",
                claims=[dict(TARGET, uses=[dict(id="E1", mode="direct", bridge="")])],
            )
        ]
        s = self.run_job("partial")
        self.assertEqual(s["evidence"]["E1"]["status"], "rejected")
        self.assertNotIn("source_review", self.roles())
        self.assertNotIn("prove", self.roles())
        self.assertIn("原文", self.store.control()["reason"])

    def test_reviewer_can_dispute_source_and_writer_cannot_resurrect_it(self):
        self.add()
        self.configure(max_revisions=0)
        self.queue["source_review"] = [lambda p, s: dict(self.reply("source_review", p, s), relation="related")]
        self.queue["write"] = [lambda p, s: dict(self.reply("write", p, s), introduction=r"See \cite{Note}.")]
        s = self.run_job("partial")
        self.assertEqual(s["evidence"]["E1"]["status"], "disputed")
        self.assertFalse(s["claims"]["T"]["uses"])
        self.assertIsNone(s["paper"])
        self.assertNotIn("polish", self.roles())

    def test_permission_missing_then_user_adds_file(self):
        self.add(filename=None, url="https://example.org/paper", allow_api=False, required=True)
        state = self.run_job()
        self.assertFalse(self.requests)
        self.assertIn("https://example.org/paper", self.store.control()["reason"])
        self.assertIn("Synthetic Note", self.store.control()["reason"])
        self.add(allow_api=False)
        self.run_job()
        self.assertNotIn("literature", self.roles())
        self.add(replace=True)
        s = self.run_job()
        self.assertEqual(s["stage"], "compile")
        self.assertIn("source_review", self.roles())
        self.assertFalse(self.network.called)
        self.assertFalse(state["sources"]["Note"]["files"])

    def test_only_explicit_local_source_and_no_real_paths_or_hidden_pdfs(self):
        self.add(allow_api=False)
        (self.home / "extra.pdf").write_bytes(b"DO_NOT_SEND")
        self.run_job()
        for _, _, body in self.requests:
            for phrase in ("Synthetic Note", FACT["quote"], "DO_NOT_SEND", str(self.home)):
                self.assertNotIn(phrase, body["input"])
        self.assertFalse(self.network.called)
        self.assertNotIn("source_review", self.roles())

    def test_repeating_a_rejected_proof_does_not_buy_a_second_vote(self):
        same = dict(outcome="proof", derivation="Same calculation.", issue="", source_map=[])
        self.queue["prove"] = [same, dict(same, derivation="  Same\n calculation. ")]
        self.queue["referee"] = [lambda p, _: review(p, kind="gap")]
        s = self.run_job("partial")
        self.assertEqual(self.roles().count("referee"), 1)
        self.assertEqual(self.roles().count("explore"), 2)
        self.assertIn("重复", s["failures"][1]["reason"])
        self.assertIsNone(s["paper"])

    def test_all_cases_and_scope_are_reviewed_even_on_apparent_clear(self):
        self.configure(max_revisions=0)
        self.queue["referee"] = [lambda p, _: dict(review(p), cases=[])]
        s = self.run_job("partial")
        self.assertIn("情形", s["open"][0]["reason"])
        manage.restore(self.store, 1)
        self.queue["paper_review"] = [lambda p, _: dict(review(p), added_hypotheses=["silent extra assumption"])]
        s = self.run_job("partial")
        self.assertIn("未经许可", s["open"][0]["reason"])
        self.assertNotIn("polish", self.roles())
        self.assertIsNone(s["delivery"])

    def test_refutation_in_one_case_keeps_other_cases_open(self):
        cases = {"zero": "Zero", "rational": "Rational", "irrational": "Irrational"}
        store_json(self.home / "brief.json", dict(BRIEF, cases=cases))
        manage.sync(self.store, accept_goal=True)
        self.queue["plan"] = [
            lambda p, schema: dict(self.reply("plan", p, schema), claims=[dict(TARGET, cases=list(cases))])
        ]
        self.queue["prove"] = [
            dict(outcome="counterexample", derivation="Synthetic witness only at zero.", issue="", source_map=[])
        ]
        self.queue["referee"] = [
            lambda p, _: dict(
                review(p),
                cases=[
                    dict(
                        id=k, assessment="covered" if k == "zero" else "outside_counterexample", reason="At zero only."
                    )
                    for k in cases
                ],
            )
        ]
        s = self.run_job("refuted")
        self.assertEqual({row["id"] for row in s["open"] if "id" in row}, {"rational", "irrational"})
        self.assertIn("irrational 仍待判定", (Path(report.export(self.store)) / "report.md").read_text())
        graph.verify_refutation(s)
        s["claims"]["T"]["candidate"]["derivation"] = "different"
        with self.assertRaises(Problem):
            graph.verify_refutation(s)
        self.assertIsNone(s["paper"])

    def test_counterexample_must_reach_at_least_one_case_and_does_not_excuse_a_proof(self):
        case = dict(id="Z", assessment="outside_counterexample", reason="Not considered.")
        response = dict(review(dict(inspect_ids=["T"], source_ids=[])), cases=[case])
        with self.assertRaisesRegex(Problem, "情形"):
            graph.verify_review(response, ["T"], [], ["Z"], counterexample=True)
        response["cases"].append(dict(id="W", assessment="covered", reason="Witness."))
        with self.assertRaisesRegex(Problem, "情形"):
            graph.verify_review(response, ["T"], [], ["Z", "W"])
        self.assertTrue(graph.verify_review(response, ["T"], [], ["Z", "W"], counterexample=True))

    def test_inconsistent_verdict_routes_back_to_author_before_a_new_reader(self):
        self.queue["referee"] = [lambda p, _: dict(review(p, kind="gap"), decision="clear")]
        s = self.run_job()
        attempts = [role for role in self.roles() if role in {"referee", "prove"}]
        self.assertEqual(attempts, ["prove", "referee", "prove", "referee"])
        self.assertIn("blocked", s["reviews"][0])
        self.assertEqual(s["retries"], {"proof.T": 1})
        self.assertEqual(s["goal_status"], "reviewed")
        self.assertIn("GAP_SENTINEL", str(s["failures"][0]["details"]))

    def test_undeclared_proof_dependencies_never_reach_a_reader(self):
        self.configure(max_revisions=0)
        self.queue["prove"] = [dict(outcome="proof", derivation=r"By \ref{cl:unreviewed}.", issue="", source_map=[])]
        s = self.run_job("partial")
        self.assertIn("依赖", s["open"][0]["reason"])
        self.assertNotIn("referee", self.roles())
        self.assertEqual(s["claims"]["T"]["status"], "gap")

    def test_author_locked_statement_reaches_proof_and_polish_as_read_only(self):
        statement = TARGET["statement"]
        store_json(self.home / "brief.json", dict(BRIEF, target_tex=statement))
        with self.assertRaisesRegex(Problem, "accept-goal-change"):
            manage.sync(self.store)
        manage.sync(self.store, accept_goal=True)
        self.queue["plan"] = [
            dict(route="R", decision="prove", claims=[dict(TARGET, statement="Weaker.")], notation=[], reason="test")
        ]

        def drift(p, schema):
            result = self.reply("write", p, schema)
            result["claims"][0]["statement"] = "Other claim."
            return result

        self.queue["write"] = [drift]
        s = self.run_job()
        self.assertEqual(s["stage"], "compile")
        self.assertEqual(self.roles().count("plan"), 2)
        self.assertEqual(self.roles().count("prove"), 1)
        self.assertEqual(self.roles().count("write"), 2)
        self.assertEqual(self.roles().count("paper_review"), 2)
        for role, packet, _ in self.requests:
            if role == "polish":
                self.assertNotIn(statement, "".join(t["text"] for t in packet["targets"]))
                self.assertIn(statement, str(packet["context"]))
            if role == "paper_review":
                self.assertIn(statement, packet["manuscript"])
                self.assertNotIn("Other claim.", packet["manuscript"])
        with self.assertRaisesRegex(Problem, "target_tex"):
            manage.amend(self.store, self.store.load()[0], "T", "Changed.")

    def test_planner_cannot_hide_a_hypothesis_from_the_target_referee(self):
        extra = "Check the endpoint for every input."
        b = dict(BRIEF, assumptions=dict(BRIEF["assumptions"], Hidden=extra))
        store_json(self.home / "brief.json", b)
        manage.sync(self.store)
        self.queue["prove"] = [dict(outcome="counterexample", derivation="Synthetic witness.", issue="", source_map=[])]
        s = self.run_job("refuted")
        self.assertNotIn("Hidden", s["claims"]["T"]["inputs"])
        for role, p, _ in self.requests:
            if role in ("prove", "referee"):
                self.assertEqual(p["problem"]["assumptions"]["Hidden"], extra)
        s["brief"]["assumptions"]["Hidden"] = "changed"
        with self.assertRaises(Problem):
            graph.verify_refutation(s)
