"""Exercise both role selectors on a synthetic catalog, without CLI or external I/O."""

import json
import os
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from unittest.mock import patch

from polya.cli import research as cli
from polya.core.contracts.research import ResearchModelCatalog
from polya.research import model_catalog, settings

from tests.fixtures.contracts import check_shape
from tests.fixtures.research import OfflineCase


def entry(model, *efforts):
    return dict(
        model=model,
        displayName=model.upper(),
        defaultReasoningEffort=efforts[0] if efforts else None,
        supportedReasoningEfforts=[dict(reasoningEffort=e) for e in efforts],
    )


class ModelMenus(OfflineCase):
    def setUp(self):
        super().setUp()
        for key in settings.model_defaults():
            os.environ.pop("OPENAI_" + key.upper(), None)
        self.mock("polya.cli.research.load_project_env")
        self.local = self.mock(
            "polya.research.codex_catalog.list_models",
            return_value=[entry("alpha", "none", "custom"), entry("beta", "other")],
        )
        self.cached = self.mock("polya.research.codex_catalog.cached_models", return_value=[entry("old", "old_level")])
        self.remote = self.mock(
            "polya.providers.openai_api.list_models", return_value=[dict(id="alpha"), dict(id="alpha-v2")]
        )

    def tearDown(self):
        self.post.assert_not_called()
        self.codex.assert_not_called()
        self.network.assert_not_called()

    def test_exact_matching_new_levels_visibility_and_no_secrets(self):
        key = os.environ["OPENAI_API_KEY"]
        os.environ.update(
            OPENAI_MODEL="ft:" + key,
            OPENAI_REVIEW_MODEL="alpha",
            OPENAI_REASONING_EFFORT="",
            OPENAI_REVIEW_REASONING_EFFORT="sk-never-expose",
        )
        self.local.return_value.extend(
            [
                entry("alpha", "extra"),
                dict(entry("hidden"), hidden=True),
                entry("sk-bad"),
                dict(entry("gamma", "fresh", "fresh", "sk-never-expose"), displayName=key),
            ]
        )
        self.remote.return_value.extend([{"id": key}, {"id": "id-" + key}, {"id": "sk-bad"}, {"id": "alpha"}])
        result = model_catalog.discover()
        check_shape(ResearchModelCatalog, result)
        self.assertEqual(
            result["defaults"], dict(model="", review_model="alpha", reasoning_effort="", review_reasoning_effort=None)
        )
        self.assertNotIn(key, json.dumps(result))
        self.assertNotIn("sk-", json.dumps(result))
        self.assertEqual(
            [(m["id"], m["api"], m["cli"], m["efforts"]) for m in result["models"]],
            [
                ("alpha", True, True, ["none", "custom"]),
                ("beta", False, True, ["other"]),
                ("gamma", False, True, ["fresh"]),
                ("alpha-v2", True, False, []),
            ],
        )
        self.assertEqual(result["models"][0]["default_effort"], "none")
        self.assertEqual(result["models"][2]["label"], "gamma")
        self.cached.assert_not_called()

    def test_authoritative_empty_cli_response_does_not_resurrect_cached_entries(self):
        self.local.return_value = []
        result = model_catalog.discover()
        self.cached.assert_not_called()
        self.assertEqual(result["cli_source"], "live")
        self.assertTrue(all(not row["cli"] and not row["efforts"] for row in result["models"]))

    def test_api_auth_error_and_cli_failure_keep_cache_labelled_unverified(self):
        self.local.side_effect = RuntimeError("CLI-SECRET")
        self.remote.side_effect = RuntimeError("HTTP 401 API-SECRET")
        result = model_catalog.discover()
        self.assertEqual(result["cli_source"], "cache")
        self.assertEqual(result["api_source"], "unavailable")
        self.assertIsNone(result["models"][0]["api"])
        self.assertIn("401", "".join(result["notices"]))
        self.assertNotIn("SECRET", json.dumps(result))
        self.cached.return_value = []
        result = model_catalog.discover()
        self.assertEqual(result["models"], [])
        self.assertEqual(result["cli_source"], "unavailable")

    def test_offline_models_command_and_no_key(self):
        stream = StringIO()
        with redirect_stdout(stream):
            self.assertEqual(cli.main(["models", "--offline"]), 0)
        self.assertEqual(json.loads(stream.getvalue())["models"][0]["id"], "old")
        self.local.assert_not_called()
        os.environ["OPENAI_API_KEY"] = ""
        live = cli.execute(cli.parser().parse_args(["models"]))
        self.assertEqual(live["cli_source"], "live")
        self.assertIsNone(live["models"][0]["api"])
        self.remote.assert_not_called()

    def pick(self, answers, *flags, expected=0):
        stream, menu = StringIO(), StringIO()
        with patch("builtins.input", side_effect=answers), redirect_stdout(stream), redirect_stderr(menu):
            result = cli.main(["configure", "--workspace", str(self.home), "--pick-models", *flags])
        self.assertEqual(result, expected, menu.getvalue())
        if not result:
            self.assertEqual(json.loads(stream.getvalue()), self.store.config())
        return menu.getvalue()

    def test_cli_selects_separate_models_and_levels_preserving_budgets(self):
        menu = self.pick(["1", "3", "2", "2"])
        self.assertIn("custom", menu)
        self.assertIn("API 未列出", menu)
        config = self.store.config()
        self.assertEqual(settings.model_for(config, "write"), ("alpha", "custom"))
        self.assertEqual(settings.model_for(config, "referee"), ("beta", "other"))
        self.assertEqual(config["budget"], self.config["budget"])
        self.assertEqual(config["prices_per_million"], self.config["prices_per_million"])

    def test_cli_distinguishes_inherit_omission_and_literal_none(self):
        os.environ.update(OPENAI_MODEL="alpha", OPENAI_REASONING_EFFORT="custom")
        self.pick(["0", "2", "0", "0"])
        self.assertEqual(settings.model_for(self.store.config(), "write"), ("alpha", "none"))
        self.assertEqual(settings.model_for(self.store.config(), "referee"), ("alpha", "none"))
        self.pick(["", "0", "3", "1"])
        self.assertEqual(settings.model_for(self.store.config(), "write"), ("alpha", "custom"))
        self.assertEqual(settings.model_for(self.store.config(), "referee"), ("alpha-v2", None))

    def test_picker_never_partially_writes_or_overwrites_newer_config(self):
        before = self.store.stamp()
        self.pick(["1", "3", "q"], "--max-calls", "14", expected=1)
        self.pick(["9"], expected=1)
        self.pick([EOFError], expected=1)
        self.pick(["1", "3", "2", "0"], expected=1)
        self.pick(["", "", "", ""])
        self.assertEqual(self.store.stamp(), before)

        def concurrent_input():
            self.configure(max_revisions=8)
            return ""

        self.assertIn("已改变", self.pick(concurrent_input, "--max-calls", "10", expected=1))
        self.assertEqual(self.store.config(), self.config)

    def test_headless_configure_and_status_never_query_catalog(self):
        self.pick([], "--model", "arg", expected=1)
        args = ["--workspace", str(self.home)]
        for action in (["configure", *args, "--model", "scripted"], ["status", *args]):
            cli.execute(cli.parser().parse_args(action))
        self.assertEqual(self.store.config()["model"], "scripted")
        self.local.assert_not_called()
        self.remote.assert_not_called()
