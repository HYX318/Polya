"""Offline regression for a legacy explanation locked verbatim as a theorem formula."""

from copy import deepcopy
from unittest.mock import patch

from polya.api import research as web
from polya.cli import research as cli
from polya.core.errors import Problem
from polya.core.storage import store_json
from polya.research import graph, manage, paper, report, settings

from tests.fixtures.research import BRIEF, TARGET, OfflineCase
from tests.fixtures.scenarios import audited, focus, propose

FORMULA = "f(t,x,u)"
LEGACY = "考虑非线性项为 f(t,x,u) 其中关于t x 均为周期的"


class ModelLock(OfflineCase):
    def old_checkpoint(self, description=LEGACY, target_tex=""):
        self.configure(literature_mode="on_demand")
        state = self.state()
        state["brief"].update(model_tex=description, target_tex=target_tex)
        store_json(self.home / "brief.json", state["brief"])
        return self.store.checkpoint(state, "legacy input", status="paused")

    def reply(self, role, packet, schema):
        if role == "explore":
            return dict(focus(), question="Consider $" + packet["problem"]["model_tex"] + "$.")
        if role == "plan":
            result = propose()
            result["claims"][0]["statement"] = "For $" + packet["problem"]["model_tex"] + "$, " + TARGET["statement"]
            return result
        if role in {"referee", "paper_review"}:
            return audited(packet)
        result = super().reply(role, packet, schema)
        if role == "write" and "claims" in result:
            for row in result["claims"]:
                row["statement"] = (
                    row["statement"].replace(LEGACY, FORMULA).replace("For $", "For the time-space periodic function $")
                )
        return result

    def test_new_locks_reject_prose_but_accept_tex(self):
        for value in (
            LEGACY,
            "函数值为周期函数",
            "Suppose f(t,x,u) is periodic",
            "Let f be odd",
            "Not f(t,x,u)",
            "f(t,x,u)" + r"\text{ is periodic}",
            r"\text{f(t,x,u)}",
        ):
            with self.subTest(value=value), self.assertRaises(Problem):
                settings.checked_brief(dict(BRIEF, model_tex=value))
        for value in (
            FORMULA,
            r"u_t=J*u-u+f(t,x,u)",
            r"\partial_t u=\Delta u",
            r"\lambda_{\mathrm{max}}",
            r"\operatorname{diam}(K)",
            "v_{right}-v_{left}",
        ):
            spec = settings.checked_brief(dict(BRIEF, model_tex=value))
            self.assertEqual(settings.model_lock(spec), value)
        with self.assertRaisesRegex(Problem, "研究约束"):
            manage.sync(self.store, proposed=dict(BRIEF, model_tex=LEGACY), accept_goal=True)
        self.post.assert_not_called()

    def test_unique_legacy_coefficient_keeps_the_entire_condition(self):
        rev = self.old_checkpoint()
        disk = (self.home / "brief.json").read_bytes()
        state = self.run_job(steps=6)
        self.assertEqual(state["stage"], "write")
        self.assertEqual(self.roles(), ["explore", "plan", "prove", "referee", "prior_review"])
        for _, packet, _ in self.requests:
            self.assertEqual(packet["problem"]["model_tex"], FORMULA)
            self.assertEqual(packet["problem"]["model_description"], LEGACY)
        self.assertEqual(cli.doctor(self.store)["checks"]["model_tex"], FORMULA)
        self.assertEqual(self.store.load(rev)[1]["brief"], state["brief"])
        self.assertEqual(state["brief"]["model_tex"], LEGACY)
        self.assertEqual((self.home / "brief.json").read_bytes(), disk)
        summary = report.markdown(state, report.status(self.store))
        self.assertIn(LEGACY, summary)
        self.assertIn("$" + FORMULA + "$", summary)
        self.assertNotIn("$" + LEGACY + "$", summary)
        for text in ("For $f(u)$", "For $" + LEGACY + "$", r"$f(u)\text{or f(t,x,u)}$"):
            with self.subTest(text=text), self.assertRaises(Problem):
                settings.require_model(state["brief"], text)
        changed = deepcopy(state)
        changed["brief"]["model_tex"] = "反应项为 f(t,x,u) 关于 t 周期"
        with self.assertRaisesRegex(Problem, "独立核查"):
            graph.verify_claims(changed)

    def test_old_reviewed_claim_and_receipt_remain_intact_during_rewriting(self):
        self.old_checkpoint()
        # Simulate the former literal-lock behaviour just for the old proof
        # and referee exchange. Resume via the production code after that.
        with (
            patch("polya.research.workflow.model_lock", return_value=LEGACY),
            patch("polya.research.settings.model_lock", return_value=LEGACY),
        ):
            previous = self.run_job(steps=5)
        self.assertIn(LEGACY, previous["claims"]["T"]["statement"])
        original = "Old statement $" + LEGACY + "$."
        draft = paper.save_draft(self.store, self.store.load()[0], original, "", "draft")
        draft.pop("part", None)
        previous.update(stage="paper_review", paper=draft, engine="legacy")
        rev = self.store.checkpoint(previous, "old draft", status="paused")
        receipts = report.calls(self.store)
        with patch("polya.research.manage.subprocess.run") as tests:
            tests.return_value.returncode = 0
            manage.upgrade(self.store)
        self.assertEqual(self.state()["stage"], "prior_review")
        self.assertIsNone(self.state()["paper"])
        self.assertEqual(self.store.control()["status"], "paused")
        self.assertEqual(self.roles()[-1], "referee")
        state = self.run_job(steps=3)
        self.assertEqual(self.roles()[-3:], ["prior_review", "write", "paper_review"])
        for _, packet, _ in self.requests[-3:]:
            self.assertEqual(packet["problem"]["model_tex"], FORMULA)
            self.assertEqual(packet["problem"]["model_description"], LEGACY)
        self.assertEqual(report.calls(self.store)[: len(receipts)], receipts)
        self.assertEqual(previous, self.store.load(rev)[1])
        self.assertEqual(paper.read_draft(self.store, previous), (original, ""))
        updated = deepcopy(state["claims"])
        self.assertIn("call", updated["T"].pop("prior"))
        self.assertEqual(updated, previous["claims"])
        tex, _ = paper.read_draft(self.store, state)
        self.assertNotIn(LEGACY, tex)
        self.assertIn(FORMULA, tex)
        graph.verify_claims(state)

    def test_unchanged_old_lock_survives_a_preference_edit(self):
        self.old_checkpoint()
        edit = dict(self.store.brief(), preferences="Short statements.")
        manage.sync(self.store, proposed=edit)
        self.assertEqual(self.store.brief(), edit)
        self.assertEqual(settings.model_lock(self.state()["brief"]), FORMULA)
        self.post.assert_not_called()

    def test_ambiguous_old_locks_are_inspectable_and_block_before_dispatch(self):
        for description in (
            "考虑 u_t = f(t,x,u)",
            "反应项为 f(t,x,u) 或 g(u)",
            "考虑周期函数",
            "Consider f(u) and f(t,x,u)",
            "反应项为 f(t,x,u) 或 f",
        ):
            with self.subTest(description=description):
                rev = self.old_checkpoint(description)
                snapshot = web.snapshot(self.store)
                self.assertTrue(snapshot["stamp"])
                self.assertEqual(snapshot["brief"]["model_tex"], description)
                self.assertEqual(snapshot["doctor"]["checks"]["model_tex"], "")
                self.assertIn("无法唯一", str(snapshot["doctor"]["model_blockers"]))
                self.run_job()
                self.assertIn("无法唯一", self.store.control()["reason"])
                self.assertEqual(rev, self.store.load()[0])
        self.post.assert_not_called()
        manage.sync(self.store, proposed=dict(BRIEF, model_tex=FORMULA), accept_goal=True)
        self.assertEqual(self.store.brief()["model_tex"], FORMULA)

    def test_legacy_target_lock_is_never_implicitly_changed(self):
        self.old_checkpoint(target_tex="For $" + LEGACY + "$, " + TARGET["statement"])
        original = self.store.brief()
        self.run_job()
        self.assertIn("target_tex", self.store.control()["reason"])
        self.assertEqual(original, self.store.brief())
        self.post.assert_not_called()

    def test_ambiguous_reviewed_legacy_project_can_upgrade_before_correction(self):
        raw = "反应项为 f(u) 或 f(t,x,u)"
        self.old_checkpoint(raw)
        with (
            patch("polya.research.workflow.model_lock", return_value=raw),
            patch("polya.research.settings.model_lock", return_value=raw),
        ):
            old = self.run_job(steps=5)
        old["engine"] = "legacy"
        rev = self.store.checkpoint(old, "old writing stage", status="paused")
        self.post.reset_mock()
        with patch("polya.research.manage.subprocess.run") as tests:
            tests.return_value.returncode = 0
            manage.upgrade(self.store)
        snapshot = web.snapshot(self.store)
        self.assertTrue(snapshot["stamp"])
        self.assertNotEqual(snapshot["status"]["status"], "conflict")
        self.assertEqual(snapshot["state"]["claims"], old["claims"])
        self.assertEqual(self.store.load(rev)[1], old)
        self.assertIn("无法唯一", str(snapshot["doctor"]["model_blockers"]))
        self.run_job()
        self.post.assert_not_called()
        manage.sync(self.store, proposed=dict(BRIEF, model_tex=FORMULA), accept_goal=True)
        self.assertFalse(self.state()["claims"])

    def test_disk_edit_cannot_create_another_legacy_lock(self):
        self.old_checkpoint()
        spec = dict(BRIEF, model_tex="反应项为 g(t,x,u) 关于 x 周期")
        store_json(self.home / "brief.json", spec)
        with self.assertRaisesRegex(Problem, "研究约束"):
            manage.sync(self.store, accept_goal=True)
        self.assertEqual(self.state()["brief"]["model_tex"], LEGACY)
