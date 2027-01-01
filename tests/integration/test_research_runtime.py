"""Failure, accounting, concurrency and version boundaries of the headless harness."""

import os
import threading
import zipfile
from collections import Counter
from unittest.mock import patch

from polya.cli import research as cli
from polya.core.errors import Problem
from polya.core.storage import store_json
from polya.manuscript import builds
from polya.research import graph, manage, meter, paper, report, workflow
from polya.research.store import Store, create, version

from tests.fixtures.research import BRIEF, TARGET, USAGE, OfflineCase


def parallel_plan(packet, _):
    return dict(
        route="R",
        notation=[],
        decision="prove",
        reason="Parallel lemmas.",
        claims=[
            dict(TARGET, depends_on=["M", "B"]),
            dict(TARGET, id="M", kind="lemma", depends_on=["L"]),
            dict(TARGET, id="L", kind="lemma"),
            dict(TARGET, id="B", kind="lemma", inputs=[]),
        ],
    )


class Runtime(OfflineCase):
    def test_api_error_and_missing_usage_dont_fall_back_or_leak(self):
        self.queue["literature"] = [
            (429, dict(error=dict(message="secret-synthetic-token"))),
            RuntimeError("secret-synthetic-token"),
            (200, {"status": "incomplete", "usage": USAGE}),
        ]
        for message in ["429", "OpenAI API", "OpenAI API"]:
            self.run_job()
            self.assertIn(message, self.store.control()["reason"])
        self.assertEqual(self.roles(), ["literature"] * 3)
        self.assertEqual(self.state()["stage"], "literature")
        usage = meter.summary(self.store)
        self.assertEqual(usage["calls"], 3)
        self.assertEqual(usage["total_tokens"], 40)
        self.assertEqual(usage["unknown_calls"], 2)
        self.assertGreater(usage["reserved_tokens"], 0)
        for file in self.home.rglob("*"):
            if file.is_file():
                self.assertNotIn(b"secret-synthetic-token", file.read_bytes())
        self.run_job(steps=1)
        self.assertEqual(self.state()["stage"], "explore")
        self.assertEqual(len(report.calls(self.store)), 4)

    def test_all_caps_block_before_request_and_restore_never_rewinds(self):
        for key, value in (("max_tokens", 50), ("max_calls", 0), ("max_usd", "0.0000001")):
            previous = self.config["budget"][key]
            self.config["budget"][key] = value
            self.configure()
            self.run_job()
            self.assertIn(key, self.store.control()["reason"])
            self.post.assert_not_called()
            self.config["budget"][key] = previous
        self.configure(stage_budgets=dict(explore=dict(max_calls=0)), stage_output_tokens=dict(literature=256))
        self.run_job()
        self.assertEqual(self.roles(), ["literature"])
        self.assertEqual(self.requests[0][2]["max_output_tokens"], 256)
        self.assertIn("explore", self.store.control()["reason"])
        self.config["budget"]["max_calls"] = 1
        self.configure(stage_budgets={})
        manage.restore(self.store, 1)
        self.run_job()
        self.assertIn("max_calls", self.store.control()["reason"])
        self.assertEqual(self.roles(), ["literature"])

    def test_missing_credential_no_model_default_and_no_price(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": ""}):
            self.run_job()
            self.assertIn("OPENAI_API_KEY", self.store.control()["reason"])
        with patch.dict(os.environ, {"OPENAI_MODEL": ""}):
            self.configure(model="")
            self.run_job()
            self.assertIn("OPENAI_MODEL", self.store.control()["reason"])
        self.configure(model="authorized-but-unpriced")
        self.run_job()
        self.assertIn("prices_per_million", self.store.control()["reason"])
        self.post.assert_not_called()
        self.assertFalse(report.calls(self.store))

    def test_unknown_cost_retained_across_crash_and_failed_resume(self):
        class HardStop(BaseException):
            pass

        self.queue["literature"] = [HardStop()]
        self.config["budget"]["max_calls"] = 1
        self.configure()
        with self.assertRaises(HardStop):
            workflow.run(self.store)
        self.assertEqual(report.status(self.store)["status"], "interrupted")
        self.assertEqual(report.calls(self.store)[0]["status"], "inflight")
        self.run_job()
        self.assertIn("max_calls", self.store.control()["reason"])
        self.assertEqual(report.calls(self.store)[0]["status"], "interrupted")
        self.assertEqual(meter.summary(self.store)["unknown_calls"], 1)
        self.assertEqual(self.roles(), ["literature"])

    def test_pause_at_request_boundary_and_single_writer(self):
        def on_call(role, packet):
            with Store(self.home) as second:
                self.assertTrue(second.active())
                self.assertEqual(report.status(second)["status"], "running")
                with self.assertRaisesRegex(Problem, "正在运行"):
                    workflow.run(second)
                second.pause()

        self.on_call = on_call
        state = self.run_job()
        self.assertEqual(state["stage"], "explore")
        self.assertEqual(self.roles(), ["literature"])
        self.on_call = None
        self.run_job(steps=1)
        self.assertEqual(self.roles(), ["literature", "explore"])

    def test_interrupted_review_reuses_the_exact_frozen_polish_only(self):
        self.queue["polish_review"] = [(503, {})]
        s = self.run_job()
        self.assertEqual(s["stage"], "polish")
        self.assertEqual(s["paper"]["kind"], "draft")
        self.assertIsNone(s["delivery"])
        self.run_job()
        counts = Counter(self.roles())
        self.assertEqual(counts["polish"], 1)
        self.assertEqual(counts["polish_review"], 2)
        self.assertEqual(counts["paper_review"], 2)

    def test_parallel_requests_do_not_race_last_budget_slot(self):
        self.queue["plan"] = [parallel_plan]
        self.config["budget"]["max_calls"] = 4
        self.configure(concurrency=2)
        s = self.run_job()
        self.assertEqual(s["stage"], "prove")
        self.assertEqual(self.roles().count("prove"), 1)
        self.assertIn("max_calls", self.store.control()["reason"])
        self.config["budget"]["max_calls"] = 80
        self.configure()
        self.run_job()
        counts = Counter(p["claim"]["id"] for r, p, _ in self.requests if r == "prove")
        self.assertEqual(counts, {"L": 1, "M": 1, "B": 1, "T": 1})

    def test_concurrent_proofs_and_transitive_dependent_invalidation(self):
        self.queue["plan"] = [parallel_plan]
        self.configure(concurrency=2)
        barrier = threading.Barrier(2, timeout=4)

        def on_call(role, packet):
            if role == "prove" and packet["claim"]["id"] in {"B", "L"}:
                barrier.wait()

        self.on_call = on_call
        before = self.run_job()
        self.on_call = None
        graph.verify_claims(before)
        store_json(self.home / "brief.json", dict(BRIEF, assumptions={"A": "n is a multiple of four."}))
        self.assertEqual(report.status(self.store)["status"], "conflict")
        manage.sync(self.store)
        s = self.state()
        self.assertIsNone(s["paper"])
        self.assertEqual(
            {k: v["status"] for k, v in s["claims"].items()}, dict(T="pending", L="pending", M="pending", B="reviewed")
        )
        self.assertEqual(before["claims"]["B"]["receipt"], s["claims"]["B"]["receipt"])
        self.run_job()
        self.assertEqual(self.roles().count("referee"), 7)

    def test_no_new_request_if_files_or_settings_change_during_response(self):
        self.on_call = lambda r, p: self.configure(concurrency=2)
        self.run_job()
        self.assertIn("配置", self.store.control()["reason"])
        self.assertEqual(self.state()["stage"], "literature")
        self.on_call = None
        self.run_job()
        self.assertEqual(self.roles().count("literature"), 1)
        s = self.state()
        (self.home / s["paper"]["base"] / "main.tex").write_text("author change")
        self.assertEqual(report.status(self.store)["status"], "conflict")
        self.config["tools"]["compile"] = True
        self.configure()
        self.run_job()
        self.assertIn("版本冲突", self.store.control()["reason"])
        self.assertIsNone(self.state()["delivery"])
        self.assertEqual((self.home / s["paper"]["base"] / "main.tex").read_text(), "author change")

    def test_modified_source_and_nonreplaceable_checkpoint(self):
        self.add()

        def edit_source(role, packet):
            doc = self.state()["sources"]["Note"]
            (self.home / doc["original"]).write_text("external")

        self.on_call = edit_source
        self.run_job()
        self.assertIn("版本冲突", self.store.control()["reason"])
        self.assertFalse(self.state()["evidence"])
        self.assertEqual(self.roles(), ["literature"])
        with self.assertRaises(Problem):
            manage.restore(self.store, self.store.load()[0])
        with self.assertRaises(Problem):
            create(self.home, BRIEF)

    def test_ledger_and_manifest_are_independent_of_git(self):
        self.assertEqual(version(), self.state()["engine"])
        with zipfile.ZipFile(next((self.home / "engines").glob("*.zip"))) as archive:
            self.assertIn("src/polya/research/workflow.py", archive.namelist())
            self.assertNotIn(".env", archive.namelist())
            self.assertFalse(any(p.startswith("tests/") for p in archive.namelist()))
        with patch("polya.research.store.version", return_value="different"):
            self.run_job()
            self.assertIn("引擎版本", self.store.control()["reason"])
        self.post.assert_not_called()

    def test_disallow_unsafe_tex_and_spurious_build_warnings(self):
        for payload in [
            r"\input{/tmp/path}",
            r"^^5cinput secret",
            r"\def\bad{}",
            r"\openout1=x",
            r"\begin{filecontents}{x}",
            r"\csname input\endcsname",
            r"\end{document}",
            r"\write18{touch}",
            r"\usepackage{x}",
            r"\bibliography{fake}",
            r"\ref\bad",
        ]:
            with self.subTest(payload=payload), self.assertRaises(Problem):
                paper.fragment(payload)
        self.assertFalse(builds.build_warning("warning$ -- 0"))
        for msg in (
            "Warning--missing name",
            "Overfull \\hbox",
            "Underfull \\vbox",
            "LaTeX Warning: X",
            "Missing character: Y",
        ):
            self.assertTrue(builds.build_warning(msg))

    def test_probe_synthetic_single_call_also_obeys_separate_caps(self):
        class Args:
            max_usd = "0.00000001"
            max_tokens = 3000

        with self.assertRaisesRegex(Problem, "max_usd"):
            cli.probe(self.store, Args)
        self.post.assert_not_called()
        Args.max_usd = "0.1"
        result = cli.probe(self.store, Args)
        self.assertEqual(result["result"]["status"], "ok")
        self.assertEqual(self.roles(), ["probe"])
        self.assertNotIn(BRIEF["goal"], self.requests[0][2]["input"])
        self.assertEqual(self.state()["stage"], "collect")
        self.assertEqual(meter.summary(self.store)["calls"], 1)

    def test_probe_on_paused_step_does_not_turn_a_blocker_into_an_invalid_reply(self):
        self.run_job(steps=1)
        revision = self.store.load()[0]
        args = type("Probe", (), dict(max_usd="0.05", max_tokens=5000))
        cli.probe(self.store, args)
        with patch.dict(os.environ, OPENAI_API_KEY=""):
            s = self.run_job()
        self.assertIn("OPENAI_API_KEY", self.store.control()["reason"])
        self.assertEqual(self.store.load()[0], revision)
        self.assertEqual((s["retries"], s["failures"]), ({}, []))
        self.assertEqual(self.roles(), ["probe"])

    def test_same_text_in_a_different_input_category_invalidates_dependents(self):
        self.queue["plan"] = [parallel_plan]
        s = self.run_job()
        before = s["claims"]["B"]["receipt"]
        b = s["brief"]
        b["definitions"]["A"] = b["assumptions"].pop("A")
        store_json(self.home / "brief.json", b)
        manage.sync(self.store)
        current = self.state()
        self.assertEqual(current["claims"]["B"]["receipt"], before)
        self.assertEqual(current["stage"], "prove")
        for key in ("L", "M", "T"):
            self.assertEqual(current["claims"][key]["status"], "pending")

    def test_preference_edit_does_not_erase_an_open_problem(self):
        self.queue["prove"] = [dict(outcome="change_goal", derivation="", issue="Scope change.", source_map=[])]
        s = self.run_job("needs_input")
        store_json(self.home / "brief.json", dict(s["brief"], preferences="Different tone."))
        manage.sync(self.store)
        self.assertEqual(self.state()["open"], s["open"])
        self.assertEqual(report.status(self.store)["status"], "needs_input")
        self.assertIn("Scope change", report.status(self.store)["reason"])

    def test_author_amendment_requires_current_revision_and_rechecks_descendants(self):
        self.queue["plan"] = [parallel_plan]
        s = self.run_job()
        rev = self.store.load()[0]
        with self.assertRaisesRegex(Problem, "检查点"):
            manage.amend(self.store, rev - 1, "L", "Changed statement")
        self.assertEqual(self.store.load()[0], rev)
        manage.amend(self.store, rev, "L", "If $n$ is even, then so is $2n$.")
        current = self.state()
        self.assertEqual(current["brief"], s["brief"])
        self.assertEqual(current["claims"]["B"]["receipt"], s["claims"]["B"]["receipt"])
        for key in ("L", "M", "T"):
            self.assertEqual(current["claims"][key]["status"], "pending")
            self.assertNotIn("receipt", current["claims"][key])
        self.assertIsNone(current["delivery"])
        self.assertEqual(self.store.load(rev)[1]["claims"]["L"]["statement"], TARGET["statement"])
        self.run_job()
        self.assertEqual(self.roles().count("referee"), 7)

    def test_detect_changes_to_receipt_evidence_or_review_record(self):
        from copy import deepcopy

        self.add()
        s = self.run_job()
        paper.verify_paper(s)
        for mutate in (
            lambda x: x["claims"]["T"]["receipt"]["audit"]["inspected"][0].update(reason="changed"),
            lambda x: x["claims"]["T"]["candidate"].update(derivation="changed"),
            lambda x: x["evidence"]["E1"].update(quote="changed"),
            lambda x: x["sources"]["Note"].update(title="changed"),
            lambda x: x["paper"]["math"]["audit"]["checks"].update(scope="issue"),
            lambda x: x["paper"]["polishing"]["edits"].clear(),
        ):
            changed = deepcopy(s)
            mutate(changed)
            with self.assertRaises(Problem):
                paper.verify_paper(changed)

    def test_every_active_mathematical_receipt_requires_its_own_successful_call(self):
        self.add()
        state = self.run_job()
        claim = state["claims"]["T"]
        item = state["evidence"]["E1"]
        ledger = {entry["id"]: entry for entry in report.calls(self.store)}
        for role, cid in (
            ("literature", item["reading_call"]),
            ("source_review", item["review_call"]),
            ("prove", claim["proposal_call"]),
            ("referee", claim["receipt"]["call"]),
            ("write", state["paper"]["author_call"]),
            ("paper_review", state["paper"]["math"]["call"]),
        ):
            self.assertEqual(ledger[cid]["role"], role)
            self.assertEqual(len(ledger[cid]["result_digest"]), 64)
        self.assertEqual([ledger[n]["role"] for n in state["paper"]["polishing"]["calls"]], ["polish", "polish_review"])
        with self.store.db:
            self.store.db.execute("UPDATE calls SET result='{}' WHERE id=?", (claim["receipt"]["call"],))
        with self.assertRaisesRegex(Problem, "referee"):
            self.store.verify(state)
        self.assertEqual(report.status(self.store)["status"], "conflict")
        calls = len(self.roles())
        self.run_job()
        self.assertEqual(len(self.roles()), calls)
        self.assertIn("referee", self.store.control()["reason"])

    def test_invalid_parallel_proof_repairs_only_the_failed_sibling(self):
        self.queue["plan"] = [parallel_plan]
        self.configure(concurrency=2)

        def reply(packet, schema):
            response = self.reply("prove", packet, schema)
            if packet["claim"]["id"] == "L":
                response["derivation"] += r" \ref{cl:missing}."
            return response

        self.queue["prove"] = [reply, reply]
        s = self.run_job()
        counts = Counter(p["claim"]["id"] for r, p, _ in self.requests if r == "prove")
        self.assertEqual(counts, dict(B=1, L=2, M=1, T=1))
        self.assertEqual(s["retries"], {"proof.L": 1})
        self.assertEqual(s["stage"], "compile")
        self.assertTrue(all("cl:missing" not in str(p) for r, p, _ in self.requests if r == "referee"))

    def test_increasing_revision_limit_can_resume_from_the_exact_failed_proof(self):
        from tests.fixtures.research import review

        self.configure(max_revisions=0)
        self.queue["referee"] = [lambda p, _: review(p, kind="gap")]
        s = self.run_job("partial")
        self.assertEqual(s["repair"], dict(tag="proof.T", minimum=1, stage="prove"))
        self.assertEqual(workflow.run(self.store, resume=True), "partial")
        self.configure(max_revisions=1)
        self.run_job("partial")
        self.assertEqual(self.roles().count("prove"), 1)
        self.assertEqual(workflow.run(self.store, resume=True), "paused")
        self.assertEqual(self.roles().count("plan"), 1)
        self.assertEqual(self.roles().count("referee"), 2)
        self.assertEqual(self.roles().count("prove"), 2)
        self.assertEqual(self.state()["stage"], "compile")
        self.assertFalse(self.state()["open"])
        self.assertNotIn("repair", self.state())

    def test_missing_tex_package_pauses_instead_of_buying_a_rewrite(self):
        self.config["tools"]["compile"] = True
        self.configure()
        failure = dict(
            status="failed",
            log="LaTeX Error: File 'amsart.cls' not found.",
            errors=[],
            warnings=[],
            source_revision="fixture",
        )
        with patch("polya.research.paper.compile_article", return_value=(None, failure)):
            state = self.run_job()
        self.assertEqual(state["stage"], "compile")
        self.assertIn("宏包", self.store.control()["reason"])
        self.assertIn("amsart.cls", self.store.control()["reason"])
        self.assertEqual(self.roles().count("write"), 1)
        self.assertFalse(state["retries"])
        self.assertFalse(any((self.home / "paper").iterdir()))
        report.export(self.store)
        self.assertIn("amsart", next((self.home / "reports").glob("*/build.log")).read_text())

    def test_unreadable_coordinate_export_retries_locally_without_changing_proofs(self):
        self.config["tools"]["compile"] = True
        self.configure()
        result = dict(status="success", log="Final run", errors=[], warnings=[], source_revision="fixture")
        with (
            patch("polya.research.paper.compile_article", return_value=(b"%PDF-test", result)),
            patch("polya.research.layout.check_pages", side_effect=Problem(503, "无法解析 PDF 文字坐标。")),
        ):
            first = self.run_job()
            self.assertEqual(first["stage"], "compile")
            self.assertIsNone(first["delivery"])
            self.assertIn("坐标", self.store.control()["reason"])
            self.assertEqual(first["build"]["log"], "Final run")
            calls = report.calls(self.store)
            self.assertEqual(workflow.run(self.store, resume=True), "paused")
        self.assertEqual(self.state(), first)
        self.assertEqual(report.calls(self.store), calls)
        self.assertFalse(first["retries"])
        self.assertNotIn("failed_builds", first)
        paper.verify_paper(first)

    def test_same_failed_manuscript_cannot_reenter_review_or_build(self):
        self.config["tools"]["compile"] = True
        self.configure(max_revisions=1)
        self.queue["polish"] = [dict(edits=[])]
        failure = dict(
            status="success", log="Overfull", errors=[], warnings=["Overfull box."], source_revision="fixture"
        )
        with patch("polya.research.paper.compile_article", return_value=(None, failure)) as compiler:
            s = self.run_job("partial")
        self.assertEqual(compiler.call_count, 1)
        self.assertEqual(self.roles().count("write"), 2)
        self.assertEqual(self.roles().count("paper_review"), 1)
        self.assertIn("未修正", s["open"][-1]["reason"])
        self.assertIsNone(s["delivery"])

    def test_narrower_concurrency_after_api_failure_keeps_the_completed_sibling(self):
        self.configure(concurrency=2)
        self.queue["plan"] = [parallel_plan]

        def interrupt_first(role, p):
            if role == "prove" and p["claim"]["id"] == "B":
                raise RuntimeError("temporary API failure")

        self.on_call = interrupt_first
        s = self.run_job()
        self.assertEqual(s["stage"], "prove")
        ledger = [r for r in report.calls(self.store) if r["role"] == "prove"]
        self.assertEqual({r["subject"]: r["status"] for r in ledger}, {"B": "failed", "L": "ok"})
        self.on_call = None
        self.configure(concurrency=1)
        self.run_job()
        self.assertEqual(
            Counter(p["claim"]["id"] for r, p, _ in self.requests if r == "prove"), dict(B=2, L=1, M=1, T=1)
        )
        self.assertEqual(meter.summary(self.store)["unknown_calls"], 1)

    def test_restore_cannot_turn_a_later_rejection_into_a_fresh_vote(self):
        from tests.fixtures.research import review

        self.configure(max_revisions=0)
        self.queue["referee"] = [lambda p, _: review(p, kind="gap")]
        self.run_job("partial")
        rev = next(r["revision"] for r in self.store.history() if r["stage"] == "referee")
        manage.restore(self.store, rev)
        self.assertEqual(self.store.load(rev)[1]["claims"]["T"]["status"], "candidate")
        self.assertEqual(self.state()["claims"]["T"]["status"], "gap")
        self.assertEqual(self.state()["stage"], "prove")
        self.run_job()
        self.assertEqual(
            [r for r in self.roles() if r in {"prove", "referee"}], ["prove", "referee", "prove", "referee"]
        )
