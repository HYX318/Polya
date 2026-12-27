"""Budgeted API → subscription → API changes, always over isolated synthetic calls."""
from contextlib import redirect_stderr
import io
import json
import os
import time
from unittest.mock import patch

from research import cli, manage, meter, paper, report, settings, workflow
from research.store import version
from test_research import OfflineCase
from test_research_demand import focus
from review import obj, choice
from workspace import Problem, store_json

TOKENS = dict(input_tokens=42, cached_input_tokens=20, output_tokens=17, total_tokens=59)
PICKER = [dict(model="test-writer", supportedReasoningEfforts=[dict(reasoningEffort="high")]),
          dict(model="test-reader", supportedReasoningEfforts=[dict(reasoningEffort="low")])]


class ProviderSwitch(OfflineCase):
    def setUp(self):
        super().setUp()
        self.login = self.mock("research.subscription.check_login")
        self.directory = self.mock("research.codex_catalog.subscription_catalog", return_value=(PICKER, []))
        self.mock("research.cli.load_project_env")
        self.mock("openai_api.list_models", side_effect=AssertionError("API catalog used"))
        self.execute = self.mock("research.subscription.call", side_effect=self.synthetic)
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
        with patch("research.manage.subprocess.run") as test:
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
        self.assertEqual([x[0] for x in self.subscription],
                         ["write", "paper_review", "polish", "polish_review", "paper_review"])
        self.assertEqual(self.subscription[0][1]["revision"], old["paper_feedback"])
        for role, packet, model, level in self.subscription:
            if role in settings.REVIEWERS:
                self.assertEqual((model, level), ("test-reader", "low"))
                self.assertNotIn("revision", packet)
            else:
                self.assertEqual((model, level), ("test-writer", "high"))
        calls = self.command("calls")
        self.assertEqual(calls[:len(rows)], rows)
        for row in calls[len(rows):]:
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
        self.assertEqual(usage["codex_tokens"], 5*59)
        self.assertEqual(usage["total_tokens"], old_usage["total_tokens"] + 5*59)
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
        self.assertEqual([r[0] for r in self.subscription][:6],
                         ["literature", "source_review", "explore", "plan", "prove", "referee"])
        self.assertEqual(len(s["evidence"]), 1)
        self.assertNotIn("AUTHOR_SELF_EVALUATION", str(self.subscription[5][1]))
        self.assertNotIn("ROUTE_SENTINEL", str(self.subscription[5][1]))
        self.assertEqual(meter.summary(self.store)["estimated_usd"], "0")
        self.post.assert_not_called()

    def test_picker_cli_roles_not_inherited_from_api(self):
        with patch("builtins.input", side_effect=["0", "2", "0", "0"]), redirect_stderr(io.StringIO()), \
                patch.dict(os.environ, OPENAI_MODEL="other", OPENAI_REVIEW_MODEL="another",
                           OPENAI_REVIEW_REASONING_EFFORT="unsupported"):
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
        self.directory.return_value = (PICKER, [dict(used_percent=100, window_minutes=60,
                                                   resets_at=int(time.time())+4000)])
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
                1, "explore", "case", "Synthetic question", obj(status=choice("ok")))

        with self.assertRaisesRegex(Problem, "explore max_tokens"):
            call()
        self.assertEqual(meter.summary(self.store)["codex_tokens"], 100020)
        with self.assertRaisesRegex(Problem, "explore max_tokens"):
            call()
        self.configure(stage_budgets={"explore": {"max_tokens": 120000}})
        self.assertEqual(call(), {"status":"ok"})
        self.execute.assert_called_once()

    def test_same_model_same_revision_never_replays_from_other_provider(self):
        self.execute.side_effect = None
        self.execute.return_value = (dict(status="ok"), TOKENS)

        def call():
            return meter.Gateway(self.store, self.store.config(), lambda: None).call(
                1, "explore", "case", "Same question", obj(status=choice("ok")))

        with patch("research.meter.openai_api.responses_call", return_value=(dict(status="ok"), TOKENS)) as api:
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

