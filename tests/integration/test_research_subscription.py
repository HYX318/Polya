"""Budgeted API → subscription → API changes, always over isolated synthetic calls."""

import io
import json
import os
import time
from contextlib import redirect_stderr
from unittest.mock import patch

from polya.cli import research as cli
from polya.core.errors import Problem
from polya.core.schema import choice, obj
from polya.core.storage import store_json
from polya.research import manage, meter, paper, report, settings, workflow
from polya.research.store import version

from tests.fixtures.research import OfflineCase
from tests.fixtures.scenarios import PICKER, TOKENS, focus


class ProviderSwitch(OfflineCase):
    def setUp(self):
        super().setUp()
        self.login = self.mock("polya.research.subscription.check_login")
        self.directory = self.mock("polya.research.codex_catalog.subscription_catalog", return_value=(PICKER, []))
        self.mock("polya.cli.research.load_project_env")
        self.mock("polya.providers.openai_api.list_models", side_effect=AssertionError("API catalog used"))
        self.execute = self.mock("polya.research.subscription.call", side_effect=self.synthetic)
        self.subscription = []

    def synthetic(self, role, prompt, schema, **options):
        packet = json.loads(prompt.splitlines()[-1])
        self.subscription.append((role, packet, options["model"], options["reasoning_effort"]))
        options["on_usage"](TOKENS)
        return self.reply(role, packet, schema), TOKENS

    def reply(self, role, packet, schema):
        if role == "explore" and "question" in schema["properties"]:
            return focus()
        return super().reply(role, packet, schema)

    def command(self, action, *args):
        return cli.execute(cli.parser().parse_args([action, "--workspace", str(self.home), *args]))

    def test_upgrade_and_resume_api_write_repair_on_chatgpt(self):
        for _ in range(12):
            if self.run_job(steps=1)["stage"] == "write":
                break
        self.assertEqual(self.state()["stage"], "write")
        self.queue["write"] = [lambda p, spec: dict(self.reply("write", p, spec), claims=[])]
        old = self.run_job(steps=1)
        self.assertTrue(old.get("paper_feedback"))
        self.assertEqual(old["stage"], "write")
        old_usage = meter.summary(self.store)
        # Exhaust just the API cap. Reproduce an old config, before provider existed.
        previous = self.config.copy()
        previous.pop("provider")
        previous["budget"] = dict(previous["budget"], max_usd=old_usage["estimated_usd"])
        previous["stage_budgets"] = {"write": {"max_usd": "0"}}
        store_json(self.home / "config.json", previous)
        self.assertEqual(self.command("doctor")["provider"], "openai")
        self.assertNotIn("provider", json.loads((self.home / "config.json").read_text()))
        self.run_job()
        self.assertIn("max_usd", self.store.control()["reason"])
        old["engine"] = "synthetic-previous-version"
        rev = self.store.checkpoint(old, "previous writer", status="paused")
        rows = report.calls(self.store)
        self.assertTrue(all(row["provider"] == "openai" for row in rows))
        with patch("polya.research.manage.subprocess.run") as test:
            test.return_value.returncode = 0
            manage.upgrade(self.store)
        self.assertEqual(self.store.control()["status"], "paused")
        self.assertEqual(self.state(), dict(old, engine=version()))
        self.assertEqual(self.store.load(rev)[1], old)
        with patch.dict(os.environ, OPENAI_API_KEY="", OPENAI_MODEL="wrong", OPENAI_REVIEW_MODEL="wrong"):
            with redirect_stderr(io.StringIO()) as notice:
                config = self.command("configure", "--provider", "codex")
            self.assertIn("ChatGPT 账号", notice.getvalue())
            self.assertIn("资料授权", notice.getvalue())
            self.assertEqual(config, dict(previous, provider="codex"))
            self.assertEqual(self.command("doctor")["model_blockers"], [])
            self.execute.assert_not_called()
            self.post.reset_mock()
            self.assertEqual(workflow.run(self.store, resume=True), "paused")
            self.post.assert_not_called()
        self.assertEqual(self.state()["stage"], "compile")
        paper.verify_paper(self.state())
        self.assertEqual(
            [x[0] for x in self.subscription], ["write", "paper_review", "polish", "polish_review", "paper_review"]
        )
        self.assertEqual(self.subscription[0][1]["revision"], old["paper_feedback"])
        for role, packet, model, level in self.subscription:
            if role in settings.REVIEWERS:
                self.assertEqual((model, level), ("test-reader", "low"))
                self.assertNotIn("revision", packet)
            else:
                self.assertEqual((model, level), ("test-writer", "high"))
        calls = self.command("calls")
        self.assertEqual(calls[: len(rows)], rows)
        for row in calls[len(rows) :]:
            self.assertEqual(row["provider"], "codex")
            self.assertEqual(row["price_source"], "subscription")
            self.assertIsNone(row["rates"])
            self.assertIsNone(row["cost_breakdown"])
            self.assertEqual(row["cost_nano"], 0)
            self.assertEqual(row["usage"]["cached_input_tokens"], 20)
        status = report.status(self.store)
        self.assertNotEqual(status["status"], "conflict")
        self.assertEqual(status["provider"], "codex")
        usage = status["usage"]
        self.assertEqual(usage["codex_calls"], 5)
        self.assertEqual(usage["codex_tokens"], 5 * 59)
        self.assertEqual(usage["total_tokens"], old_usage["total_tokens"] + 5 * 59)
        self.assertEqual(usage["estimated_usd"], old_usage["estimated_usd"])
        self.assertIn("Codex 订阅调用 5 次", report.markdown(self.state(), status))
        self.command("configure", "--provider", "openai")
        self.assertTrue(self.command("doctor")["model_blockers"])
        self.assertEqual(self.command("calls"), calls)

    def test_subscription_from_scratch_without_prices_keys_or_usd(self):
        self.add(required=True)
        self.configure(provider="codex", prices_per_million={}, budget=dict(self.config["budget"], max_usd="0"))
        with patch.dict(os.environ, OPENAI_API_KEY="", POLYA_PROVIDER="openai"):
            s = self.run_job()
        paper.verify_paper(s)
        self.assertEqual(
            [r[0] for r in self.subscription][:6],
            ["literature", "source_review", "explore", "plan", "prove", "referee"],
        )
        self.assertEqual(len(s["evidence"]), 1)
        self.assertNotIn("AUTHOR_SELF_EVALUATION", str(self.subscription[5][1]))
        self.assertNotIn("ROUTE_SENTINEL", str(self.subscription[5][1]))
        self.assertEqual(meter.summary(self.store)["estimated_usd"], "0")
        self.post.assert_not_called()

    def test_picker_cli_roles_not_inherited_from_api(self):
        with (
            patch("builtins.input", side_effect=["0", "2", "0", "0"]),
            redirect_stderr(io.StringIO()),
            patch.dict(
                os.environ,
                OPENAI_MODEL="other",
                OPENAI_REVIEW_MODEL="another",
                OPENAI_REVIEW_REASONING_EFFORT="unsupported",
            ),
        ):
            config = self.command("configure", "--provider", "codex", "--pick-models")
            self.assertEqual(settings.model_for(config, "referee"), ("test-writer", "high"))
            self.assertIn("OPENAI_MODEL", os.environ)
            with self.assertRaisesRegex(Problem, "Codex"):
                settings.model_for(dict(config, model=""), "write")
        self.assertEqual(self.directory.call_count, 1)
        self.execute.assert_not_called()
        self.post.assert_not_called()
        before = self.store.stamp()
        with self.assertRaises(Problem):
            self.command("probe", "--max-usd", "1", "--max-tokens", "1000", "--confirm-api")
        with self.assertRaises(Problem):
            self.command("configure", "--standard-prices")
        with self.assertRaises(Problem):
            self.command("configure", "--provider", "openai", "--input-price", "-1")
        self.assertEqual(before, self.store.stamp())
        for invalid in ("automatic", "", None, 0, ["openai"]):
            with self.assertRaises(Problem):
                settings.checked_settings(dict(config, provider=invalid))

    def test_no_material_or_reservation_before_login_catalog_and_rate_checks(self):
        self.configure(provider="codex", literature_mode="on_demand")
        self.login.side_effect = Problem(403, "ChatGPT 登录失效")
        self.run_job()
        self.assertIn("登录失效", self.store.control()["reason"])
        self.directory.assert_not_called()
        self.login.side_effect = None
        self.directory.side_effect = RuntimeError("secret-synthetic-token")
        self.run_job()
        self.assertNotIn("secret", self.store.control()["reason"])
        self.directory.side_effect = None
        self.directory.return_value = (PICKER[:1], [])
        self.run_job()
        self.assertIn("test-reader", self.store.control()["reason"])
        self.directory.return_value = (
            PICKER,
            [dict(used_percent=100, window_minutes=60, resets_at=int(time.time()) + 4000)],
        )
        self.run_job()
        self.assertIn("重置", self.store.control()["reason"])
        self.assertEqual(report.calls(self.store), [])
        self.execute.assert_not_called()
        self.post.assert_not_called()

    def test_account_exhausted_inflight_no_fallback_or_unknown_dollar_charge(self):
        self.configure(provider="codex", literature_mode="on_demand")
        self.execute.side_effect = Problem(429, "订阅额度受限")
        self.run_job()
        self.assertEqual(self.store.control()["reason"], "订阅额度受限")
        usage = meter.summary(self.store)
        self.assertEqual((usage["unknown_calls"], usage["codex_calls"], usage["reserved_nano"]), (1, 1, 0))
        self.assertGreater(usage["reserved_tokens"], 0)
        self.assertEqual(report.calls(self.store)[0]["provider"], "codex")
        self.assertEqual(self.state()["stage"], "explore")
        self.post.assert_not_called()
        self.execute.side_effect = self.synthetic
        self.assertEqual(self.run_job(steps=1)["stage"], "plan")
        self.assertEqual(meter.summary(self.store)["calls"], 2)

    def test_review_timeout_retains_checkpoint_and_its_own_limit_after_resume(self):
        self.configure(provider="codex", timeout_seconds=900)
        for _ in range(10):
            if self.run_job(steps=1)["stage"] == "paper_review":
                break
        revision, draft = self.store.load()
        self.assertEqual(draft["stage"], "paper_review")
        self.execute.side_effect = Problem(504, "Codex CLI 超时，已达到单次请求上限 900 秒。")
        self.run_job()
        self.assertEqual(self.store.load(), (revision, draft))
        last = report.calls(self.store)[-1]
        self.assertTrue(last["timed_out"])
        self.assertEqual(last["timeout_seconds"], 900)
        self.assertEqual(last["role"], "paper_review")
        self.assertIsNone(last["usage"])
        self.assertGreater(last["reserved_tokens"], 0)
        self.assertEqual(meter.summary(self.store)["reserved_tokens"], last["reserved_tokens"])
        self.configure(timeout_seconds=1800)
        self.execute.side_effect = self.synthetic
        self.assertEqual(workflow.run(self.store, max_steps=1, resume=True), "paused")
        paper.verify_paper(self.state())
        self.assertEqual(self.state()["paper"]["digest"], draft["paper"]["digest"])
        before, after = report.calls(self.store)[-2:]
        self.assertEqual(before, last)
        self.assertEqual((after["role"], after["timeout_seconds"]), ("paper_review", 1800))
        self.assertNotIn("timed_out", after)
        self.assertEqual([s[0] for s in self.subscription].count("write"), 1)
        self.assertEqual(meter.summary(self.store)["unknown_calls"], 1)
        self.post.assert_not_called()

    def test_old_timeout_shows_elapsed_time_without_inventing_a_historical_limit(self):
        row = dict(
            status="failed",
            error="Codex CLI 超时，已停止本次调用。请检查订阅限额和连接。",
            usage=None,
            rates=json.dumps({"_quote": {"provider": "codex"}}),
            started="2025-01-01T03:04:00+00:00",
            finished="2025-01-01T03:19:00+00:00",
        )
        receipt = report.call_details(row)
        self.assertTrue(receipt["timed_out"])
        self.assertEqual(receipt["elapsed_seconds"], 900)
        self.assertNotIn("timeout_seconds", receipt)
        interrupted = report.call_details(dict(row, status="inflight", finished=None))
        self.assertNotIn("elapsed_seconds", interrupted)
        self.assertNotIn("timed_out", interrupted)

    def test_paused_plan_survives_engine_upgrade_with_the_same_subscription_receipt(self):
        self.configure(provider="codex", literature_mode="on_demand")
        state = self.run_job(steps=2)
        self.assertEqual(state["stage"], "plan")
        self.assertEqual(len(self.subscription), 1)
        state["engine"] = "earlier"
        self.store.checkpoint(state, "legacy", status="paused", reason="目录进程中断")
        calls = report.calls(self.store)
        with patch("polya.research.manage.subprocess.run") as tests:
            tests.return_value.returncode = 0
            manage.upgrade(self.store)
        self.assertEqual(self.state(), dict(state, engine=version()))
        self.assertEqual(self.store.control()["status"], "paused")
        self.assertEqual(self.store.control()["reason"], "目录进程中断")
        self.assertEqual(report.calls(self.store), calls)
        self.assertEqual(self.execute.call_count, 1)
        self.post.assert_not_called()

    def test_stage_and_aggregate_caps_include_both_providers(self):
        self.configure(literature_mode="on_demand")
        self.assertEqual(self.run_job(steps=2)["stage"], "plan")
        self.assertEqual(self.post.call_count, 1)
        self.config["budget"]["max_calls"] = 1
        self.configure(provider="codex")
        self.run_job()
        self.assertIn("max_calls", self.store.control()["reason"])
        self.config["budget"]["max_calls"] = 12
        self.configure(stage_budgets={"plan": {"max_tokens": 1}})
        self.run_job()
        self.assertIn("plan max_tokens", self.store.control()["reason"])
        self.execute.assert_not_called()
        self.assertEqual(self.post.call_count, 1)

    def test_cli_overrun_stops_and_reuses_exact_response_after_increase(self):
        self.configure(provider="codex", stage_budgets={"explore": {"max_tokens": 100000}})
        self.execute.return_value = (dict(status="ok"), dict(input_tokens=100000, output_tokens=20))
        self.execute.side_effect = None

        def call():
            return meter.Gateway(self.store, self.store.config(), lambda: None).call(
                1, "explore", "case", "Synthetic question", obj(status=choice("ok"))
            )

        with self.assertRaisesRegex(Problem, "explore max_tokens"):
            call()
        self.assertEqual(meter.summary(self.store)["codex_tokens"], 100020)
        with self.assertRaisesRegex(Problem, "explore max_tokens"):
            call()
        self.configure(stage_budgets={"explore": {"max_tokens": 120000}})
        self.assertEqual(call(), {"status": "ok"})
        self.execute.assert_called_once()

    def test_same_model_same_revision_never_replays_from_other_provider(self):
        self.execute.side_effect = None
        self.execute.return_value = (dict(status="ok"), TOKENS)

        def call():
            return meter.Gateway(self.store, self.store.config(), lambda: None).call(
                1, "explore", "case", "Same question", obj(status=choice("ok"))
            )

        with patch("polya.research.meter.openai_api.responses_call", return_value=(dict(status="ok"), TOKENS)) as api:
            self.configure(provider="codex")
            call()
            call()
            self.configure(provider="openai")
            call()
            self.configure(provider="codex")
            call()
        api.assert_called_once()
        self.execute.assert_called_once()
        a, b = report.calls(self.store)
        self.assertNotEqual(a["fingerprint"], b["fingerprint"])
        self.assertEqual((a["provider"], b["provider"]), ("codex", "openai"))
