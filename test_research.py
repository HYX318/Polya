"""Offline vertical slices using the real Responses adapter with only HTTP replaced."""
from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from test_polish_review import SKILL, accepted_review, rejection
from workspace import Problem, store_json
from research import contracts, graph, manage, meter, report, settings, workflow
from research.store import Store, create

TEXT = "Synthetic Note\nA. Example, 2020, version 1\n\fLemma 1. The sum of two even integers is even.\n"
FACT = dict(page="text:2", locator="Lemma 1", quote="The sum of two even integers is even.",
            hypotheses="even integer inputs", conclusion="even sum", proof_steps="factor out two",
            mapping="apply to the same input twice", relation="direct")
BRIEF = dict(settings.brief("Parity", "Check whether doubling an even integer preserves parity.",
                            constraints=["Use the integer convention."]),
             assumptions={"A": "The integer n is even."}, cases={"Z": "Include zero."},
             preferences="STYLE_SENTINEL")
TARGET = dict(id="T", kind="target", statement="If $n$ is even, then $2n$ is even.",
              purpose="AUTHOR_SELF_EVALUATION", inputs=["A"], depends_on=[], uses=[], cases=["Z"])
RULES = dict(skill=SKILL, preferences="STYLE_SENTINEL")
DRAFT = "It is clear that $2n$ is even."
POLISHED = "Thus $2n$ is even."
PROOF = "By the definition of parity, " + DRAFT
USAGE = dict(input_tokens=30, output_tokens=10, total_tokens=40, input_tokens_details={"cached_tokens": 10},
             output_tokens_details={"reasoning_tokens": 5})


def config():
    rates = dict(input="2", cached_input="1", output="4")
    data = settings.default_settings()
    # The original end-to-end fixtures exercise the opt-in exhaustive pipeline.
    data.update(literature_mode="exhaustive", model="test-writer", review_model="test-reader", reasoning_effort="high",
                review_reasoning_effort="low", budget=dict(max_calls=80, max_tokens=1000000, max_usd="5"),
                prices_per_million={"test-writer": rates, "test-reader": rates})
    return data


def review(packet, *, kind=None, decision="revise", message="GAP_SENTINEL", key=None):
    result = dict(checks={k: "ok" for k in contracts.CHECKS}, decision="clear", findings=[],
                  cases=[dict(id=k, assessment="covered", reason="Check the zero input.")
                         for k in packet.get("case_ids", [])], added_hypotheses=[],
                  inspected=[dict(id=k, reason="Factor out two.") for k in packet["inspect_ids"]],
                  sources=[dict(id=k, reason="Matched the source.") for k in packet["source_ids"]])
    if packet.get("part") in {"body", "article"}:
        result["presentation"] = dict(headings="Grouping follows the integer argument.",
                                      notation="The integer is fixed before the result.",
                                      statements="The parity assumption is explicit.",
                                      proofs="The multiple of two is displayed.", issues=[])
    if kind:
        if kind in graph.CRITICAL:
            result["checks"]["inference"] = "issue"
            result["decision"] = decision
        result["findings"].append(dict(id=key or packet["inspect_ids"][0], check="inference", kind=kind,
                                       location="first equality", reason=message, repair="Explain the equality."))
    return result


class OfflineCase(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.home = self.base / "synthetic"
        self.source_file = self.base / "note.txt"
        self.source_file.write_text(TEXT)
        self.config = config()
        self.create()
        self.requests = []
        self.queue = {}
        self.patched = []
        self.on_call = None
        self.patch_env = patch.dict(os.environ, dict(OPENAI_API_KEY="secret-synthetic-token",
                                                     POLYA_PROVIDER="codex"))
        self.patch_env.start()
        self.addCleanup(self.patch_env.stop)
        self.post = self.mock("openai_api._post", side_effect=self.transport)
        self.codex = self.mock("providers.executable_call", side_effect=AssertionError("subscription used"))
        self.network = self.mock("research.sources.fetch", side_effect=AssertionError("unexpected web search"))
        self.mock("research.workflow.writing_rules", return_value=RULES)

    def mock(self, target, **kwargs):
        p = patch(target, **kwargs)
        self.addCleanup(p.stop)
        return p.start()

    def create(self):
        create(self.home, deepcopy(BRIEF), self.config)
        self.store = Store(self.home)
        self.addCleanup(self.store.db.close)

    def configure(self, **overrides):
        self.config.update(overrides)
        store_json(self.home / "config.json", self.config)

    def add(self, **kwargs):
        values = dict(title="Synthetic Note", authors="A. Example", year="2020", version_name="v1",
                      filename=self.source_file, allow_api=True)
        manage.add_source(self.store, "Note", **dict(values, **kwargs))

    def state(self):
        return self.store.load()[1]

    def roles(self):
        return [role for role, packet, body in self.requests]

    def run_job(self, expected="paused", steps=None):
        outcome = workflow.run(self.store, steps)
        self.assertEqual(outcome, expected, (report.status(self.store), self.state()["failures"]))
        self.codex.assert_not_called()
        return self.state()

    def transport(self, key, body, cancelled, timeout):
        spec = body["text"]["format"]
        role = spec["name"]
        packet = json.loads(body["input"].splitlines()[-1]) if role != "probe" else {}
        self.requests.append((role, packet, body))
        if self.on_call:
            self.on_call(role, packet)
        if self.queue.get(role):
            value = self.queue[role].pop(0)
            if isinstance(value, BaseException):
                raise value
            if isinstance(value, tuple):
                return value
            result = value(packet, spec["schema"]) if callable(value) else value
        else:
            result = self.reply(role, packet, spec["schema"])
        item = dict(type="message", role="assistant", content=[dict(type="output_text", text=json.dumps(result))])
        return 200, dict(status="completed", id=f"resp_{len(self.requests)}", model=body["model"] + "-snapshot",
                         output=[item], usage=USAGE)

    def reply(self, role, packet, schema):
        if role == "catalogue":
            return dict(summary="metadata only", selected=list(packet["catalogue"]))
        if role == "literature":
            return dict(summary="COVERAGE_SENTINEL", evidence=[FACT] if packet["pages"] else [])
        if role == "source_review":
            return dict(identity="match", relation="direct", reason="SOURCE_VERDICT_SENTINEL",
                        **{k: FACT[k] for k in ("hypotheses", "conclusion", "proof_steps", "mapping")})
        if role == "explore":
            return dict(special_cases=["zero"], counterexamples=[], decision="plan", reason="test", requests=[],
                        routes=[dict(id="R", status="viable", approach="ROUTE_SENTINEL", obstacle="none")])
        if role == "plan":
            uses = [dict(id=e["id"], mode=e["relation"], bridge="") for e in packet["evidence"]]
            result = dict(route="R", notation=[], claims=[dict(TARGET, uses=uses)], decision="prove", reason="simple")
            if "intent" in schema["properties"]:
                result.update(requests=[], query="", intent="none")
            return result
        if role == "prove":
            uses = packet["claim"]["uses"]
            citation = packet["evidence"][0]["source"]["id"] if uses else ""
            proof = (r"By Lemma 1 of \cite{" + citation + r"}, $n+n$ is even. "
                     if uses else r"We have $2n=2\cdot n$. ") + DRAFT
            if packet["revisions"]:
                proof = ("The definition applies with $k=n$. " if len(packet["revisions"]) == 1
                         else "Here $n$ is an integer and $2n$ is twice this integer. ") + proof
            if packet["claim"]["depends_on"]:
                proof += " See " + " and ".join(r"\ref{cl:" + k + "}" for k in packet["claim"]["depends_on"]) + "."
            return dict(outcome="proof", derivation=proof, issue="", source_map=[
                dict(id=u["id"], source_item="Lemma 1", role="parity", present="two copies",
                     status="available verbatim") for u in uses])
        if role in {"paper_review", "referee"}:
            return review(packet)
        if role == "write":
            if packet.get("part") == "front":
                return dict(abstract="Doubling preserves parity for even integers.",
                            introduction="We consider even integers.")
            if packet.get("part") == "body":
                lemmas = [c["id"] for c in packet["claims"] if c["kind"] == "lemma"]
                return dict(title="A synthetic parity test", setting="Let $n$ be an integer.",
                            preliminaries=[], sections=[dict(title="Preliminary results", lead="", lemmas=lemmas)]
                            if lemmas else [], discussion="",
                            claims=[dict(id=c["id"], statement=c["statement"], proof=c["derivation"])
                                    for c in packet["claims"]])
            return dict(title="A synthetic parity test", abstract="Doubling preserves parity for even integers.",
                        introduction="We consider even integers.", setting="Let $n$ be an integer.",
                        claims=[dict(id=c["id"], statement=c["statement"], proof=c["derivation"])
                                for c in packet["claims"]], discussion="")
        if role == "polish":
            return dict(edits=[dict(id=t["id"], text=t["text"].replace(DRAFT, POLISHED))
                               for t in packet["targets"] if DRAFT in t["text"]])
        if role == "polish_review":
            return accepted_review(packet, schema)
        if role == "probe":
            return {"status": "ok"}
        self.fail("Unknown role " + role)


class ResearchPipeline(OfflineCase):
    @unittest.skipUnless(all(shutil.which(t) for t in ("pdflatex", "latexmk", "bibtex", "pdftotext",
                                                       "pdftoppm")), "TeX and Poppler integration")
    def test_true_adapter_and_real_build_with_source(self):
        self.add(required=True)
        self.config["tools"]["compile"] = True
        self.configure()
        state = self.run_job("awaiting_acceptance")
        self.assertEqual(self.roles(), ["literature", "source_review", "explore", "plan", "prove",
                                      "referee", "write", "paper_review", "polish", "polish_review", "paper_review"])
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
        self.assertIn(DRAFT, self.requests[7][1]["manuscript"])
        for role, packet, body in self.requests:
            reader = role in settings.REVIEWERS
            self.assertEqual(body["model"], "test-reader" if reader else "test-writer")
            self.assertEqual(body["reasoning"], dict(effort="low" if reader else "high"))
            self.assertEqual(body["max_output_tokens"], 8192)
            self.assertFalse(body["store"])
            self.assertTrue(body["text"]["format"]["strict"])
            self.assertFalse({"previous_response_id", "conversation", "tools"}.intersection(body))
            self.assertNotIn("secret-synthetic-token", body["input"])
            if role in {"referee", "paper_review", "source_review"}:
                self.assertNotIn("SENTINEL", body["input"])
                self.assertNotIn("AUTHOR_SELF_EVALUATION", body["input"])
                self.assertIn(FACT["quote"], body["input"])
        usage = meter.summary(self.store)
        self.assertEqual(usage["total_tokens"], 440)
        self.assertEqual(usage["cost_nano"], 990000)
        self.assertEqual(usage["reasoning_tokens"], 55)
        folder = Path(report.export(self.store))
        self.assertIn("Lemma 1", (folder / "report.md").read_text())
        self.assertIn('"evidence:E1" -> "claim:T"', (folder / "dependencies.dot").read_text())
        self.assertEqual(len(json.loads((folder / "calls.json").read_text())), 11)
        self.run_job("awaiting_acceptance")
        self.assertEqual(len(self.roles()), 11)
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
            for excluded in ("GAP_SENTINEL", "ROUTE_SENTINEL", "AUTHOR_SELF_EVALUATION",
                             "COVERAGE_SENTINEL", "revisions", "receipt", "decision", "STYLE_SENTINEL"):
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
        self.queue["prove"] = [dict(outcome="counterexample", derivation="Synthetic witness.",
                                   issue="", source_map=[])]
        candidate = self.run_job(steps=5)
        self.assertEqual(candidate["goal_status"], "candidate")
        state = self.run_job("refuted")
        self.assertEqual(state["claims"]["T"]["status"], "refuted")
        self.assertIsNone(state["delivery"])
        self.assertNotIn("write", self.roles())
        manage.restore(self.store, 1)
        self.queue["prove"] = [dict(outcome="change_goal", derivation="", issue="Needs extra assumption.",
                                   source_map=[])]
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
            graph.verify_review(dict(review(dict(inspect_ids=["T"], source_ids=[]), kind="gap"),
                                     decision="clear"), ["T"], [])
        with self.assertRaisesRegex(Problem, "循环"):
            graph.order({"T": dict(depends_on=["L"]), "L": dict(depends_on=["T"])})
        manage.restore(self.store, 1)
        self.queue["plan"] = [dict(route="R", notation=[], claims=[dict(TARGET, cases=[])],
                                  decision="prove", reason="omit zero")]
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
        self.queue["plan"] = [dict(route="R", notation=[], decision="prove", reason="bad",
                                  claims=[dict(TARGET, uses=[dict(id="E1", mode="direct", bridge="")])])]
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
        self.queue["plan"] = [lambda p, schema: dict(
            self.reply("plan", p, schema), claims=[dict(TARGET, cases=list(cases))])]
        self.queue["prove"] = [dict(outcome="counterexample", derivation="Synthetic witness only at zero.",
                                    issue="", source_map=[])]
        self.queue["referee"] = [lambda p, _: dict(review(p), cases=[
            dict(id=k, assessment="covered" if k == "zero" else "outside_counterexample", reason="At zero only.")
            for k in cases])]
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
        self.queue["prove"] = [dict(outcome="proof", derivation=r"By \ref{cl:unreviewed}.",
                                    issue="", source_map=[])]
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
        self.queue["plan"] = [dict(route="R", decision="prove", claims=[dict(TARGET, statement="Weaker.")],
                                   notation=[], reason="test")]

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
        self.queue["prove"] = [dict(outcome="counterexample", derivation="Synthetic witness.",
                                    issue="", source_map=[])]
        s = self.run_job("refuted")
        self.assertNotIn("Hidden", s["claims"]["T"]["inputs"])
        for role, p, _ in self.requests:
            if role in ("prove", "referee"):
                self.assertEqual(p["problem"]["assumptions"]["Hidden"], extra)
        s["brief"]["assumptions"]["Hidden"] = "changed"
        with self.assertRaises(Problem):
            graph.verify_refutation(s)

