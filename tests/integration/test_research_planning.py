"""Exercise the real scheduler and Responses schema. All HTTP and page extraction are synthetic."""

from copy import deepcopy

from polya.core.errors import Problem
from polya.research import graph, manage, report, workflow

from tests.fixtures.research import BRIEF, TARGET, OfflineCase
from tests.fixtures.scenarios import focus, propose


def decision(action, reason="PLANNER_ONLY", **fields):
    result = dict(propose(), decision=action, reason=reason, route="", claims=[])
    return dict(result, **fields)


def request(query, *, source="Note", intent="context"):
    return decision("lookup", requests=[source], intent=intent, query=query)


class Planning(OfflineCase):
    def setUp(self):
        super().setUp()
        self.configure(literature_mode="on_demand")

    def reply(self, role, packet, schema):
        return focus() if role == "explore" else super().reply(role, packet, schema)

    def pdf(self):
        self.pages = {
            1: "Local introductory definitions.",
            2: "Unrelated intervening page.",
            3: "a" * 2523 + "Definition begins",
            4: "Definition ends." + "b" * 3169,
            5: "PRIVATE_APPENDIX",
        }
        self.mock("polya.manuscript.pdf_reference.extract_pages", return_value=self.pages)
        path = self.base / "definition.pdf"
        path.write_bytes(b"%PDF-synthetic")
        self.add(filename=path)

    def resume(self, steps):
        self.assertEqual(workflow.run(self.store, steps, resume=True), "paused", self.store.control())
        return self.state()

    def test_two_pages_survive_resume_and_reach_author_and_fresh_referee(self):
        self.pdf()
        self.queue["explore"] = [focus("Note", "pdf:4", "context"), focus("Note", "pdf:3", "context")]
        s = self.run_job(steps=5)
        self.assertEqual(s["stage"], "explore")
        before = deepcopy(s["inquiries"])
        s = self.resume(4)
        self.assertEqual(self.roles(), ["explore", "explore", "explore", "plan", "prove", "referee"])
        self.assertEqual(s["inquiries"], before)
        self.assertEqual(s["evidence"], {})
        expected = [dict(source="Note", pages={"pdf:3": self.pages[3], "pdf:4": self.pages[4]})]
        for role, packet, _ in self.requests[2:]:
            with self.subTest(role=role):
                self.assertEqual(packet["problem"]["background_only"], expected)
                self.assertNotIn("PRIVATE_APPENDIX", str(packet))
        referee = self.requests[-1][1]
        self.assertNotIn("FOCUS_REASON", str(referee))
        self.assertNotIn("inquiries", referee)
        self.assertEqual(referee["source_ids"], [])

    def test_planner_can_complete_a_definition_without_restarting_exploration(self):
        self.pdf()
        self.queue["explore"] = [focus("Note", "pdf:3", "context")]
        self.queue["plan"] = [request("pdf:4")]
        s = self.run_job(steps=5)
        self.assertEqual(s["stage"], "lookup")
        self.assertEqual(s["inquiries"][-1]["return_to"], "plan")
        self.assertFalse(s["claims"])
        original = s["exploration"]
        before = report.calls(self.store)
        s = self.resume(1)
        self.assertEqual(s["stage"], "plan")
        self.assertEqual(report.calls(self.store), before)
        self.assertEqual(s["exploration"], original)
        s = self.resume(1)
        self.assertEqual(s["stage"], "prove")
        self.assertEqual(self.roles(), ["explore", "explore", "plan", "plan"])
        next_plan = self.requests[-1][1]
        self.assertEqual(next_plan["lookup_need"], "PLANNER_ONLY")
        self.assertEqual(next_plan["lookups_left"], 4)
        self.assertEqual(list(next_plan["problem"]["background_only"][0]["pages"]), ["pdf:3", "pdf:4"])
        self.assertFalse(next_plan["leads"])
        self.assertFalse(next_plan["evidence"])
        self.assertFalse(s["literature"])

    def test_missing_page_returns_to_planner_with_prior_background(self):
        self.pdf()
        self.queue["plan"] = [request("pdf:3"), request("pdf:99")]
        s = self.run_job(steps=7)
        self.assertEqual(s["stage"], "prove")
        self.assertEqual(self.roles(), ["explore", "plan", "plan", "plan"])
        packet = self.requests[-1][1]
        self.assertEqual(packet["inquiries"][-1]["status"], "missing")
        self.assertEqual(packet["problem"]["background_only"][0]["pages"], {"pdf:3": self.pages[3]})

    def test_offscreen_background_can_be_recalled_once_without_a_new_lookup(self):
        self.pdf()
        self.queue["plan"] = [request("pdf:1"), request("pdf:3"), request("pdf:4"), request("pdf:1")]
        s = self.run_job(steps=9)
        self.assertEqual(s["stage"], "plan")
        self.assertNotIn(self.pages[1], str(self.requests[-1][1]))
        self.assertEqual(s["context_recalls"][-1]["index"], 0)
        self.assertEqual(len(s["inquiries"]), 3)
        self.assertEqual(self.resume(1)["stage"], "prove")
        packet = self.requests[-1][1]
        self.assertIn(self.pages[1], str(packet["problem"]["background_only"]))
        self.assertEqual(packet["lookups_left"], 3)
        self.assertNotIn("literature", self.roles())

    def test_plan_citation_lookup_requires_nomination_and_review(self):
        self.add()
        self.queue["plan"] = [request("Lemma 1", intent="citation"), propose("E1")]
        s = self.run_job(steps=5)
        self.assertEqual(self.roles(), ["explore", "plan", "literature", "plan"])
        self.assertFalse(s["claims"])
        self.assertEqual(s["review_queue"], ["E1"])
        self.assertEqual(s["evidence"]["E1"]["status"], "unverified")
        s = self.resume(1)
        self.assertEqual(s["stage"], "prove")
        self.assertEqual(s["evidence"]["E1"]["status"], "verified")
        self.assertEqual(self.roles()[-1], "source_review")
        self.assertNotIn("PLANNER_ONLY", str(self.requests[-1][1]))

    def test_planner_cannot_promote_a_model_or_install_a_plan_while_requesting_data(self):
        self.add(purpose="model")
        self.queue["plan"] = [request("Lemma 1", intent="citation"), dict(request("Lemma 1"), claims=[TARGET])]
        s = self.run_job(steps=4)
        self.assertEqual(s["stage"], "plan")
        self.assertEqual(s["retries"]["invalid.plan"], 2)
        self.assertNotIn("inquiries", s)
        self.assertFalse(s["claims"])
        self.assertEqual(self.roles(), ["explore", "plan", "plan"])

    def test_budget_pause_between_lookup_and_planning_does_not_repeat_work(self):
        self.pdf()
        self.configure(stage_budgets={"plan": {"max_calls": 1}})
        self.queue["plan"] = [request("pdf:4")]
        s = self.run_job()
        self.assertEqual(s["stage"], "plan")
        self.assertIn("预算不足", self.store.control()["reason"])
        self.assertEqual(self.roles(), ["explore", "plan"])
        self.configure(stage_budgets={})
        self.assertEqual(self.resume(1)["stage"], "prove")
        self.assertEqual(self.roles(), ["explore", "plan", "plan"])
        self.assertEqual(self.state()["inquiries"], s["inquiries"])

    def test_open_on_a_viable_route_returns_a_specific_gap_and_can_advance_a_subcase(self):
        brief = dict(BRIEF, cases=dict(BRIEF["cases"], P="Positive input"), target_tex=TARGET["statement"])
        manage.sync(self.store, proposed=brief, accept_goal=True)
        lemma = dict(TARGET, id="Zero", kind="lemma", statement="Doubling zero gives zero.", cases=["Z"])
        target = dict(TARGET, cases=["Z", "P"], depends_on=["Zero"])
        self.queue["plan"] = [
            decision("open", "Still missing the positive case."),
            dict(propose(), claims=[lemma, target]),
        ]
        self.configure(max_revisions=1)
        s = self.run_job(steps=3)
        self.assertEqual(s["stage"], "explore")
        self.assertEqual(s["retries"]["plan.rethink"], 1)
        s = self.resume(4)
        self.assertIn("Still missing the positive case.", self.requests[2][1]["previous_failures"])
        self.assertEqual(s["claims"]["Zero"]["status"], "reviewed")
        self.assertEqual(s["claims"]["T"]["status"], "pending")
        self.assertEqual(s["claims"]["T"]["statement"], brief["target_tex"])
        self.assertEqual(s["stage"], "prove")
        self.assertNotIn("Still missing", str(self.requests[-1][1]))
        gap = dict(outcome="gap", issue="Positive case not proved.", derivation="", source_map=[])
        self.queue["prove"] = [gap, gap]
        s = self.run_job("partial")
        self.assertEqual(s["claims"]["Zero"]["status"], "reviewed")
        self.assertFalse(s["paper"])
        with self.assertRaises(Problem):
            graph.verify_claims(s)

    def test_unknown_source_and_goal_change_wait_for_author(self):
        self.queue["plan"] = [decision("need_source", "Missing original.")]
        s = self.run_job("needs_input")
        self.assertEqual(s["open"][-1]["cause"], "need_source")
        self.assertEqual(self.roles(), ["explore", "plan"])

    def test_planner_cannot_choose_a_different_target(self):
        self.queue["plan"] = [decision("change_goal", "Would need stronger hypotheses.")]
        s = self.run_job("needs_input")
        self.assertEqual(s["open"][-1]["cause"], "change_goal")
        self.assertEqual(self.roles(), ["explore", "plan"])

    def test_repeated_planning_gap_does_not_create_an_unbounded_loop(self):
        self.configure(max_revisions=10)
        self.queue["plan"] = [decision("rethink", "Same obstruction."), decision("open", "Same obstruction.")]
        s = self.run_job("partial")
        self.assertEqual(self.roles(), ["explore", "plan", "explore", "plan"])
        self.assertIn("相同障碍", s["open"][-1]["reason"])
        self.assertFalse(s["claims"])

    def test_refocus_obeys_the_existing_revision_limit(self):
        self.configure(max_revisions=0)
        self.queue["plan"] = [decision("open", "Try another construction.")]
        s = self.run_job("partial")
        self.assertEqual(s["repair"], dict(tag="plan.rethink", stage="explore", minimum=1))
        self.assertFalse(workflow.can_repair(self.store, s))
        self.configure(max_revisions=1)
        self.assertTrue(workflow.can_repair(self.store, s))
        self.assertEqual(self.resume(1)["stage"], "plan")
