"""A single ephemeral, ChatGPT-authenticated Codex CLI turn per research request."""

import json
import os
import re
import shutil
import signal
import subprocess
from contextlib import suppress
from pathlib import Path
from tempfile import TemporaryDirectory

from polya.core.errors import Problem, must
from polya.core.schema import validate
from polya.providers.codex import DISABLE, isolated_codex_command
from polya.research import settings
from polya.research.charges import normalized_usage
from polya.research.codex_catalog import client_environment
from polya.research.store import read_object

LOGIN = "请运行 codex login，选择使用 ChatGPT 登录。无法确认订阅登录，已停止。"
UPGRADE = "无法使用隔离的 Codex CLI。请检查本机安装、版本和权限。"


def _run(command, root, env, timeout, payload=None):
    try:
        with subprocess.Popen(
            command,
            cwd=root,
            env=env,
            start_new_session=True,
            stdin=subprocess.PIPE if payload is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        ) as process:
            try:
                out, err = process.communicate(payload, timeout=timeout)
            except BaseException as exc:
                # The CLI may have a launcher parent and a separate native child.
                with suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
                out, err = process.communicate()
                if isinstance(exc, subprocess.TimeoutExpired) and payload is not None:
                    # A terminal usage event may already have been emitted
                    # before a launcher stalled. Never adopt a timed-out reply.
                    return None, out, err
                raise
            return process.returncode, out, err
    except subprocess.TimeoutExpired:
        raise Problem(
            504, f"本机 Codex CLI 检查超时（{timeout:g} 秒），尚未发送研究内容。请检查 CLI 后恢复。"
        ) from None
    except (OSError, subprocess.SubprocessError):
        raise Problem(503, UPGRADE) from None


def _authenticated(root):
    binary = shutil.which("codex")
    must(binary, UPGRADE, 503)
    binary = os.path.abspath(binary)
    env = client_environment()
    status, out, err = _run([binary, "login", "status"], root, env, 5)
    # The exit code alone is also 0 for an API key. Never log either stream:
    # even status output for a different login method can contain a key prefix.
    lines = [line.strip().lower() for line in (out + b"\n" + err).splitlines()]
    logins = [line for line in lines if line.startswith(b"logged in")]
    must(status == 0 and logins == [b"logged in using chatgpt"], LOGIN, 403)
    return binary, env


def check_login():
    """Offline account check, without inspecting or copying the credential store."""
    with TemporaryDirectory(prefix="polya-login-") as directory:
        _authenticated(directory)


def _failure(events, err):
    # Never classify on thread IDs, token counts or generated manuscript text.
    diagnostics = [err[-8192:].decode(errors="replace")]
    for event in events:
        if event.get("type") in ("error", "turn.failed"):
            error = event.get("error", event)
            if isinstance(error, dict):
                diagnostics.extend(str(error.get(key, "")) for key in ("message", "code"))
    text = "\n".join(diagnostics).lower()
    if re.search(r"(?:usage|rate)[ _]limit|quota|\b429\b|out of credits", text):
        return Problem(429, "Codex 订阅额度或速率受限。请在 Codex 查看重置时间，额度恢复后再继续。")
    if re.search(r"unauthorized|\b401\b|login|authenticat", text):
        return Problem(403, LOGIN)
    if any(term in text for term in ("unknown field", "unexpected argument", "unknown feature")):
        return Problem(503, UPGRADE)
    return Problem(502, "Codex 订阅调用未完成。请检查登录状态、模型权限、推理级别和网络。")


def _turn(status, out, err, on_usage, *, timeout):
    """Accept one completed, tool-free turn. Settle usage before trusting its content."""
    events = []
    invalid = False
    for line in out.splitlines():
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except (ValueError, RecursionError):
            invalid = True
            continue
        if isinstance(event, dict):
            events.append(event)
        else:
            invalid = True
    kinds = [e.get("type") for e in events]
    terminal = [e for e in events if e.get("type") in ("turn.completed", "turn.failed")]
    usage = normalized_usage(terminal[0].get("usage")) if len(terminal) == 1 else None
    if usage is not None and on_usage is not None:
        on_usage(usage)
    if status is None:
        note = "已收到用量回执。" if usage is not None else "实际用量未知，保留本次 token 预留。"
        raise Problem(
            504,
            f"Codex CLI 超时，已达到单次请求上限 {timeout:g} 秒，未采纳结果。{note}"
            "请在「模型与预算」调整请求超时（timeout_seconds）或推理级别后恢复。"
            "重试会从当前检查点发起新调用。",
        )
    if status or "turn.failed" in kinds or "error" in kinds:
        raise _failure(events, err)
    must(
        not invalid
        and kinds[:2] == ["thread.started", "turn.started"]
        and kinds[-1] == "turn.completed"
        and len(terminal) == 1,
        "Codex 返回的会话或完成事件不完整，已暂停。",
        502,
    )
    for event in events[2:-1]:
        item = event.get("item")
        must(
            event.get("type") in ("item.started", "item.updated", "item.completed")
            and isinstance(item, dict)
            and item.get("type") in ("agent_message", "reasoning"),
            "Codex 返回了未授权的工具或意外事件，未采纳本次结果。",
            502,
        )
    must(usage is not None, "Codex 未返回有效的 token 用量，已保留本次预留。", 502)
    return usage


def call(role, prompt, schema, *, model, reasoning_effort=None, timeout=300, on_usage=None):
    """Use the local CLI only. No previous thread, implicit model or fallback transport."""
    must(
        role in settings.ROLES
        and settings.model_id(model)
        and (reasoning_effort is None or settings.valid_effort(reasoning_effort)),
        "请检查 Codex 角色、模型和推理级别。",
        403,
    )
    with TemporaryDirectory(prefix="polya-codex-") as directory:
        root = Path(directory)
        binary, env = _authenticated(root)
        status, out, _ = _run([binary, "features", "list"], root, env, 5)
        available = set(re.findall(r"^([a-z0-9_]+)\s", out.decode(errors="replace"), re.M))
        must(not status and "shell_tool" in available, UPGRADE, 503)
        restricted = (*DISABLE, "js_repl", "shell_snapshot", "skill_mcp_dependency_install")
        overrides = ['forced_login_method="chatgpt"', 'model_provider="openai"']
        if reasoning_effort:
            overrides.append("model_reasoning_effort=" + json.dumps(reasoning_effort))
        spec, output = root / "schema.json", root / "response.json"
        spec.write_text(json.dumps(schema), encoding="utf8")
        command = isolated_codex_command(
            binary,
            [k for k in restricted if k in available],
            spec,
            output,
            overrides=overrides,
            options=["--no-subagents", "--model", model],
        )
        status, out, err = _run(command, root, env, timeout, prompt.encode("utf8"))
        usage = _turn(status, out, err, on_usage, timeout=timeout)
        try:
            result = read_object(output)
            validate(result, schema)
        except (Problem, ValueError, RecursionError):
            raise ValueError("Codex 返回的结构化结果缺失或不符合要求。") from None
        return result, usage
