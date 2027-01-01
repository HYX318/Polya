"""Offline subprocess exercise of the research subscription transport."""

import json
import os
import sys
import textwrap
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from polya.core.errors import Problem
from polya.core.schema import STR, obj
from polya.research import subscription


class SubscriptionTransport(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.binary = self.home / "fixture"
        self.login = self.home / "login"
        self.login.write_text("Logged in using ChatGPT")
        self.used = []
        env = patch.dict(
            os.environ,
            HOME=temp.name,
            CODEX_HOME=temp.name,
            OPENAI_API_KEY="sk-fixture",
            CODEX_API_KEY="sk-fixture",
            CODEX_THREAD_ID="sentinel",
            OPENAI_BASE_URL="fixture",
            POLYA_PROVIDER="openai",
        )
        lookup = patch("polya.research.subscription.shutil.which", return_value=str(self.binary))
        env.start()
        self.addCleanup(env.stop)
        self.lookup = lookup.start()
        self.addCleanup(lookup.stop)

    def fake(self, operation="finish()"):
        self.binary.write_text(
            "#!"
            + sys.executable
            + " -B\n"
            + textwrap.dedent("""
            import json, os, sys, time
            from pathlib import Path
            home = Path(os.environ["CODEX_HOME"])
            assert not any(k in os.environ for k in ("OPENAI_API_KEY", "CODEX_API_KEY", "CODEX_THREAD_ID",
                                                     "OPENAI_BASE_URL", "POLYA_PROVIDER"))
            args = sys.argv[1:]
            if args == ["login", "status"]:
                assert not sys.stdin.read()
                print((home / "login").read_text(), file=sys.stderr)
                sys.exit(0)
            if args == ["features", "list"]:
                for k in ("shell_tool", "apps", "hooks", "multi_agent_v2", "memories", "new_unrelated_setting"):
                    print(k, "stable true")
                sys.exit(0)
            assert sys.stdin.read() == "synthetic private question" and args[-1] == "-"
            assert "synthetic" not in str(args)
            with (home / "executions").open("a") as log:
                print(json.dumps([str(Path.cwd()),args]),file=log)
            assert json.loads(Path(args[args.index("--output-schema")+1]).read_text())["required"] == ["text"]
            output=Path(args[args.index("--output-last-message")+1])
            def emit(kind, **data):
                print(json.dumps(dict(type=kind,**data)),flush=True)
            emit("thread.started",thread_id="opaque")
            emit("turn.started")
            emit("item.completed",item={"type":"reasoning"})
            def finish(reply='{"text":"ok"}', **usage):
                output.write_text(reply)
                emit("item.completed",item={"type":"agent_message","text":reply})
                emit("turn.completed",usage=usage or dict(input_tokens=47,cached_input_tokens=31,output_tokens=15))
            """)
            + textwrap.dedent(operation)
        )
        self.binary.chmod(0o700)

    def invoke(self, role="referee", model="reader", effort="high", timeout=4):
        return subscription.call(
            role,
            "synthetic private question",
            obj(text=STR),
            model=model,
            reasoning_effort=effort,
            timeout=timeout,
            on_usage=self.used.append,
        )

    def test_fresh_isolated_context_with_explicit_model_and_token_receipt(self):
        self.fake()
        subscription.check_login()
        reply, usage = self.invoke()
        self.assertEqual(reply, {"text": "ok"})
        self.assertEqual(usage["total_tokens"], 62)
        self.assertEqual(usage["cached_input_tokens"], 31)
        self.assertEqual(self.used, [usage])
        self.invoke("write", "writer", None)
        runs = [json.loads(line) for line in (self.home / "executions").read_text().splitlines()]
        self.assertEqual(len(runs), 2)
        self.assertNotEqual(runs[0][0], runs[1][0])
        for (path, args), model in zip(runs, ("reader", "writer")):
            self.assertFalse(Path(path).exists())
            self.assertEqual(args[args.index("--model") + 1], model)
            self.assertEqual(args[args.index("-a") + 1], "never")
            self.assertEqual(
                [v for v in args if v.startswith("model_reasoning_effort=")],
                ['model_reasoning_effort="high"'] if model == "reader" else [],
            )
            self.assertNotIn("resume", args)
            for flag in (
                "--no-daemon",
                "--ephemeral",
                "--ignore-user-config",
                "--ignore-rules",
                "--no-subagents",
                "--strict-config",
                "--json",
                "--skip-git-repo-check",
                'model_provider="openai"',
                'forced_login_method="chatgpt"',
                'web_search="disabled"',
                "mcp_servers={}",
                "permissions.polya.network.enabled=false",
                "project_doc_max_bytes=0",
            ):
                self.assertIn(flag, args)
            self.assertEqual(
                {args[i + 1] for i, v in enumerate(args) if v == "--disable"},
                {"shell_tool", "apps", "hooks", "multi_agent_v2", "memories"},
            )

    def test_login_checked_again_before_dispatch_never_uses_api_credentials(self):
        self.fake()
        subscription.check_login()
        for text in (
            "Logged in using an API key - sk-fixture",
            "",
            "Not logged in",
            "Logged in using ChatGPT\nLogged in using API key",
        ):
            self.login.write_text(text)
            with self.subTest(text=text), self.assertRaisesRegex(Problem, "ChatGPT") as cm:
                self.invoke()
            self.assertNotIn("sk-fixture", str(cm.exception))
        self.assertFalse((self.home / "executions").exists())
        self.assertFalse(self.used)
        self.lookup.return_value = None
        with self.assertRaisesRegex(Problem, "Codex CLI"):
            subscription.check_login()

    def test_schema_or_json_failure_still_reports_usage(self):
        for bad in ("malformed", '{"extra":"private"}', '{"text":"one","text":"two"}'):
            self.fake("finish(" + repr(bad) + ")")
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "结构") as cm:
                self.invoke()
            self.assertNotIn(bad, str(cm.exception))
        self.assertEqual([u["total_tokens"] for u in self.used], [62, 62, 62])

    def test_missing_or_inconsistent_usage_cannot_complete(self):
        for op in (
            "finish(output_tokens=13)",
            "finish(input_tokens=True,output_tokens=3)",
            "finish(input_tokens=3,cached_input_tokens=4,output_tokens=5)",
            "finish(input_tokens=3,output_tokens=4,total_tokens=99)",
            "finish(); finish()",
            'output.write_text(\'{"text":"ok"}\')',
        ):
            self.fake(op)
            with self.subTest(op=op), self.assertRaises(Problem):
                self.invoke()
        self.assertFalse(self.used)

    def test_forbidden_activity_and_bad_protocol_never_reach_the_author(self):
        for op in (
            'emit("item.started",item={"type":"command_execution"})',
            'emit("item.completed",item={"type":"web_search"})',
            'emit("turn.started")',
            'print("private")',
            'emit("error",message="sk-fixture")',
        ):
            self.fake(op + "\nfinish()")
            with self.subTest(op=op), self.assertRaises(Problem) as cm:
                self.invoke()
            self.assertNotIn("sk-fixture", str(cm.exception))
        self.assertEqual(len(self.used), 5)

    def test_timeout_after_receipt_charges_once_without_accepting_late_result(self):
        self.fake("finish()\ntime.sleep(10)")
        with self.assertRaisesRegex(Problem, "超时") as failure:
            self.invoke(timeout=0.5)
        self.assertEqual(failure.exception.status, 504)
        self.assertIn("已收到用量回执", str(failure.exception))
        self.assertEqual([item["total_tokens"] for item in self.used], [62])

    def test_quota_error_redacted_and_timeout_reaps_child(self):
        self.fake(
            'emit("thread.started",thread_id="01943281-7c7f-7429-bab1-ed5714301819")\n'
            'emit("turn.failed",error={"message":"unknown feature"})\nsys.exit(1)'
        )
        with self.assertRaisesRegex(Problem, "版本"):
            self.invoke()
        self.fake(
            'emit("turn.failed",error={"message":"usage limit reached: sk-fixture"})\n'
            'print("private",file=sys.stderr)\nsys.exit(1)'
        )
        with self.assertRaisesRegex(Problem, "订阅额度") as cm:
            self.invoke()
        self.assertEqual(cm.exception.status, 429)
        self.assertNotRegex(str(cm.exception), "private|fixture")
        self.fake("time.sleep(12)")
        with patch.object(subscription.subprocess, "Popen", wraps=subscription.subprocess.Popen) as spawn:
            with self.assertRaisesRegex(Problem, "超时") as failure:
                self.invoke(timeout=0.25)
        self.assertEqual(failure.exception.status, 504)
        self.assertRegex(str(failure.exception), "0.25 秒.*用量未知.*timeout_seconds.*新调用")
        self.assertTrue(spawn.call_args.kwargs["start_new_session"])
        self.assertFalse(self.used)
        for line in (self.home / "executions").read_text().splitlines():
            self.assertFalse(Path(json.loads(line)[0]).exists())
