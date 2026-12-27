"""Offline reproduction of a bulk source-review backlog and the question-first alternative."""
import shutil
import subprocess
import unittest
from unittest.mock import patch

from research import demand, graph, lookup, manage, meter, report, sources, web
from test_research import BRIEF, FACT, OfflineCase, TARGET, TEXT
from test_research_local_bib import reading
from workspace import Problem


def focus(source="", query="Lemma 1", intent="citation"):
    return dict(question="Does doubling preserve parity for even inputs?", obstacle="The zero case.",
                routes=[dict(id="R", status="viable", approach="Factor out two.", obstacle="Check zero.")],
                decision="lookup" if source else "plan", reason="FOCUS_REASON",
                requests=[source] if source else [], query=query if source else "",
                intent=intent if source else "none", special_cases=["zero"], counterexamples=[])


def propose(*ids):
    uses = [dict(id=key, mode="direct", bridge="") for key in ids]
    return dict(route="R", notation=[], claims=[dict(TARGET, uses=uses)], decision="prove", reason="PLAN_REASON",
                requests=[], query="", intent="none")


class OnDemand(OfflineCase):
    def setUp(self):
        super().setUp()
        self.configure(literature_mode="on_demand")

    def reply(self, role, packet, schema):
        return focus() if role == "explore" else super().reply(role, packet, schema)

    def model(self):
        path = self.base / "template.tex"
        path.write_text("LOCAL_SECRET\n" * 500 + "\\section{Setting}\n\\subsection{Equation}\n"
                        "\\label{subsec:equation}\nMODEL_ONLY\n" + "x" * 4000 + "\nEND_SECRET\n")
        manage.add_source(self.store, "Template", filename=path, allow_api=True, purpose="model")
        return path

    def test_problem_first_even_with_many_documents_and_no_bibliography(self):
        self.model()
        self.add(required=True)
        self.add_unavailable()
        s = self.run_job(steps=3)
        self.assertEqual(self.roles(), ["explore", "plan"])
        self.assertEqual(s["stage"], "prove")
        self.assertEqual(s["literature"], [])
        self.assertEqual(s["evidence"], {})
        packet = self.requests[0][1]
        self.assertEqual(packet["problem"]["goal"], BRIEF["goal"])
        self.assertEqual(packet["problem"]["cases"], BRIEF["cases"])
        self.assertEqual(packet["catalogue"]["Template"]["purpose"], "model")
        self.assertNotIn("Hidden", packet["catalogue"])
        for hidden in ("MODEL_ONLY", "LOCAL_SECRET", "template.tex", FACT["quote"], "DO_NOT_SHARE"):
            self.assertNotIn(hidden, str(self.requests))
        self.assertIn("3 步", self.store.control()["reason"])
        self.assertIn("prove", self.store.control()["reason"])

    def add_unavailable(self):
        hidden = self.base / "secret.txt"
        hidden.write_text("DO_NOT_SHARE")
        manage.add_source(self.store, "Hidden", title="DO_NOT_SHARE", filename=hidden)

    def test_legacy_backlog_is_not_a_queue_or_prompt(self):
        self.configure(literature_mode="exhaustive")
        self.add()
        self.run_job(steps=2)
        old = self.state()
        self.assertEqual(self.roles(), ["literature"])
        old["engine"] = "legacy"
        old["stage"] = "source_review"
        old["evidence"].update({f"E{i}": dict(old["evidence"]["E1"], id=f"E{i}") for i in range(2, 249)})
        old["evidence"]["E10"].update(status="rejected", reason="verbatim mismatch")
        before = report.calls(self.store)
        rev = self.store.checkpoint(old, "bulk review", status="paused")
        self.config.pop("literature_mode")
        self.configure()
        config_bytes = (self.home / "config.json").read_bytes()
        with patch("research.manage.subprocess.run", return_value=subprocess.CompletedProcess([], 0)):
            manage.upgrade(self.store)
        s = self.state()
        self.assertEqual(self.store.load(rev)[1], old)
        self.assertEqual((self.store.control()["status"], s["stage"]), ("paused", "explore"))
        self.assertEqual(report.calls(self.store), before)
        self.assertEqual((self.home / "config.json").read_bytes(), config_bytes)
        self.assertEqual(s["evidence"], old["evidence"])
        self.assertEqual(s["literature"], old["literature"])
        s = self.run_job(steps=1)
        self.assertEqual(self.roles(), ["literature", "explore"])
        packet = self.requests[-1][1]
        self.assertEqual(packet["leads"], [])
        self.assertEqual(packet["verified_evidence"], [])
        self.assertNotIn(FACT["quote"], str(packet))
        self.assertNotIn("COVERAGE_SENTINEL", str(packet))
        self.assertEqual(s["evidence"], old["evidence"])

    def test_missing_section_gives_only_heading_hints_then_bounded_background(self):
        path = self.model()
        original = path.read_bytes()
        self.queue["explore"] = [focus("Template", "section 6.2", "context"),
                                 focus("Template", "Equation", "context")]
        state = self.run_job(steps=3)
        self.assertEqual(self.roles(), ["explore"])
        self.assertEqual(state["inquiries"][0]["status"], "missing")
        self.assertEqual(state["inquiries"][0]["chars"], 0)
        state = self.run_job(steps=2)
        self.assertEqual(self.roles(), ["explore", "explore"])
        packet = self.requests[1][1]
        self.assertIn("subsec:equation", str(packet["heading_hints"]))
        self.assertNotIn("MODEL_ONLY", str(packet))
        self.assertEqual(state["inquiries"][1]["chars"], lookup.MAX_CHARS)
        self.assertNotIn("MODEL_ONLY", str(state["inquiries"]))
        state = self.run_job(steps=4)
        self.assertEqual(self.roles()[2:], ["explore", "plan", "prove", "referee"])
        context = self.requests[2][1]["problem"]["model_context"]
        self.assertIn("MODEL_ONLY", str(context))
        self.assertNotIn("END_SECRET", str(self.requests))
        self.assertNotIn("LOCAL_SECRET", str(self.requests))
        self.assertNotIn("FOCUS_REASON", str(self.requests[-1][1]))
        self.assertEqual(state["evidence"], {})
        self.assertEqual(state["literature"], [])
        self.assertEqual(path.read_bytes(), original)
        markdown = report.markdown(state, report.status(self.store))
        self.assertIn("只查模型与定义", markdown)
        self.assertIn(focus()["question"], markdown)
        self.assertIn("section 6.2", markdown)
        self.assertIn("3200 字符", markdown)

    def test_model_is_never_citable_even_in_compatibility_mode(self):
        self.model()
        self.queue["explore"] = [focus("Template")]
        s = self.run_job(steps=2)
        self.assertEqual(s["stage"], "explore")
        self.assertNotIn("inquiries", s)
        self.assertIn("模型资料", s["failures"][-1]["reason"])
        self.configure(literature_mode="exhaustive")
        s.update(stage="collect")
        self.store.checkpoint(s, "legacy")
        self.run_job(steps=2)
        self.assertEqual(self.requests[-1][1]["pages"], {})
        self.assertNotIn("MODEL_ONLY", str(self.requests))

    def test_permission_and_repeated_lookup_guards(self):
        self.add_unavailable()
        self.add()
        self.queue["explore"] = [focus("Hidden"), focus("Note", "Lemma 89", "context"),
                                 focus("Note", "lemma   89", "context")]
        s = self.run_job("partial")
        self.assertEqual(self.roles(), ["explore", "explore", "explore"])
        self.assertNotIn("DO_NOT_SHARE", str(self.requests))
        self.assertEqual(len(s["inquiries"]), 1)
        self.assertEqual(s["inquiries"][0]["status"], "missing")
        self.assertIn("重复", s["open"][-1]["reason"])

    def test_only_selected_candidate_reviewed_across_resume(self):
        self.add()
        self.queue["explore"] = [focus("Note")]
        self.queue["literature"] = [dict(summary="READING_OPINION", evidence=[FACT, dict(FACT, mapping="SECOND")])]
        self.queue["plan"] = [propose("E2")]
        s = self.run_job(steps=5)
        self.assertEqual(self.roles(), ["explore", "literature", "explore", "plan"])
        self.assertEqual(s["review_queue"], ["E2"])
        self.assertEqual(s["claims"], {})
        self.assertEqual(s["stage"], "source_review")
        self.assertEqual(self.requests[-1][1]["evidence"], [])
        self.assertEqual([x["id"] for x in self.requests[-1][1]["leads"]], ["E1", "E2"])
        with self.assertRaises(Problem):
            graph.plan(s, propose("E2"))
        s = self.run_job(steps=1)
        self.assertEqual(s["stage"], "prove")
        self.assertNotIn("pending_plan", s)
        self.assertEqual(s["evidence"]["E1"]["status"], "unverified")
        self.assertEqual(s["evidence"]["E2"]["status"], "verified")
        reviewer = self.requests[-1][1]
        self.assertEqual(reviewer["evidence"]["id"], "E2")
        for private in ("PLAN_REASON", "FOCUS_REASON", "READING_OPINION", "SECOND"):
            self.assertNotIn(private, str(reviewer))
        s = self.run_job(steps=2)
        self.assertEqual(self.roles()[-3:], ["source_review", "prove", "referee"])
        self.assertEqual(s["claims"]["T"]["status"], "reviewed")
        self.assertEqual(self.roles().count("source_review"), 1)
        s["sources"]["Note"]["purpose"] = "model"
        with self.assertRaises(Problem):
            graph.usable(s, "E2")

    def test_unused_leads_never_trigger_source_review(self):
        self.add()
        self.queue["explore"] = [focus("Note")]
        s = self.run_job(steps=5)
        self.assertEqual(s["stage"], "prove")
        self.assertEqual(s["evidence"]["E1"]["status"], "unverified")
        self.assertNotIn("source_review", self.roles())

    def test_rejected_passage_cannot_be_selected_and_diagnostic_uses_original_slice(self):
        self.add()
        self.queue["explore"] = [focus("Note")]
        self.queue["literature"] = [dict(summary="unused", evidence=[dict(FACT, quote=FACT["quote"] + "!")])]
        self.queue["plan"] = [propose("E1")]
        s = self.run_job(steps=5)
        self.assertEqual(s["stage"], "plan")
        self.assertIn("引用必须来自", s["failures"][-1]["reason"])
        self.assertEqual(s["evidence"]["E1"]["status"], "rejected")
        doc = s["sources"]["Note"]
        diag = web.location_diagnostic(self.store, doc, sources.local_pages(self.store, doc),
                                       s["evidence"]["E1"], s["literature"])
        self.assertFalse(diag["matched"])
        self.assertEqual(s["claims"], {})

    def test_dispute_discards_plan_and_returns_to_exploration(self):
        self.add()
        self.queue["explore"] = [focus("Note")]
        self.queue["plan"] = [propose("E1")]
        self.queue["source_review"] = [dict(self.reply("source_review", {}, None), identity="uncertain")]
        s = self.run_job(steps=6)
        self.assertEqual(s["stage"], "explore")
        self.assertNotIn("pending_plan", s)
        self.assertEqual(s["claims"], {})
        self.assertEqual(s["evidence"]["E1"]["status"], "disputed")
        self.assertEqual(self.run_job(steps=2)["stage"], "prove")
        self.assertEqual(self.requests[-1][1]["leads"], [])

    def test_reuse_existing_local_match_without_bulk_review(self):
        self.configure(literature_mode="exhaustive")
        self.add()
        self.run_job(steps=3)
        self.configure(literature_mode="on_demand")
        self.queue["explore"] = [focus("Note")]
        self.queue["plan"] = [propose("E1")]
        s = self.run_job(steps=6)
        self.assertEqual(s["stage"], "prove")
        self.assertEqual(self.roles(), ["literature", "explore", "explore", "plan", "source_review"])
        self.assertEqual(s["inquiries"][0]["ids"], ["E1"])

    def test_budget_block_on_targeted_read_preserves_pending_request(self):
        self.add()
        self.queue["explore"] = [focus("Note")]
        self.configure(stage_budgets={"literature": {"max_calls": 0}})
        s = self.run_job()
        self.assertEqual(s["stage"], "lookup")
        self.assertEqual(s["inquiries"][0]["status"], "pending")
        self.assertEqual(self.roles(), ["explore"])
        self.assertIn("预算不足", self.store.control()["reason"])
        self.configure(stage_budgets={})
        s = self.run_job(steps=1)
        self.assertEqual(self.roles(), ["explore", "literature"])
        self.assertEqual(s["inquiries"][0]["status"], "found")
        self.assertEqual(meter.summary(self.store)["calls"], 2)

    def test_unregistered_or_private_source_request_pauses_without_paid_retries(self):
        self.add_unavailable()
        self.queue["explore"] = [dict(focus(), decision="need_source", requests=[])]
        self.run_job("needs_input")
        self.assertEqual(self.roles(), ["explore"])
        self.assertNotIn("DO_NOT_SHARE", str(self.requests))
        self.assertIn("授权", self.store.control()["reason"])

    def test_nearby_but_different_legacy_result_does_not_mask_requested_theorem(self):
        self.source_file.write_text(TEXT + "Lemma 2. The sum of four even integers is even.\n")
        self.add()
        self.configure(literature_mode="exhaustive")
        self.run_job(steps=3)
        self.configure(literature_mode="on_demand")
        other = dict(FACT, locator="Lemma 2", quote="The sum of four even integers is even.")
        self.queue["explore"] = [focus("Note", "Lemma 2")]
        self.queue["literature"] = [dict(summary="B", evidence=[other])]
        s = self.run_job(steps=4)
        self.assertEqual(s["inquiries"][0]["ids"], ["E2"])
        self.assertEqual([e["id"] for e in self.requests[-1][1]["leads"]], ["E2"])
        self.assertEqual(self.roles().count("literature"), 2)

    def test_rephrasing_the_query_does_not_reopen_disputed_use(self):
        self.add()
        self.queue["explore"] = [focus("Note"), focus("Note", "even integers")]
        self.queue["plan"] = [propose("E1")]
        self.queue["source_review"] = [dict(self.reply("source_review", {}, None), identity="uncertain")]
        s = self.run_job(steps=10)
        self.assertEqual(list(s["evidence"]), ["E1"])
        self.assertEqual(s["evidence"]["E1"]["status"], "disputed")
        self.assertEqual(self.roles().count("source_review"), 1)
        self.assertEqual(self.requests[-1][1]["leads"], [])

    def test_first_use_of_local_file_only_proposes_metadata_until_selected_review(self):
        manage.add_source(self.store, "Note", filename=self.source_file, allow_api=True)
        self.queue["explore"] = [focus("Note")]
        self.queue["literature"] = [reading()]
        self.queue["plan"] = [propose("E1")]
        s = self.run_job(steps=5)
        self.assertFalse(s["sources"]["Note"]["title"])
        self.assertEqual(s["literature"][0]["source"], "Note")
        self.assertEqual(s["stage"], "source_review")
        s = self.run_job(steps=1)
        self.assertEqual(s["sources"]["Note"]["title"], "Synthetic Note")
        self.assertEqual(graph.usable(s, "E1")["status"], "verified")
        del s["sources"]["Note"]["metadata_receipt"]
        s["sources"]["Note"]["filename"] = "sample.tex"
        s["brief"]["goal"] = "Use the model in sample.tex"
        with self.assertRaises(Problem):
            graph.usable(s, "E1")

    def test_switch_to_model_preserves_history_and_cannot_be_undone_by_restore(self):
        self.add()
        self.queue["explore"] = [focus("Note")]
        s = self.run_job(steps=3)
        rev = self.store.load()[0]
        before = report.calls(self.store)
        manage.add_source(self.store, "Note", replace=True, allow_api=True, purpose="model")
        new = self.state()
        self.assertEqual(new["sources"]["Note"]["purpose"], "model")
        self.assertEqual(new["evidence"], s["evidence"])
        self.assertEqual(new["literature"], s["literature"])
        self.assertEqual(report.calls(self.store), before)
        self.assertNotIn("inquiries", new)
        # Saving the already effective setting must not discard the retained history.
        manage.add_source(self.store, "Note", replace=True, allow_api=True, purpose="model")
        self.assertEqual(self.state(), new)
        with self.assertRaises(Problem):
            manage.restore(self.store, rev)

    def test_pending_plan_is_bound_to_call_before_any_review(self):
        self.add()
        self.queue["explore"] = [focus("Note")]
        self.queue["plan"] = [propose("E1")]
        s = self.run_job(steps=5)
        s["pending_plan"]["result"]["claims"][0]["statement"] = "Not what the planner proposed."
        self.store.checkpoint(s, "modified pending proposal")
        self.run_job()
        self.assertIn("调用记录", self.store.control()["reason"])
        self.assertNotIn("source_review", self.roles())

    def test_distinct_lookup_limit_is_not_reset_by_resume(self):
        self.model()
        self.queue["explore"] = [focus("Template", f"Missing {i}", "context")
                                 for i in range(demand.MAX_REQUESTS + 1)]
        self.run_job(steps=4)
        s = self.run_job("partial")
        self.assertEqual(len(s["inquiries"]), demand.MAX_REQUESTS)
        self.assertEqual(set(self.roles()), {"explore"})
        self.assertIn("上限", self.store.control()["reason"])

    def test_proof_can_request_an_additional_source_without_restarting_the_scan(self):
        self.add()
        self.queue["prove"] = [dict(outcome="need_source", issue="Check Lemma 1", derivation="", source_map=[])]
        self.queue["explore"] = [focus(), focus("Note")]
        s = self.run_job(steps=6)
        self.assertEqual(self.roles(), ["explore", "plan", "prove", "explore", "literature"])
        self.assertEqual(s["inquiries"][0]["ids"], ["E1"])
        self.assertIn("Check Lemma 1", self.requests[3][1]["previous_failures"])

    @unittest.skipUnless(all(shutil.which(t) for t in ("pdflatex", "latexmk", "bibtex", "pdftotext",
                                                       "pdftoppm")), "TeX and Poppler integration")
    def test_focused_paper_includes_only_nominated_source_through_build(self):
        self.model()
        self.add()
        self.queue["explore"] = [focus("Template", "subsec:equation", "context"), focus("Note")]
        self.queue["plan"] = [propose("E1")]
        self.config["tools"]["compile"] = True
        self.configure()
        s = self.run_job("awaiting_acceptance")
        self.assertEqual(self.roles().count("literature"), 1)
        self.assertEqual(self.roles().count("source_review"), 1)
        self.assertEqual(self.roles()[:7], ["explore", "explore", "literature", "explore", "plan",
                                          "source_review", "prove"])
        bib = self.store.path(s["delivery"]["base"] + "/references.bib").read_text()
        self.assertIn("Note", bib)
        self.assertNotIn("Template", bib)

