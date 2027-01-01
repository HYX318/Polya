"""Capabilities and isolated execution for the Codex command-line transport."""

import json
import os
import re
import shutil
import signal
import subprocess
import time
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event

from polya.core.errors import Cancelled
from polya.core.schema import validate
from polya.core.source_urls import document_url
from polya.providers.config import api_settings

DISABLE = (
    "shell_tool",
    "unified_exec",
    "view_image",
    "multi_agent",
    "apps",
    "plugins",
    "browser_use",
    "computer_use",
    "hooks",
    "code_mode",
    "multi_agent_v2",
    "memories",
)
REQUIRED = (
    "--ephemeral",
    "--ignore-user-config",
    "--ignore-rules",
    "--strict-config",
    "--output-schema",
    "--output-last-message",
    "--json",
    "--skip-git-repo-check",
)


def _probe(binary, *args):
    result = subprocess.run([binary, *args], capture_output=True, timeout=5, encoding="utf8", errors="replace")
    return result.returncode, (result.stdout + result.stderr).strip()


@lru_cache(maxsize=1)
def _capabilities(binary, period):
    info = dict(available=False, logged_in=False, version=None, search=False, reason="", flags=[])
    if not binary:
        info["reason"] = "未找到 codex。请安装 Codex CLI 并运行 codex login。"
        return info
    try:
        _, version = _probe(binary, "--version")
        info["version"] = next((s for s in version.splitlines() if s.startswith("codex-cli")), "codex")
        _, help_exec = _probe(binary, "exec", "--help")
        _, help_cli = _probe(binary, "--help")
        code, flags = _probe(binary, "features", "list")
        info["flags"] = [flag for flag in DISABLE if re.search(r"^" + flag + r"\s", flags, re.M)]
        code_login, _ = _probe(binary, "login", "status")
        info["logged_in"] = code_login == 0
        info["search"] = "--search" in help_cli
        if (
            code
            or any(x not in help_exec for x in REQUIRED)
            or "shell_tool" not in info["flags"]
            or "--no-daemon" not in help_cli
        ):
            info["reason"] = "当前 CLI 缺少隔离执行或结构化输出参数。请更新 codex。"
        elif not info["logged_in"]:
            info["reason"] = "Codex 尚未登录。请在终端运行 codex login。"
        else:
            info["available"] = True
    except (OSError, subprocess.SubprocessError):
        info["reason"] = "无法探测 Codex CLI。请检查可执行文件及登录状态后重试。"
    return info


def capabilities(provider="codex"):
    if provider == "openai":
        try:
            model, _ = api_settings()
        except ValueError as exc:
            return dict(available=False, logged_in=False, version="", search=False, reason=str(exc), flags=[])
        available = bool(os.environ.get("OPENAI_API_KEY", "").strip())
        return dict(
            available=available,
            logged_in=False,
            version=model,
            search=available,
            reason="" if available else "请在 .env 或启动环境中设置 OPENAI_API_KEY。",
            flags=[],
        )
    return _capabilities(shutil.which("codex"), int(time.monotonic() / 15)).copy()


def cli_activity(stdout):
    usage, queries, opened = None, [], set()
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except (ValueError, UnicodeError):
            continue
        if not isinstance(event, dict):
            continue
        if event.get("type") == "turn.completed":
            usage = event.get("usage")
        item = event.get("item")
        if event.get("type") != "item.completed" or not isinstance(item, dict) or item.get("type") != "web_search":
            continue
        action = item.get("action")
        if not isinstance(action, dict):
            continue
        if action.get("type") == "search":
            terms = action.get("queries")
            if not isinstance(terms, list) or not terms:
                terms = [action.get("query") or item.get("query")]
            queries.extend(q.strip() for q in terms if isinstance(q, str) and q.strip())
        elif action.get("type") in ("open_page", "open", "find_in_page"):
            urls = [action.get("url")]
            results = item.get("results")
            if isinstance(results, list):
                pages = [r for r in results if isinstance(r, dict) and not r.get("error")]
                if not pages:
                    continue
                # Page actions can use a lookup reference. The tool's returned
                # page URL can identify the PDF even if the action URL does not.
                page_urls = [p["url"] for p in pages if isinstance(p.get("url"), str)]
                if page_urls:
                    urls = page_urls
            opened.update(
                document_url(url) for url in urls if isinstance(url, str) and url.startswith(("https://", "http://"))
            )
    return usage, list(dict.fromkeys(queries)), opened


def isolated_codex_command(binary, flags, schema, output, *, search=False, overrides=(), options=()):
    """One fresh, tool-restricted CLI turn. Callers supply their own auth and environment."""
    cmd = [binary, "--no-daemon", "-a", "never"]
    for flag in flags:
        cmd.extend(("--disable", flag))
    # The model receives its immutable document packet via stdin. Even a newly introduced
    # tool that accesses the filesystem gets read access to the disposable directory only.
    for config in (
        'default_permissions="polya"',
        'permissions.polya.filesystem={":workspace_roots"="read"}',
        "permissions.polya.network.enabled=false",
        "project_doc_max_bytes=0",
        "mcp_servers={}",
        'shell_environment_policy.inherit="none"',
        'web_search="live"' if search else 'web_search="disabled"',
        *overrides,
    ):
        cmd.extend(("-c", config))
    cmd += [
        "exec",
        "--ephemeral",
        "--ignore-user-config",
        "--ignore-rules",
        "--strict-config",
        "--skip-git-repo-check",
        "--json",
        "--output-schema",
        str(schema),
        "--output-last-message",
        str(output),
        *options,
        "-",
    ]
    return cmd


def executable_call(role, prompt, cancelled: Event, timeout=300, *, output_schema):
    info = capabilities()
    if not info["available"]:
        raise RuntimeError(info["reason"])
    with TemporaryDirectory(prefix="polya-role-") as directory:
        root = Path(directory)
        schema, output = root / "schema.json", root / "response.json"
        spec = output_schema
        schema.write_text(json.dumps(spec), encoding="utf8")
        binary = shutil.which("codex")
        cmd = isolated_codex_command(binary, info["flags"], schema, output, search=role == "search")
        env_keys = (
            "HOME",
            "PATH",
            "CODEX_HOME",
            "OPENAI_API_KEY",
            "SSL_CERT_FILE",
            "LANG",
            "TMPDIR",
            "HTTPS_PROXY",
            "HTTP_PROXY",
            "NO_PROXY",
        )
        env = {key: os.environ[key] for key in env_keys if key in os.environ}
        with subprocess.Popen(
            cmd,
            cwd=root,
            env=env,
            start_new_session=True,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        ) as proc:
            deadline = time.monotonic() + timeout
            payload = prompt.encode()
            try:
                while True:
                    if cancelled.is_set():
                        raise Cancelled()
                    if time.monotonic() >= deadline:
                        raise RuntimeError("Codex 调用超时，可缩小选区后重试。")
                    try:
                        stdout, stderr = proc.communicate(input=payload, timeout=0.25)
                        break
                    except subprocess.TimeoutExpired:
                        payload = None
            finally:
                if proc.poll() is None:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    proc.communicate()
        if proc.returncode != 0 or not output.exists():
            # Never copy raw CLI stderr/stdout into a report. It can include prompt or credentials.
            lower = (stderr[-32000:] + stdout[-12000:]).decode(errors="replace").lower()
            if any(s in lower for s in ("operation not permitted", "permission denied", "read-only file system")):
                hint = "当前运行环境限制了 CLI 的文件或网络访问，请从本地终端启动服务后重试。"
            elif any(s in lower for s in ("unauthorized", "401", "login")):
                hint = "请检查 Codex 登录状态。"
            elif any(s in lower for s in ("connect", "network", "stream", "dns")):
                hint = "请检查模型服务网络连接后重试。"
            else:
                hint = "请检查 codex --version、账户额度及配置。"
            kind = {"polish": "润色稿", "polish_review": "润色复核结果"}.get(role, "报告")
            raise RuntimeError(f"Codex 未返回有效{kind}（退出码 {proc.returncode}）。{hint}")
        result = json.loads(output.read_text(encoding="utf8"))
        validate(result, spec)
        usage, observed_queries, opened = cli_activity(stdout)
        if role == "search":
            result["queries"] = observed_queries
            if not observed_queries and not opened:
                result.update(
                    search="unavailable", sources=[], summary="CLI 未提供实际检索事件，本次没有可核实的在线结果。"
                )
            else:
                for source in result["sources"]:
                    if document_url(source["url"]) not in opened and source["access"] == "full_text":
                        source.update(access="unavailable", relation="unverified")
        return result, usage
