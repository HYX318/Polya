"""In-memory HTTP server for research.integration.mjs. No TCP listener, live model or CLI child."""

import json
import os
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from polya.api.server import Handler

from tests.fixtures.desk import ResearchDeskCase
from tests.fixtures.http import InMemoryConnection

# Only the two metadata transports are replaced. No CLI process or API access.
PICKER = [
    dict(
        model="test-writer",
        displayName="Test Writer",
        defaultReasoningEffort="low",
        supportedReasoningEfforts=[dict(reasoningEffort=x) for x in ("low", "high")],
    ),
    dict(
        model="test-reader",
        displayName="Test Reader",
        defaultReasoningEffort="low",
        supportedReasoningEfforts=[dict(reasoningEffort="low")],
    ),
    dict(
        model="gpt-6.2-sol",
        displayName="Test tiered model",
        defaultReasoningEffort="low",
        supportedReasoningEfforts=[dict(reasoningEffort="low")],
    ),
    dict(
        model="gpt-6.3-astra",
        displayName="GPT-6.3-Astra",
        defaultReasoningEffort="low",
        supportedReasoningEfforts=[dict(reasoningEffort="low")],
    ),
]


class DeskFixture(ResearchDeskCase):
    def subscription(self, role, prompt, schema, **options):
        packet = json.loads(prompt.splitlines()[-1])
        self.requests.append((role, packet, {"via": "codex"}))
        usage = dict(input_tokens=100, output_tokens=25, total_tokens=125)
        options["on_usage"](usage)
        return self.reply(role, packet, schema), usage

    def reply(self, role, packet, schema):
        result = super().reply(role, packet, schema)
        if role == "explore" and "question" in schema["properties"]:
            result.update(question=packet["problem"]["goal"], obstacle="Check zero.", query="", intent="none")
        # The checkpoint serializes string keys as E1, E10, E2, ... . Only
        # E1 goes to review. Include the lemma label in E10's distinct quote.
        if role == "literature" and result["evidence"]:
            pending = dict(result["evidence"][0], relation="unverified")
            result["evidence"].extend(pending.copy() for _ in range(8))
            result["evidence"].append(dict(pending, quote="Lemma 1. " + pending["quote"]))
        return result


def serve():
    case = DeskFixture()
    try:
        case.setUp()
        case.mock("polya.research.subscription.call", side_effect=case.subscription)
        app = case.app
        case.call("DELETE", case.route, {})
        parent = case.base.resolve()
        server = SimpleNamespace(app=app, server_address=("127.0.0.1", 8765))
        print(json.dumps(dict(parent=str(parent), config=case.config)), flush=True)
        for line in sys.stdin:
            url, method, token, body = json.loads(line)
            if url in ("/api/research/create", "/api/research/open"):
                assert Path(json.loads(body)["path"]).resolve().is_relative_to(parent)
            raw = body.encode()
            headers = [
                f"{method} {url} HTTP/1.1",
                "Host: localhost:8765",
                "Connection: close",
                "Cookie: polya=" + app.token,
                "X-Polya-Token: " + token,
                f"Content-Length: {len(raw)}",
            ]
            conn = InMemoryConnection(("\r\n".join(headers) + "\r\n\r\n").encode() + raw)
            with patch("polya.api.application.choose_workspace_path", return_value=str(parent)):
                Handler(conn, ("127.0.0.1", 43210), server)
            head, data = conn.output.getvalue().split(b"\r\n\r\n", 1)
            payload = json.loads(data) if b"application/json" in head else data.decode()
            print(json.dumps([int(head.split()[1]), payload, case.roles()]), flush=True)
        case.tearDown()
    finally:
        case.doCleanups()


if __name__ == "__main__":
    which = shutil.which
    with (
        patch.dict(os.environ, OPENAI_API_KEY="", OPENAI_MODEL="", OPENAI_REVIEW_MODEL=""),
        patch("shutil.which", side_effect=lambda name: "/fixture/codex" if name == "codex" else which(name)),
        patch("polya.research.subscription.check_login"),
        patch(
            "polya.research.codex_catalog.subscription_catalog",
            return_value=(PICKER[:2], [dict(used_percent=25, window_minutes=300, resets_at=1900000000)]),
        ),
        patch("polya.research.codex_catalog.list_models", return_value=PICKER),
        patch("polya.providers.openai_api.list_models", return_value=[{"id": d["model"]} for d in PICKER]),
        patch(
            "polya.research.model_catalog.defaults",
            return_value=dict(model="", review_model="", reasoning_effort=None, review_reasoning_effort=None),
        ),
        patch("socket.create_connection", side_effect=AssertionError("no network")),
    ):
        serve()
