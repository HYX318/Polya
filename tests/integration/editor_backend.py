"""Run the actual HTTP handler over pipes for the headless editor test."""

import json
import os
import shutil
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from polya.api.application import Application
from polya.api.server import Handler
from polya.review.polishing import SKILL_FILES

from tests import ROOT
from tests.fixtures.http import InMemoryConnection
from tests.fixtures.polish import accepted_review, rejection

SAMPLE = ROOT / "examples/uniform-limit"


def model_fixture(key, body, cancelled, timeout):
    fmt = body["text"]["format"]
    assert key == "test-only" and fmt["name"] in {"polish", "polish_review"}
    assert "tools" not in body and "fixture:SKILL.md" in body["input"]
    packet = json.loads(body["input"].rsplit("\n", 1)[1])
    parts = packet.get("targets") or packet.get("passages")
    if len(parts) == 1 and parts[0]["path"] == "独立.tex":
        assert not packet["context"] and "step.tex" not in body["input"]
        if fmt["name"] == "polish":
            text = parts[0]["text"].replace("It is clear that the function", "The function")
            answer = dict(edits=[dict(id=parts[0]["id"], text=text)])
        else:
            assert "The function is continuous." in parts[0]["after"]
            answer = accepted_review(packet, fmt["schema"])
    elif len(parts) == 1 and parts[0]["path"] == "step.tex":
        assert "closed subset" in packet["context"]["main.tex"]
        assert "Since" in parts[0]["text"] and "closed subset" not in parts[0]["text"]
        assert "独立.tex" not in body["input"]
        answer = dict(edits=[])
    elif fmt["name"] == "polish_review":
        assert "repair" not in packet and "retry" not in packet
        assert not any(k in body for k in ("conversation", "previous_response_id"))
        assert "Uniform limit theorem" in packet["context"]["main.tex"]
        (part,) = packet["passages"]
        if "outside a neighborhood" in part["after"]:
            answer = rejection(packet, fmt["schema"], "in a neighborhood", "outside a neighborhood", "scope")
        else:
            assert (SAMPLE / "after.tex").read_text().strip() == part["after"]
            assert "outside a neighborhood" not in body["input"]
            answer = accepted_review(packet, fmt["schema"])
    elif len(packet["targets"]) == 1:
        (part,) = packet["targets"]
        assert "Uniform limit theorem" in packet["context"]["main.tex"]
        assert "fundamental estimate" in part["text"]
        if "repair" in packet:
            assert packet["repair"]["findings"][0]["check"] == "scope"
            text = (SAMPLE / "after.tex").read_text()
        else:
            text = part["text"].replace("in a neighborhood", "outside a neighborhood")
        answer = dict(edits=[dict(id=part["id"], text=text)])
    else:
        assert [t["path"] for t in packet["targets"]] == ["main.tex", "step.tex", "main.tex"]
        assert "compact" in packet["targets"][1]["text"]
        answer = dict(edits=[])
    message = dict(type="message", role="assistant", content=[dict(type="output_text", text=json.dumps(answer))])
    return 200, dict(status="completed", output=[message])


def serve():
    # Never read a project .env or call a model from this fixture.
    calls = []

    def fail_once(key, body, cancelled, timeout):
        calls.append(body["input"])
        if len(calls) == 1:
            raise RuntimeError("模拟连接中断")
        if len(calls) == 2:
            assert calls[0] == calls[1], "Retry changed the proof, context or skill"
        return model_fixture(key, body, cancelled, timeout)

    with TemporaryDirectory() as tmp, patch("polya.providers.openai_api._post", fail_once):
        skill = Path(tmp) / "math-writing"
        (skill / "references").mkdir(parents=True)
        for name in SKILL_FILES:
            (skill / name).write_text("fixture:" + name)
        os.environ.update(
            POLYA_PROVIDER="openai",
            OPENAI_API_KEY="test-only",
            OPENAI_MODEL="fixture",
            POLYA_MATH_WRITING_SKILL=str(skill),
        )
        app = Application(Path(tmp) / "data")
        paper = Path(tmp).resolve() / "personal-copy"
        paper.mkdir()
        shutil.copyfile(SAMPLE / "main.tex", paper / "main.tex")
        app.register(str(paper))
        proof = Path(tmp).resolve() / "proof-only"
        proof.mkdir()
        (proof / "main.tex").write_text(r"""\documentclass{article}
\begin{document}
\begin{proof}
Let $K$ be a closed subset of $[0,1]$.
\input{step}
\end{proof}
\end{document}
""")
        (proof / "step.tex").write_text("Since $[0,1]$ is compact, so is $K$.")
        fragment = proof / "独立.tex"
        fragment.write_text(r"\begin{proof}It is clear that the function is continuous.\end{proof}")
        app.register(str(proof))
        server = SimpleNamespace(app=app, server_address=("127.0.0.1", 8765))
        for line in sys.stdin:
            url, method, token, body = json.loads(line)
            if method == "POST" and url.endswith("/tasks"):
                assert json.loads(body)["provider"] in {"demo", "openai"}
            if url == "/api/workspaces" and method == "POST":
                assert json.loads(body)["path"] in (
                    str(app.dini_example),
                    str(app.example),
                    str(paper),
                    str(proof),
                    str(fragment),
                )
            data = body.encode()
            headers = [
                f"{method} {url} HTTP/1.1",
                "Host: localhost:8765",
                "Connection: close",
                f"Content-Length: {len(data)}",
                "Cookie: polya=" + app.token,
                "X-Polya-Token: " + token,
            ]
            conn = InMemoryConnection(("\r\n".join(headers) + "\r\n\r\n").encode() + data)
            with patch("polya.api.application.choose_workspace_path", return_value=str(fragment)):
                Handler(conn, ("127.0.0.1", 43210), server)
            head, raw = conn.output.getvalue().split(b"\r\n\r\n", 1)
            print(json.dumps([int(head.split()[1]), json.loads(raw)]), flush=True)


if __name__ == "__main__":
    serve()
