"""A legacy open plan may resume once, only with its missing, authorised context."""

import subprocess
from unittest.mock import patch

from polya.core.errors import Problem
from polya.core.storage import digest, encode
from polya.research import contracts, manage, meter, sources, workflow

from tests.fixtures.research import OfflineCase
from tests.fixtures.scenarios import focus, propose


class LegacyPlanUpgrade(OfflineCase):
    def legacy(self, *, purpose="reference", authorised=True, event="plan → partial"):
        self.configure(literature_mode="on_demand")
        self.source_file.write_text("cover\fnotes\fDEFINITION_START\fDEFINITION_END")
        self.add(purpose=purpose, allow_api=authorised)
        s = self.state()
        exploration = focus()
        s.update(engine="old-engine", stage="plan", exploration=exploration, routes=exploration["routes"], inquiries=[])
        pages = sources.local_pages(self.store, s["sources"]["Note"])
        for page in ("text:4", "text:3"):
            text = pages[page]
            window = dict(start=0, end=len(text), digest=digest(text))
            s["inquiries"].append(
                dict(
                    source="Note",
                    intent="context",
                    purpose=purpose,
                    status="found",
                    query=text,
                    reason="Read definition",
                    windows={page: window},
                    ids=[],
                    chars=len(text),
                )
            )
        revision = self.store.checkpoint(s, "explore → plan")
        result = dict(route="R", decision="open", reason="STALE_MISSING_DEFINITION", notation=[], claims=[])
        self.queue["plan"] = [result]
        gateway = meter.Gateway(self.store, self.config, lambda: None)
        gateway.call(revision, "plan", "graph", "Legacy planner\n{}", contracts.SCHEMAS["plan"])
        self.call_id = gateway.completed["plan", "graph"]
        s.update(stage="partial")
        s["open"].append(dict(stage="plan", cause="open", reason=result["reason"]))
        self.rev = self.store.checkpoint(s, event)
        return s, result

    def upgrade(self):
        with patch("polya.research.manage.subprocess.run", return_value=subprocess.CompletedProcess([], 0)):
            return manage.upgrade(self.store)

    def test_old_context_survives_upgrade_and_explicit_resume(self):
        old, _ = self.legacy()
        before = list(self.store.db.execute("SELECT * FROM calls"))
        config = (self.home / "config.json").read_bytes()
        self.assertEqual(self.upgrade(), self.rev + 1)
        s = self.state()
        self.assertEqual((self.store.control()["status"], s["stage"]), ("paused", "plan"))
        self.assertEqual(self.store.load(self.rev)[1], old)
        self.assertEqual(s["open"], [])
        self.assertEqual(
            s["failures"][-1], dict(old["open"][-1], legacy_plan_call=self.call_id, legacy_revision=self.rev)
        )
        for key in ("sources", "inquiries", "brief", "evidence", "claims", "routes", "retries"):
            self.assertEqual(s[key], old[key])
        self.assertEqual(before, list(self.store.db.execute("SELECT * FROM calls")))
        self.assertEqual(config, (self.home / "config.json").read_bytes())
        self.assertEqual(self.roles(), ["plan"])
        self.queue["plan"] = [propose()]
        self.assertEqual(workflow.run(self.store, max_steps=1, resume=True), "paused")
        self.assertEqual(self.roles(), ["plan", "plan"])
        self.assertEqual(self.state()["stage"], "prove")
        packet = self.requests[-1][1]
        self.assertEqual(
            packet["problem"]["background_only"],
            [dict(source="Note", pages={"text:3": "DEFINITION_START", "text:4": "DEFINITION_END"})],
        )
        self.assertNotIn("STALE_MISSING_DEFINITION", str(packet))

    def test_current_schema_open_is_not_retried(self):
        _, result = self.legacy()
        result.update(intent="none", requests=[], query="")
        with self.store.db:
            self.store.db.execute("UPDATE calls SET result=?, result_digest=?", (encode(result), digest(result)))
        self.upgrade()
        self.assertEqual(self.state()["stage"], "partial")
        self.assertEqual(self.roles(), ["plan"])

    def test_only_unmodified_planning_stop_can_reopen(self):
        old, _ = self.legacy()
        previous = self.store.load(self.rev - 1)[1]
        previous["routes"][0]["approach"] = "Another version"
        with self.store.db:
            self.store.db.execute(
                "UPDATE checkpoints SET state=?,digest=? WHERE revision=?",
                (encode(previous), digest(previous), self.rev - 1),
            )
        self.upgrade()
        self.assertEqual(self.state()["stage"], "partial")
        self.assertEqual(self.state()["open"], old["open"])

    def test_ledger_integrity_error_keeps_old_checkpoint(self):
        old, _ = self.legacy()
        with self.store.db:
            self.store.db.execute("UPDATE calls SET result_digest='corrupt'")
        with self.assertRaises(Problem):
            self.upgrade()
        self.assertEqual(self.store.load(), (self.rev, old))

    def test_a_different_open_reason_is_not_the_recorded_call(self):
        old, result = self.legacy()
        result["reason"] = "This is a different recorded failure."
        with self.store.db:
            self.store.db.execute("UPDATE calls SET result=?, result_digest=?", (encode(result), digest(result)))
        self.upgrade()
        self.assertEqual(self.state()["stage"], "partial")
        self.assertEqual(self.state()["open"], old["open"])

    def test_changed_cause_or_context_cannot_restore_planning(self):
        old, _ = self.legacy()
        for changes in (
            dict(claims={"T": {}}),
            dict(repair={"minimum": 3}),
            dict(review_queue=["E1"]),
            dict(open=[dict(cause="limit", stage="plan", reason="budget")]),
            dict(pending_plan={"call": 1}),
            dict(routes=[]),
            dict(paper={"id": "article"}),
        ):
            with self.subTest(changes=changes):
                state = dict(old, **changes)
                self.assertIsNone(manage._legacy_plan_call(self.store, self.rev, state, self.config))

    def test_previously_migrated_or_restored_checkpoint_is_not_reopened(self):
        self.legacy(event="tested upgrade")
        self.upgrade()
        self.assertEqual(self.state()["stage"], "partial")

    def test_revoked_permission_is_not_restored(self):
        self.legacy(authorised=False)
        self.upgrade()
        self.assertEqual(self.state()["stage"], "partial")
        self.assertFalse(self.state()["sources"]["Note"]["allow_api"])

    def test_no_reference_context_is_not_a_lost_background_stop(self):
        self.legacy(purpose="model")
        self.upgrade()
        self.assertEqual(self.state()["stage"], "partial")

    def test_compatibility_mode_does_not_reopen(self):
        self.legacy()
        self.configure(literature_mode="exhaustive")
        self.upgrade()
        self.assertEqual(self.state()["stage"], "partial")
