"""Exercise the actual CLI without authorising or dispatching a network request."""

import json
import os
import select
import signal
import subprocess
import sys
import time
import unittest
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from polya.cli import research as cli
from polya.core.errors import Problem
from polya.core.paths import ROOT
from polya.core.storage import digest, store_json
from polya.providers.config import api_settings
from polya.research import manage, pricing, settings, workflow
from polya.research.store import MAX_REF_BYTES, Store, create, version


class ResearchPriceCLI(unittest.TestCase):
    model = "gpt-6.2-sol"

    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        tmp = stack.enter_context(TemporaryDirectory())
        self.home = Path(tmp) / "synthetic"
        stack.enter_context(patch.dict(os.environ, dict(HOME=tmp, OPENAI_MODEL=self.model), clear=True))
        stack.enter_context(patch("polya.cli.research.load_project_env"))
        stack.enter_context(patch("polya.research.settings.writing_rules", return_value={}))
        for target in (
            "polya.providers.openai_api._request",
            "polya.research.model_catalog.discover",
            "polya.research.workflow.run",
        ):
            stack.enter_context(patch(target, side_effect=AssertionError("pricing must be offline")))
        create(self.home, settings.brief("Example", "Check"))

    def call(self, *args, expected=0):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            result = cli.main([*args, "--workspace", str(self.home)])
        self.assertEqual(result, expected, err.getvalue())
        self.diagnostic = err.getvalue()
        return self.diagnostic if result else json.loads(out.getvalue())

    def test_standard_prices_follow_inherited_models_and_complete_an_older_quote(self):
        check = self.call("doctor")
        self.assertNotIn("prices_per_million", str(check["model_blockers"]))
        self.assertEqual(check["checks"]["write"]["price_source"], "standard")
        self.assertEqual(check["checks"]["referee"]["rates"], pricing.STANDARD_PRICES[self.model])
        self.assertEqual(check["pricing"], pricing.PRICING)
        self.call("configure", "--input-price", "2.00", "--output-price", "10")
        config_file = self.home / "config.json"
        original = config_file.read_bytes()
        check = self.call("doctor")
        for role in ("write", "referee"):
            self.assertTrue(check["checks"][role]["price_configured"])
            self.assertEqual(check["checks"][role]["rates"]["long_threshold"], 272000)
        self.assertEqual(config_file.read_bytes(), original)
        config = self.call("configure", "--standard-prices")
        self.assertEqual(
            config["prices_per_million"],
            {
                self.model: dict(
                    input="2.00",
                    output="10",
                    cached_input="0.10",
                    long_threshold=272000,
                    long_input="4",
                    long_output="15",
                    long_cached_input="0.20",
                )
            },
        )
        self.assertEqual(self.call("configure", "--standard-prices"), config)
        check = self.call("doctor")
        self.assertTrue(all(check["checks"][r]["price_configured"] for r in ("write", "referee")))
        self.assertEqual(check["usage"]["calls"], 0)

    def test_astra_and_sol_automatic_resolution_is_offline_and_does_not_pin_quotes(self):
        config = self.call(
            "configure",
            "--model",
            "gpt-6.3-astra",
            "--review-model",
            self.model,
            "--max-usd",
            "50",
            "--max-tokens",
            "10000000",
            "--max-calls",
            "500",
        )
        price = self.call("doctor")
        self.assertEqual(
            price["checks"]["write"]["rates"],
            dict(
                input="8",
                output="40",
                cached_input="0.40",
                long_threshold=272000,
                long_input="16",
                long_output="60",
                long_cached_input="0.80",
            ),
        )
        self.assertEqual(price["checks"]["referee"]["rates"], pricing.STANDARD_PRICES[self.model])
        self.assertEqual(price["usage"]["calls"], 0)
        self.assertEqual(price["budget"], dict(max_usd="50", max_tokens=10000000, max_calls=500))
        self.assertEqual(config["prices_per_million"], {})
        self.assertEqual(json.loads((self.home / "config.json").read_text()), config)
        self.call("configure", "--model", "gpt-6.3-astra-other")
        missing = self.call("doctor")["checks"]["write"]
        self.assertFalse(missing["price_configured"])
        self.assertEqual(missing["price_source"], "missing")
        self.assertIsNone(missing["rates"])

    def test_manual_long_prices_apply_only_to_writer_and_preserve_custom_quote(self):
        self.call("configure", "--review-model", "reader", "--input-price", "3", "--output-price", "11")
        self.assertIn("自定义", self.call("configure", "--review-model", "", "--standard-prices", expected=1))
        config = self.call(
            "configure",
            "--long-threshold",
            "272000",
            "--long-input-price",
            "5",
            "--long-output-price",
            "18",
            "--long-cached-input-price",
            "0.25",
        )
        self.assertEqual(
            config["prices_per_million"],
            {
                self.model: dict(
                    input="3",
                    output="11",
                    long_threshold=272000,
                    long_input="5",
                    long_output="18",
                    long_cached_input="0.25",
                )
            },
        )
        self.assertEqual(config["review_model"], "reader")
        self.assertFalse(self.call("doctor")["checks"]["referee"]["price_configured"])
        result = self.call("configure", "--review-model", "", "--standard-prices")
        self.assertIn("自定义", self.diagnostic)
        self.assertEqual(result["prices_per_million"], config["prices_per_million"])

    def test_standard_prices_resolve_both_roles_and_preserve_unrelated_models(self):
        for model in ("unrelated", "writer"):
            self.call("configure", "--model", model, "--input-price", "3", "--output-price", "7")
        os.environ["OPENAI_REVIEW_MODEL"] = self.model
        result = self.call("configure", "--standard-prices")
        self.assertIn("writer", self.diagnostic)
        self.assertEqual(
            result["prices_per_million"],
            {
                self.model: pricing.STANDARD_PRICES[self.model],
                "writer": dict(input="3", output="7"),
                "unrelated": dict(input="3", output="7"),
            },
        )

    def test_incomplete_tier_is_atomic_and_wrong_threshold_blocks_until_fixed(self):
        self.call("configure", "--input-price", "2", "--output-price", "10")
        path = self.home / "config.json"
        before = path.read_bytes()
        self.call("configure", "--long-threshold", "272000", "--long-input-price", "4", expected=1)
        self.assertEqual(path.read_bytes(), before)
        self.call("configure", "--standard-prices")
        self.call("configure", "--long-threshold", "300000")
        diagnostic = self.call("doctor")
        self.assertIn("272000", str(diagnostic["model_blockers"]))
        self.assertFalse(diagnostic["checks"]["write"]["price_configured"])
        self.call("configure", "--long-threshold", "272000")
        self.assertTrue(self.call("doctor")["checks"]["write"]["price_configured"])

    def test_unpriced_role_or_conflicting_flags_never_partially_update(self):
        path = self.home / "config.json"
        original = path.read_bytes()
        missing = self.call(
            "configure", "--review-model", "reader", "--max-calls", "9", "--standard-prices", expected=1
        )
        self.assertIn("reader", missing)
        self.assertEqual(path.read_bytes(), original)
        for flag in ("--input-price", "--long-output-price", "--long-threshold"):
            with self.subTest(flag=flag):
                error = self.call("configure", "--standard-prices", flag, "1", expected=1)
                self.assertIn("--standard-prices", error)
                self.assertEqual(path.read_bytes(), original)


class ResearchCLI(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / "研究 work"
        self.env = dict(
            os.environ,
            OPENAI_API_KEY="",
            OPENAI_MODEL="offline-identifier",
            OPENAI_REVIEW_MODEL="",
            POLYA_PROVIDER="codex",
            PYTHONDONTWRITEBYTECODE="1",
        )

    def call(self, *argv, expected=0):
        child = subprocess.run(
            [sys.executable, "-B", str(ROOT / "polya.py"), "research", *argv, "--workspace", str(self.home)],
            capture_output=True,
            text=True,
            env=self.env,
            timeout=15,
            cwd=self.home.parent,
        )
        self.assertEqual(child.returncode, expected, (child.stdout, child.stderr))
        return json.loads(child.stdout) if child.stdout.strip() else child.stderr

    def test_init_copies_only_explicit_refs_from_multiple_folders(self):
        first = self.home.parent / "one" / "草稿 v1.bin"
        second = self.home.parent / "two" / first.name
        raw = [b"\x00raw\xff", b"independent\r\n"]
        for path, data in zip((first, second), raw):
            path.parent.mkdir()
            path.write_bytes(data)
        brief = first.with_name("problem.json")
        store_json(brief, settings.brief("Example", "Check"))
        status = self.call("init", "--brief", brief, "--ref", first.relative_to(self.home.parent), "--ref", second)
        self.assertEqual(status["usage"]["calls"], 0)
        self.assertEqual((status["refs"], status["sources"]), (2, 0))
        state = self.call("show")
        self.assertEqual(state["sources"], {})
        names = [first.name, "草稿 v1 (2).bin"]
        self.assertEqual(
            state["refs"], [dict(name=name, size=len(data), sha256=digest(data)) for name, data in zip(names, raw)]
        )
        refs = self.home / "ref"
        self.assertEqual({p.name for p in refs.iterdir()}, set(names))
        self.assertEqual([first.read_bytes(), second.read_bytes()], raw)
        first.write_bytes(b"new original")
        second.unlink()
        self.assertEqual([(refs / name).read_bytes() for name in names], raw)

    def test_init_registers_readable_refs_and_grants_access_only_when_requested(self):
        note = self.home.parent / "文献.md"
        note.write_text("Local manuscript, no stated date.")
        other = note.with_suffix(".bin")
        other.write_bytes(b"\0data")
        invalid = note.with_suffix(".txt")
        invalid.write_bytes(b"\xff")
        result = self.call(
            "init", "--topic", "Example", "--goal", "Check", "--ref", note, "--ref", other, "--ref", invalid
        )
        self.assertEqual((result["refs"], result["sources"]), (3, 1))
        self.assertIn(invalid.name, result["ref_errors"])
        self.assertEqual((self.home / "ref" / invalid.name).read_bytes(), invalid.read_bytes())
        key = result["source_ids"][note.name]
        doc = self.call("show")["sources"][key]
        self.assertEqual(doc["filename"], note.name)
        self.assertFalse(doc["allow_api"])
        self.assertFalse(doc["required"])
        self.assertEqual((self.home / doc["original"]).read_bytes(), note.read_bytes())
        note.unlink()
        update = ("add-source", "--id", key, "--replace")
        self.assertEqual(self.call(*update, "--allow-api")["source_id"], key)
        granted = self.call("show")["sources"][key]
        self.assertTrue(granted["allow_api"])
        self.assertEqual(granted["files"], doc["files"])
        self.call(*update)
        revoked = self.call("show")["sources"][key]
        self.assertFalse(revoked["allow_api"])
        self.assertEqual(revoked["filename"], note.name)
        self.assertEqual(self.call("calls"), [])

    def test_file_only_add_source_generates_ids_without_guessing_metadata(self):
        self.call("init", "--topic", "Example", "--goal", "Check")
        note = self.home.parent / "FileName_1900.txt"
        note.write_text("First local copy.")
        first = self.call("add-source", "--file", note)["source_id"]
        self.assertRegex(first, settings.IDENTIFIER)
        note.write_text("Second local copy.")
        second = self.call("add-source", "--file", note, "--allow-api")["source_id"]
        self.assertNotEqual(first, second)
        self.assertIn("--id", self.call("add-source", "--replace", "--file", note, expected=1))
        docs = self.call("show")["sources"]
        self.assertEqual(set(docs), {first, second})
        self.assertEqual(docs[first]["filename"], note.name)
        self.assertEqual((self.home / docs[first]["original"]).read_text(), "First local copy.")
        self.assertTrue(all(not docs[first][key] for key in ("title", "authors", "year", "version")))
        self.assertFalse(docs[first]["allow_api"])
        self.assertTrue(docs[second]["allow_api"])
        self.assertEqual(self.call("calls"), [])

    def test_source_purpose_is_independent_of_permission_and_survives_reauthorization(self):
        self.call("init", "--topic", "Example", "--goal", "Check")
        note = self.home.parent / "template.tex"
        note.write_text("Synthetic model and definitions.")
        key = self.call("add-source", "--file", note, "--purpose", "model")["source_id"]
        initial = self.call("doctor")["sources"][key]
        self.assertEqual(initial["purpose"], "model")
        self.assertFalse(initial["allow_api"])
        update = ("add-source", "--id", key, "--replace")
        self.call(*update, "--allow-api")
        granted = self.call("show")["sources"][key]
        self.assertTrue(granted["allow_api"])
        self.assertEqual(granted["purpose"], "model")
        self.call(*update, "--purpose", "reference")
        revised = self.call("show")["sources"][key]
        self.assertEqual(revised["purpose"], "reference")
        self.assertFalse(revised["allow_api"])
        self.assertEqual(revised["files"], granted["files"])
        self.assertEqual(self.call("calls"), [])

    def test_doctor_reports_inferred_model_purpose_without_granting_access_or_editing_state(self):
        note = self.home.parent / "sample.tex"
        note.write_text("Synthetic definitions.")
        created = self.call("init", "--topic", "Example", "--goal", "Study the model in sample.tex", "--ref", note)
        key = created["source_ids"][note.name]
        before = self.call("show")
        effective = self.call("doctor")["sources"][key]
        self.assertEqual(effective["purpose"], "model")
        self.assertFalse(effective["allow_api"])
        self.assertEqual(self.call("show"), before)
        self.call("add-source", "--id", key, "--replace", "--purpose", "reference")
        self.assertEqual(self.call("doctor")["sources"][key]["purpose"], "reference")

    def test_link_only_source_still_requires_id_and_bibliographic_information(self):
        self.call("init", "--topic", "Example", "--goal", "Check")
        link = ("add-source", "--url", "https://example.org/paper")
        self.assertIn("--id", self.call(*link, expected=1))
        self.call(*link, "--id", "Example", expected=1)
        self.assertEqual(self.call("show")["sources"], {})
        result = self.call(
            *link,
            "--id",
            "Example",
            "--authors",
            "A. Example",
            "--year",
            "2020",
            "--title",
            "Synthetic note",
            "--version",
            "v1",
        )
        self.assertEqual(result["source_id"], "Example")
        doc = self.call("show")["sources"]["Example"]
        self.assertEqual(doc["access"], "unavailable")
        self.assertFalse(doc["allow_api"])

    def test_init_rejects_invalid_refs_before_creating_a_workspace(self):
        parent = self.home.parent
        good = parent / "good.tex"
        good.write_bytes(b"OK")
        (parent / "link").symlink_to(good)
        (parent / "empty").touch()
        os.mkfifo(parent / "pipe")
        with (parent / "large").open("wb") as f:
            f.truncate(MAX_REF_BYTES + 1)
        self.assertIn("goal", self.call("init", "--topic", "Example", "--ref", good, expected=1))
        args = ("init", "--topic", "Example", "--goal", "Check", "--ref", good)
        for invalid in ("missing", "link", "empty", "pipe", "large", "."):
            with self.subTest(invalid=invalid):
                self.assertIn("--ref", self.call(*args, "--ref", invalid, expected=1))
                self.assertFalse(self.home.exists() and any(self.home.iterdir()))
        self.assertEqual(self.call(*args)["status"], "ready")
        self.home = self.home / "ref" / "nested"
        self.assertIn("独立目录", self.call(*args, expected=1))
        self.assertFalse(self.home.exists())

    def test_real_background_child_and_reports_never_pay_by_default(self):
        data = self.call(
            "init",
            "--topic",
            "example",
            "--goal",
            "verify a claim",
            "--background",
            "untrusted clue",
            "--constraint",
            "no added premise",
        )
        self.assertEqual(data["status"], "ready")
        self.assertEqual(data["usage"]["calls"], 0)
        self.assertFalse(data["delivery"])
        child = self.call("run", "--background", "--max-steps", "1")
        self.assertGreater(child["pid"], 0)
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            with Store(self.home) as store:
                if not store.active() and (self.home / "runner.log").stat().st_size:
                    break
            time.sleep(0.03)
        status = self.call("status")
        self.assertEqual(status["status"], "paused")
        self.assertEqual(status["stage"], "explore")
        self.assertEqual(status["usage"]["calls"], 0)
        result = self.call("resume", expected=2)
        self.assertIn("OPENAI_API_KEY", result["reason"])
        self.assertTrue((Path(result["report"]) / "report.md").is_file())
        self.assertEqual(self.call("calls"), [])
        self.assertEqual(self.call("history")[0]["event"], "init")
        self.assertEqual(self.call("show", "--revision", "1")["brief"]["background"], "untrusted clue")
        self.assertEqual(self.call("restore", "--revision", "1")["stage"], "collect")

    def test_on_demand_default_skips_bulk_reading_even_when_api_access_is_allowed(self):
        self.call("init", "--topic", "example", "--goal", "verify a claim")
        note = self.home.parent / "reference.txt"
        note.write_text("Synthetic manuscript without bibliographic data.")
        self.call("add-source", "--file", note, "--purpose", "reference", "--allow-api")
        result = self.call("run", "--max-steps", "1", expected=2)
        self.assertEqual((result["status"], result["stage"]), ("paused", "explore"))
        self.assertEqual(result["usage"]["calls"], 0)
        self.assertEqual(result["evidence"], 0)
        self.assertEqual(self.call("calls"), [])

    def test_on_demand_respects_required_permission_and_zero_budget(self):
        self.call("init", "--topic", "example", "--goal", "check a model")
        note = self.home.parent / "model.txt"
        note.write_text("Synthetic model.")
        key = self.call("add-source", "--file", note, "--purpose", "model", "--required")["source_id"]
        blocked = self.call("run", "--max-steps", "1", expected=2)
        self.assertEqual(blocked["stage"], "collect")
        self.assertIn(key, blocked["reason"])
        self.call("add-source", "--id", key, "--replace", "--allow-api")
        self.call("configure", "--model", "offline-identifier", "--input-price", "1", "--output-price", "2")
        with (
            patch.dict(os.environ, {"OPENAI_API_KEY": "offline-placeholder"}, clear=True),
            patch("polya.cli.research.load_project_env"),
            patch("polya.providers.openai_api.responses_call") as post,
        ):
            result = cli.execute(cli.parser().parse_args(["run", "--workspace", str(self.home)]))
            post.assert_not_called()
        self.assertEqual((result["stage"], result["status"]), ("explore", "paused"))
        self.assertIn("预算不足", result["reason"])
        self.assertEqual(self.call("calls"), [])

    def test_literature_mode_is_opt_in_and_legacy_reads_do_not_rewrite_config(self):
        self.call("init", "--topic", "example", "--goal", "check")
        path = self.home / "config.json"
        legacy = json.loads(path.read_text())
        self.assertEqual(legacy.pop("literature_mode"), "on_demand")
        store_json(path, legacy)
        original = path.read_bytes()
        self.assertEqual(self.call("doctor")["literature_mode"], "on_demand")
        self.assertIn("--literature-mode", self.call("configure", "--literature-mode", "all", expected=2))
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(
            self.call("configure", "--literature-mode", "exhaustive"), dict(legacy, literature_mode="exhaustive")
        )
        self.assertEqual(self.call("doctor")["literature_mode"], "exhaustive")
        self.assertEqual(
            self.call("configure", "--literature-mode", "on_demand"), dict(legacy, literature_mode="on_demand")
        )
        self.assertEqual(self.call("calls"), [])
        del legacy["budget"]
        with self.assertRaises(Problem):
            settings.checked_settings(legacy)

    def test_cli_budget_edit_does_not_trigger_research(self):
        self.call("init", "--topic", "example", "--goal", "check")
        result = self.call(
            "configure",
            "--model",
            "model-from-config",
            "--max-calls",
            "8",
            "--max-usd",
            "0.1",
            "--max-tokens",
            "20000",
            "--max-output-tokens",
            "650",
            "--input-price",
            "1.2",
            "--output-price",
            "4",
            "--crossref",
            "--query",
            "approved terms",
            "--no-compile",
        )
        self.assertEqual(result["budget"], dict(max_calls=8, max_usd="0.1", max_tokens=20000))
        self.assertEqual(result["prices_per_million"]["model-from-config"], dict(input="1.2", output="4"))
        self.assertEqual(result["public_queries"], ["approved terms"])
        self.assertEqual(result["tools"]["crossref"], True)
        self.assertEqual(result["tools"]["compile"], False)
        self.assertEqual(self.call("doctor")["provider"], "openai")
        self.assertEqual(self.call("calls"), [])
        self.assertIn("confirm-api", self.call("probe", "--max-usd", "0.01", "--max-tokens", "2000", expected=2))
        self.assertIn("max_calls", self.call("configure", "--max-calls", "-1", expected=1))
        self.assertEqual(self.call("doctor")["budget"]["max_calls"], 8)

    def test_background_child_checks_the_web_stamp_before_publishing_readiness(self):
        self.call("init", "--topic", "offline", "--goal", "one local collection step only")
        self.env.update(OPENAI_REASONING_EFFORT="", OPENAI_REVIEW_REASONING_EFFORT="")
        with patch.dict(os.environ, self.env):
            with Store(self.home) as store:
                old = store.stamp()
            self.call("configure", "--max-revisions", "1")
            args = SimpleNamespace(action="run", workspace=self.home, max_steps=1, expected=old)
            with self.assertRaisesRegex(Problem, "未确认启动"):
                cli.background(args)
            with Store(self.home) as store:
                self.assertEqual(store.load()[0], 1)
                args.expected = store.stamp()
            self.assertGreater(cli.background(args)["pid"], 0)
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                with Store(self.home) as store:
                    if (
                        not store.active()
                        and store.control()["status"] == "paused"
                        and any((self.home / "reports").glob("*/report.md"))
                    ):
                        break
                time.sleep(0.03)
            else:
                self.fail("Offline background step did not finish")
            self.assertEqual(self.call("status")["stage"], "explore")
            self.assertEqual(self.call("calls"), [])

    def test_os_signals_during_a_mock_call_keep_the_committed_reservation(self):
        for sig in (signal.SIGTERM, signal.SIGKILL):
            with self.subTest(sig=sig):
                self.home = self.home.with_name(sig.name)
                self.call("init", "--topic", "synthetic", "--goal", "check recovery")
                self.call(
                    "configure",
                    "--literature-mode",
                    "exhaustive",
                    "--model",
                    "offline-identifier",
                    "--input-price",
                    "1",
                    "--output-price",
                    "2",
                    "--max-calls",
                    "1",
                    "--max-tokens",
                    "50000",
                    "--max-usd",
                    "1",
                )
                script = "from tests.fixtures.process import hold_mock_request; raise SystemExit(hold_mock_request())"
                with subprocess.Popen(
                    [sys.executable, "-B", "-c", script, str(self.home)],
                    cwd=ROOT,
                    env=self.env,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                ) as child:
                    try:
                        self.assertTrue(select.select([child.stdout], [], [], 10)[0])
                        self.assertEqual(child.stdout.readline().strip(), "reserved")
                        self.assertEqual(self.call("status")["usage"]["unknown_calls"], 1)
                        child.send_signal(sig)
                        if sig == signal.SIGTERM:
                            out, err = child.communicate("\n", timeout=10)
                            self.assertEqual(child.returncode, 2, err)
                            self.assertEqual(json.loads(out)["status"], "paused")
                        else:
                            child.wait(timeout=10)
                    finally:
                        if child.poll() is None:
                            child.kill()
                status = self.call("status")
                self.assertEqual(status["usage"]["calls"], 1)
                if sig == signal.SIGTERM:
                    self.assertEqual(status["stage"], "explore")
                    self.assertEqual(status["usage"]["total_tokens"], 20)
                    self.assertEqual(status["usage"]["unknown_calls"], 0)
                else:
                    self.assertEqual(status["status"], "interrupted")
                    self.assertEqual(status["stage"], "literature")
                    self.assertEqual(status["usage"]["unknown_calls"], 1)
                    self.assertGreater(status["usage"]["reserved_tokens"], 0)
                    self.call("resume", expected=2)
                    self.assertEqual(self.call("calls")[0]["status"], "interrupted")

    def test_pilot_template_is_incomplete_and_blocks_all_tools(self):
        brief = ROOT / "examples/research/nonlocal-continuity.json"
        data = self.call("init", "--brief", str(brief))
        self.assertTrue(data["missing"])
        self.assertEqual(data["status"], "needs_input")
        diagnostic = self.call("doctor")
        self.assertIn("预算", str(diagnostic["model_blockers"]))
        self.assertIn("OPENAI_API_KEY", str(diagnostic["model_blockers"]))
        self.assertEqual(diagnostic["usage"]["calls"], 0)
        with Store(self.home) as store:
            s = store.load()[1]
            self.assertEqual(s["goal_status"], "conjecture")
            self.assertEqual(
                set(s["brief"]["cases"]), {"zero", "rational", "irrational", "kernel", "reaction", "genuine"}
            )
            self.assertEqual(store.config()["budget"]["max_calls"], 0)
            self.assertFalse(any(store.config()["tools"].values()))
            with patch("polya.providers.openai_api._post") as post, patch("polya.research.sources.fetch") as fetch:
                self.assertEqual(workflow.run(store), "needs_input")
                self.assertIn("missing", store.control()["reason"])
                post.assert_not_called()
                fetch.assert_not_called()
        self.assertFalse(any((self.home / "paper").iterdir()))
        self.assertEqual(self.call("restore", "--revision", "1")["status"], "needs_input")
        s["brief"]["missing"] = []
        store_json(self.home / "brief.json", s["brief"])
        synced = self.call("sync")
        self.assertEqual((synced["stage"], synced["status"]), ("collect", "ready"))
        self.assertEqual(self.call("calls"), [])

    def test_config_validation_and_explicit_model(self):
        with patch.dict(os.environ, {}, clear=True), self.assertRaises(ValueError):
            api_settings()
        for key, value in (
            ("api_key", "never store this"),
            ("concurrency", True),
            ("public_queries", [""]),
            ("literature_mode", "all"),
            ("literature_mode", None),
            ("literature_mode", []),
            ("stage_budgets", {"unknown": {"max_calls": 2}}),
            ("max_output_tokens", -1),
            ("prices_per_million", {"test": {"input": "nan", "output": 2}}),
        ):
            with self.subTest(key=key), self.assertRaises(Problem):
                settings.checked_settings(dict(settings.default_settings(), **{key: value}))

    def test_upgrade_requires_tests_and_does_not_overwrite_checkpoints(self):
        create(self.home, settings.brief("Example", "Check"))
        with Store(self.home) as store:
            _, s = store.load()
            s["engine"] = "earlier"
            store.checkpoint(s, "synthetic old engine")
            with patch("polya.research.manage.subprocess.run", return_value=subprocess.CompletedProcess([], 1)) as run:
                with self.assertRaisesRegex(Problem, "测试未通过"):
                    manage.upgrade(store)
                self.assertEqual(store.load()[1]["engine"], "earlier")
                self.assertEqual(run.call_args.kwargs["env"]["OPENAI_API_KEY"], "")
            with patch("polya.research.manage.subprocess.run", return_value=subprocess.CompletedProcess([], 0)):
                manage.upgrade(store)
                self.assertEqual(store.load()[1]["engine"], version())
                self.assertEqual(store.load(2)[1]["engine"], "earlier")
                self.assertEqual(store.load()[1]["stage"], "collect")

    def test_duplicate_fields_and_credentials_as_model_ids_are_never_accepted(self):
        self.call("init", "--topic", "example", "--goal", "check")
        secret = "sk-only-a-synthetic-marker"
        error = self.call("configure", "--model", secret, expected=1)
        self.assertNotIn(secret, error)
        path = self.home / "config.json"
        text = path.read_text()
        self.assertNotIn(secret, text)
        path.write_text(text.replace('"max_calls": 0', '"max_calls": 0, "max_calls": 80'))
        self.assertIn("重复", self.call("doctor", expected=1))
        self.assertEqual(self.call("calls"), [])
