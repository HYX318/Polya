"""Local picker protocol tests. The child is a disposable offline fixture, never Codex."""

import json
import os
import sys
import textwrap
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from polya.core.contracts.research import ResearchModelCatalog
from polya.core.errors import Problem
from polya.research import codex_catalog as catalog
from polya.research import model_catalog

from tests.fixtures.contracts import check_shape


class CatalogProtocol(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        env = patch.dict(
            os.environ,
            {
                "HOME": temp.name,
                "CODEX_HOME": temp.name,
                "OPENAI_API_KEY": "synthetic-secret",
                "OTHER_SECRET": "hidden",
            },
        )
        env.start()
        self.addCleanup(env.stop)
        self.binary = self.home / "fake-codex"
        lookup = patch("polya.research.codex_catalog.shutil.which", return_value=str(self.binary))
        self.lookup = lookup.start()
        self.addCleanup(lookup.stop)

    def fake(self, program, *, subscription=False):
        switches = ["-c", 'model_provider="openai"'] if subscription else []
        arguments = switches + ["app-server", "--listen", "stdio://"]
        self.binary.write_text(
            "#!"
            + sys.executable
            + " -B\n"
            + textwrap.dedent("""
            import json, os, sys, time
            from pathlib import Path
            assert sys.argv[1:] == EXPECTED_ARGS
            assert not {'OPENAI_API_KEY','CODEX_API_KEY','OTHER_SECRET','OPENAI_MODEL'} & os.environ.keys()
            home = Path(os.environ['CODEX_HOME'])
            assert Path.cwd() != home and not any(Path.cwd().iterdir())
            start = json.loads(input())
            assert start['method'] == 'initialize' and set(start['params']) == {'clientInfo'}
            def reply(req, **result):
                print(json.dumps(dict(id=req['id'], result=result)), flush=True)
            reply(start, userAgent='test')
            assert json.loads(input()) == {'method': 'initialized', 'params': {}}
            req = json.loads(input())
            if req['method'] == 'model/list':
                assert req['params'] == {'includeHidden': False, 'limit': 100}
            else:
                assert req['method'] == 'account/read' and req['params'] == {'refreshToken': False}
            """).replace("EXPECTED_ARGS", repr(arguments))
            + textwrap.dedent(program)
        )
        self.binary.chmod(0o700)

    def test_only_model_list_paginated_notifications_and_split_reads(self):
        self.fake("""
            print(json.dumps(dict(method='notice', params={'text':'ignored'})))
            data = [dict(model='reader', displayName='Reader', defaultReasoningEffort='new',
                         supportedReasoningEfforts=[dict(reasoningEffort='new', description='New setting')],
                         internal='hidden'), dict(model='secret', hidden=True)]
            line = json.dumps(dict(id=req['id'], result=dict(data=data, nextCursor='next')))
            print(line[:20], end='', flush=True)
            time.sleep(.01)
            print(line[20:], flush=True)
            other = json.loads(input())
            assert other['method'] == 'model/list' and other['params']['cursor'] == 'next'
            assert other['id'] != req['id']
            reply(other, data=[dict(id='writer', isDefault=True)], nextCursor=None)
            if not sys.stdin.read():
                (home / 'done').touch()
        """)
        rows = catalog.list_models()
        self.assertEqual([row["model"] for row in rows], ["reader", "writer"])
        self.assertEqual(
            rows[0]["supportedReasoningEfforts"], [{"reasoningEffort": "new", "description": "New setting"}]
        )
        self.assertEqual(rows[0]["defaultReasoningEffort"], "new")
        self.assertTrue(rows[1]["isDefault"])
        self.assertNotIn("hidden", rows[0].values())
        self.assertTrue((self.home / "done").is_file())

    def test_unavailable_corrupt_looping_and_oversized_responses_are_safe(self):
        for program in (
            "sys.exit(1)",
            "print('synthetic-secret', flush=True)",
            "print(json.dumps(dict(id=req['id'], error={'message':'synthetic-secret'})), flush=True)",
            "reply(req, data='synthetic-secret')",
            "reply(req, data=[], nextCursor='x'); reply(json.loads(input()), data=[], nextCursor='x')",
            "print('x'*2000, flush=True)",
        ):
            with self.subTest(program=program), patch.object(catalog, "MAX_BYTES", 1024):
                self.fake(program)
                with self.assertRaisesRegex(RuntimeError, "Codex") as err:
                    catalog.list_models()
                self.assertNotIn("synthetic-secret", str(err.exception))
        self.lookup.return_value = None
        with self.assertRaisesRegex(RuntimeError, "未找到"):
            catalog.list_models()

    def test_partial_line_timeout_reaps_child(self):
        self.fake("print('{', end='', flush=True); time.sleep(10)")
        with patch.object(catalog, "_exchange", wraps=catalog._exchange) as exchange:
            with self.assertRaisesRegex(RuntimeError, "超时"):
                catalog.list_models(timeout=0.5)
        process = exchange.call_args.args[0]
        self.assertIsNotNone(process.returncode)
        self.assertTrue(process.stdout.closed)

    def test_early_subscription_disconnect_is_diagnosed_without_logging_child_output(self):
        self.fake("print('private-stderr', file=sys.stderr); sys.exit(1)", subscription=True)
        with patch.object(catalog, "cached_models") as offline:
            result = model_catalog.discover(provider="codex")
        self.assertEqual(result["cli_source"], "unavailable")
        self.assertEqual(result["models"], [])
        self.assertIn("目录进程中断", result["notices"][0])
        self.assertNotIn("private-stderr", str(result))
        offline.assert_not_called()

    def test_cache_does_not_expose_internal_templates_or_start_cli(self):
        path = self.home / "models_cache.json"
        self.assertEqual(catalog.cached_models(), [])
        path.write_text("{")
        self.assertEqual(catalog.cached_models(), [])
        model = dict(
            slug="visible",
            visibility="list",
            display_name="Visible",
            default_reasoning_level="new",
            model_messages="private",
            supported_reasoning_levels=[dict(effort="new", description="explanation", other="private")],
        )
        path.write_text(
            json.dumps(
                dict(identity="private", models=[model, dict(model, slug="hidden", visibility="hide"), {}, None])
            )
        )
        rows = catalog.cached_models()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["model"], "visible")
        self.assertEqual(rows[0]["displayName"], "Visible")
        self.assertEqual(rows[0]["supportedReasoningEfforts"], [dict(reasoningEffort="new", description="explanation")])
        self.assertNotIn("private", json.dumps(rows))
        self.lookup.assert_not_called()

    def test_subscription_picker_projects_only_metadata_and_main_codex_windows(self):
        self.fake(
            """
            assert req['method'] == 'account/read'
            reply(req, account={'type':'chatgpt','email':'secret@example.com','accountId':'private'},
                  requiresOpenaiAuth=True)
            page = json.loads(input())
            assert page['method'] == 'model/list' and page['id'] != req['id']
            reply(page, data=[dict(model='writer', supportedReasoningEfforts=[dict(reasoningEffort='high')]),
                              dict(model='hidden', hidden=True)], nextCursor='next')
            other = json.loads(input())
            assert other['method'] == 'model/list' and other['params']['cursor'] == 'next'
            reply(other, data=[dict(model='reviewer', displayName='Reviewer')])
            limits = json.loads(input())
            assert limits['method'] == 'account/rateLimits/read'
            first = dict(usedPercent=12.5, windowDurationMins=300, resetsAt=1800000000, extra='private')
            second = dict(usedPercent=100, windowDurationMins=10080, resetsAt=1800100000)
            reply(limits, rateLimitsByLimitId={'codex':dict(primary=first, secondary=second),
                                               'other':dict(primary=dict(first,usedPercent=1))},
                  rateLimits=dict(primary=dict(first,usedPercent=5)), rateLimitResetCredits={'id':'private'})
            if not sys.stdin.read():
                (home / 'done').touch()
        """,
            subscription=True,
        )
        with (
            patch.dict(os.environ, CODEX_API_KEY="codex-secret", OPENAI_MODEL="private"),
            patch("polya.providers.openai_api.list_models") as api,
            patch("polya.research.settings.model_defaults") as defaults,
        ):
            data = model_catalog.discover(provider="codex")
            api.assert_not_called()
            defaults.assert_not_called()
        self.assertTrue((self.home / "done").is_file())
        self.assertEqual((data["cli_source"], data["api_source"]), ("live", "unavailable"))
        check_shape(ResearchModelCatalog, data)
        self.assertEqual(
            data["subscription_limits"],
            [
                dict(used_percent=12.5, window_minutes=300, resets_at=1800000000),
                dict(used_percent=100, window_minutes=10080, resets_at=1800100000),
            ],
        )
        self.assertEqual([r["id"] for r in data["models"]], ["writer", "reviewer"])
        self.assertEqual(data["models"][0]["efforts"], ["high"])
        self.assertTrue(all(m["cli"] and m["api"] is None for m in data["models"]))
        self.assertFalse(any(data["defaults"].values()))
        self.assertEqual(data["notices"], [])
        self.assertNotRegex(json.dumps(data), "secret|private|hidden")

    def test_subscription_requires_chatgpt_and_never_resurrects_cache_or_api(self):
        for account in (None, {"type": "apiKey"}, {"type": "amazonBedrock"}, {"type": "unknown"}):
            with self.subTest(account=account):
                self.fake(
                    f"""
                    reply(req, account={account!r}, requiresOpenaiAuth=True)
                    if sys.stdin.read():
                        (home / 'unexpected').touch()
                """,
                    subscription=True,
                )
                with (
                    patch("polya.providers.openai_api.list_models") as api,
                    patch.object(catalog, "cached_models") as cache,
                ):
                    data = model_catalog.discover(provider="codex")
                    api.assert_not_called()
                    cache.assert_not_called()
                self.assertEqual(data["cli_source"], "unavailable")
                self.assertEqual(data["models"], [])
                self.assertIn("codex login", data["notices"][0])
                self.assertFalse((self.home / "unexpected").exists())

    def test_limit_errors_leave_models_visible_without_account_details(self):
        self.fake(
            """
            reply(req, account={'type':'chatgpt'})
            reply(json.loads(input()), data=[dict(model='writer')])
            limits = json.loads(input())
            print(json.dumps(dict(id=limits['id'], error={'message':'private'})), flush=True)
        """,
            subscription=True,
        )
        data = model_catalog.discover(provider="codex")
        self.assertEqual(data["cli_source"], "live")
        self.assertEqual(data["subscription_limits"], [])
        self.assertIn("限额", data["notices"][0])
        self.assertNotIn("private", json.dumps(data))
        window = dict(usedPercent=0, windowDurationMins=60, resetsAt=2000000000)
        self.assertEqual(
            catalog._limits(dict(rateLimits=dict(primary=window))),
            [dict(used_percent=0, window_minutes=60, resets_at=2000000000)],
        )
        for invalid in (
            dict(usedPercent=True),
            dict(usedPercent=float("nan")),
            dict(usedPercent=121),
            dict(resetsAt=None),
            dict(resetsAt=10**15),
            dict(windowDurationMins="x"),
        ):
            self.assertEqual(catalog._limits(dict(rateLimits=dict(primary=dict(window, **invalid)))), [])
        self.assertEqual(catalog._limits(dict(rateLimits=dict(limitId="other", primary=window))), [])

    def test_subscription_offline_and_separate_provider_caches(self):
        with (
            patch.object(catalog, "subscription_catalog", return_value=([dict(model="sub")], [])) as live,
            patch.object(catalog, "list_models", return_value=[]) as local,
            patch.object(catalog, "cached_models", return_value=[dict(model="cached")]),
            patch("polya.providers.openai_api.list_models", return_value=[dict(id="remote")]) as api,
        ):
            result = model_catalog.discover(provider="codex", offline=True)
            self.assertEqual(result["cli_source"], "cache")
            self.assertEqual(result["models"][0]["id"], "cached")
            service = model_catalog.Catalog()
            with self.assertRaises(Problem):
                service.get(provider="typo")
            self.assertEqual(service.get(provider="codex")["models"][0]["id"], "sub")
            self.assertEqual(service.get(provider="codex")["models"][0]["id"], "sub")
            live.assert_called_once_with()
            api.assert_not_called()
            local.assert_not_called()
            self.assertEqual(service.get()["models"][0]["id"], "remote")
            live.side_effect = RuntimeError("private")
            result = service.get(provider="codex", refresh=True)
            self.assertEqual(result["models"], [])
            self.assertNotIn("private", json.dumps(result))
            self.assertEqual(service.get()["models"][0]["id"], "remote")
            api.assert_called_once_with()
