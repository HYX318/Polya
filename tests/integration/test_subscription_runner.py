"""An offline research process and detached resume, with only a fixture CLI on PATH."""

import json
import subprocess
import sys
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from polya.research.store import engine_files

from tests.fixtures.research import BRIEF, PROOF, review
from tests.fixtures.scenarios import focus, propose

FAKE_CODEX = """
import json, os, sys, time
from pathlib import Path

root = Path(os.environ["CODEX_HOME"])
assert os.environ["PATH"] == str(root)
assert "OPENAI_API_KEY" not in os.environ and "CODEX_API_KEY" not in os.environ
args = sys.argv[1:]
if args == ["login", "status"]:
    print("Logged in using ChatGPT", file=sys.stderr)
elif args == ["features", "list"]:
    print("shell_tool stable true")
elif "app-server" in args:
    for line in sys.stdin:
        request = json.loads(line)
        method = request["method"]
        if method == "initialize":
            result = {"userAgent": "test"}
        elif method == "initialized":
            continue
        elif method == "account/read":
            result = {"account": {"type": "chatgpt", "email": "private@example.test"}}
        elif method == "model/list":
            result = {"data": [{"model": model, "supportedReasoningEfforts": [{"reasoningEffort": effort}]}
                               for model, effort in (("writer", "high"), ("reader", "low"))]}
        elif method == "account/rateLimits/read":
            percent = 100 if (root / "exhausted").exists() else 30
            result = {"rateLimits": {"primary": {"usedPercent": percent, "windowDurationMins": 300,
                                                 "resetsAt": int(time.time()) + 3600}}}
        else:
            raise AssertionError(method)
        print(json.dumps({"id": request["id"], "result": result}), flush=True)
else:
    assert "exec" in args and "--ephemeral" in args and "resume" not in args
    packet = json.loads(sys.stdin.read().splitlines()[-1])
    assert packet["problem"]["topic"] == "Parity"
    fields = json.loads(Path(args[args.index("--output-schema") + 1]).read_text())["properties"]
    replies = json.loads((root / "replies.json").read_text())
    key, = [name for name in replies if name in fields]
    if key in ("inspected", "result_basis"):
        assert args[args.index("--model")+1] == "reader" and 'model_reasoning_effort="low"' in args
        assert "FOCUS_REASON" not in str(packet) and "AUTHOR_SELF_EVALUATION" not in str(packet)
    else:
        assert args[args.index("--model")+1] == "writer" and 'model_reasoning_effort="high"' in args
    with (root / "turns").open("a") as log:
        print(key, file=log)
    text = json.dumps(replies[key])
    Path(args[args.index("--output-last-message") + 1]).write_text(text)
    print(json.dumps({"type": "thread.started", "thread_id": key}))
    print(json.dumps({"type": "turn.started"}))
    print(json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": text}}))
    print(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 50, "cached_input_tokens": 10,
                                                          "output_tokens": 20}}))
"""


class SubscriptionRunner(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.workspace = self.root / "job"
        # Run an unchanged snapshot of the production CLI, without the checkout's
        # .env, local account config, installed tools or any original references.
        self.engine = self.root / "engine"
        for name, data in engine_files().items():
            path = self.engine / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        (self.root / "sitecustomize.py").write_text(
            "import sys\ndef offline(event,args):\n"
            "    if event in ('socket.connect','socket.getaddrinfo'): raise AssertionError('offline only')\n"
            "sys.addaudithook(offline)\n"
        )
        self.env = dict(
            HOME=str(self.root),
            CODEX_HOME=str(self.root),
            PATH=str(self.root),
            PYTHONPATH=str(self.root),
            PYTHONUTF8="1",
            PYTHONDONTWRITEBYTECODE="1",
            OPENAI_API_KEY="",
            POLYA_PROVIDER="openai",
        )
        binary = self.root / "codex"
        binary.write_text("#!" + sys.executable + " -B\n" + FAKE_CODEX)
        binary.chmod(0o700)
        (self.root / "input.json").write_text(json.dumps(BRIEF))
        replies = dict(
            question=focus(),
            claims=propose(),
            outcome=dict(outcome="proof", derivation=PROOF, issue="", source_map=[]),
            inspected=review(dict(inspect_ids=["T"], source_ids=[], case_ids=["Z"])),
            result_basis=dict(
                result="elementary",
                result_basis="Twice an integer is even by definition.",
                method="elementary",
                method_basis="Write two explicitly as the factor.",
                comparisons=[],
                credits=[],
                decision="clear",
                source="",
                query="",
                reason="No external dependencies.",
            ),
        )
        (self.root / "replies.json").write_text(json.dumps(replies))

    def cli(self, *args, expected=0):
        proc = subprocess.run(
            [
                sys.executable,
                "-B",
                str(self.engine / "polya.py"),
                "research",
                *args,
                "--workspace",
                str(self.workspace),
            ],
            cwd=self.root,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(proc.returncode, expected, (proc.stdout, proc.stderr))
        self.assertNotIn("private@example.test", proc.stdout + proc.stderr)
        return json.loads(proc.stdout)

    def test_subscription_run_limit_pause_and_detached_resume(self):
        self.cli("init", "--brief", "input.json")
        config = self.cli(
            "configure",
            "--provider",
            "codex",
            "--model",
            "writer",
            "--review-model",
            "reader",
            "--reasoning-effort",
            "high",
            "--review-reasoning-effort",
            "low",
            "--max-tokens",
            "500000",
            "--max-calls",
            "8",
        )
        self.assertEqual(config["budget"]["max_usd"], "0")
        self.assertFalse(config["prices_per_million"])
        first = self.cli("run", "--max-steps", "2", expected=2)
        self.assertEqual((first["stage"], first["usage"]["codex_calls"]), ("plan", 1), first["reason"])
        exhausted = self.root / "exhausted"
        exhausted.touch()
        paused = self.cli("resume", "--max-steps", "1", expected=2)
        self.assertIn("重置", paused["reason"])
        self.assertEqual(paused["revision"], first["revision"])
        self.assertEqual(paused["usage"], first["usage"])
        exhausted.unlink()
        task = self.cli("resume", "--background", "--max-steps", "4")
        self.assertGreater(task["pid"], 0)
        log = self.workspace / "runner.log"
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and not log.stat().st_size:
            time.sleep(0.05)
        final = self.cli("status")
        self.assertEqual(
            (final["status"], final["stage"], final["goal_status"]), ("paused", "write", "reviewed"), log.read_text()
        )
        self.assertEqual(final["revision"], first["revision"] + 4)
        self.assertEqual(final["usage"]["codex_tokens"], 350)
        self.assertEqual(final["usage"]["codex_calls"], 5)
        self.assertEqual(final["usage"]["unknown_calls"], 0)
        self.assertEqual(
            (self.root / "turns").read_text().splitlines(),
            ["question", "claims", "outcome", "inspected", "result_basis"],
        )
        calls = self.cli("calls")
        self.assertEqual([c["role"] for c in calls], ["explore", "plan", "prove", "referee", "prior_review"])
        self.assertTrue(
            all(
                c["provider"] == "codex"
                and c["status"] == "ok"
                and c["cost_breakdown"] is None
                and c["usage"]["cached_input_tokens"] == 10
                for c in calls
            )
        )
        claim = self.cli("show")["claims"]["T"]
        self.assertEqual(claim["receipt"]["call"], calls[-2]["id"])
        self.assertEqual(claim["prior"]["call"], calls[-1]["id"])
