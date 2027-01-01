"""Read Codex picker and subscription metadata. No thread, turn, prompt or research input."""

import json
import os
import selectors
import shutil
import signal
import subprocess
import tempfile
import time
from contextlib import suppress
from pathlib import Path

MAX_BYTES = 4 << 20


def client_environment():
    """Share network settings with exec, never API keys, endpoints or parent thread IDs."""
    allowed = (
        "HOME",
        "PATH",
        "CODEX_HOME",
        "TMPDIR",
        "LANG",
        "SSL_CERT_FILE",
        "CODEX_CA_CERTIFICATE",
        "HTTPS_PROXY",
        "HTTP_PROXY",
        "NO_PROXY",
        "ALL_PROXY",
        "https_proxy",
        "http_proxy",
        "no_proxy",
        "all_proxy",
    )
    return {key: os.environ[key] for key in allowed if key in os.environ}


class LoginRequired(RuntimeError):
    """The CLI isn't using a ChatGPT account."""


class CatalogDisconnected(RuntimeError):
    """The local directory process stopped responding before completing the exchange."""


def _limits(result):
    """Expose only the Codex windows, never identities, credit balances or reset grants."""
    buckets = result.get("rateLimitsByLimitId")
    codex = buckets.get("codex") if isinstance(buckets, dict) else None
    if codex is None:
        codex = result.get("rateLimits")
    if not isinstance(codex, dict) or codex.get("limitId") not in (None, "codex"):
        return []
    windows = []
    for key in ("primary", "secondary"):
        item = codex.get(key)
        if not isinstance(item, dict):
            continue
        used, duration, reset = item.get("usedPercent"), item.get("windowDurationMins"), item.get("resetsAt")
        if (
            type(used) in (int, float)
            and 0 <= used <= 100
            and type(duration) is int
            and 0 < duration < 2**31
            and type(reset) is int
            and 0 < reset < 253402300800
        ):
            windows.append(dict(used_percent=used, window_minutes=duration, resets_at=reset))
    return windows


def _visible(rows, *, cached=False):
    """Project only picker metadata. In particular, a cache contains full prompt templates."""
    for row in rows:
        if not isinstance(row, dict) or row.get("hidden") or (cached and row.get("visibility") != "list"):
            continue
        model = row.get("slug") if cached else row.get("model") or row.get("id")
        if not isinstance(model, str) or not model.strip():
            continue
        name = row.get("display_name" if cached else "displayName")
        default = row.get("default_reasoning_level" if cached else "defaultReasoningEffort")
        levels = row.get("supported_reasoning_levels" if cached else "supportedReasoningEfforts")
        choices = []
        for item in levels if isinstance(levels, list) else ():
            if isinstance(item, dict):
                effort = item.get("effort" if cached else "reasoningEffort")
                description = item.get("description")
                if isinstance(effort, str) and effort:
                    choices.append(
                        dict(reasoningEffort=effort, description=description if isinstance(description, str) else "")
                    )
        yield dict(
            id=model,
            model=model,
            displayName=name if isinstance(name, str) and name else model,
            hidden=False,
            isDefault=row.get("isDefault") is True,
            supportedReasoningEfforts=choices,
            defaultReasoningEffort=default if isinstance(default, str) else None,
        )


def cached_models():
    """Read a bounded local snapshot, with no process startup, account lookup or network."""
    try:
        path = Path(os.environ.get("CODEX_HOME") or "~/.codex").expanduser() / "models_cache.json"
        if path.is_symlink() or not path.is_file():
            return []
        with path.open("rb") as stream:
            raw = stream.read(MAX_BYTES + 1)
        data = json.loads(raw) if len(raw) <= MAX_BYTES else None
    except (OSError, ValueError, RecursionError, RuntimeError):
        return []
    if not isinstance(data, dict) or not isinstance(data.get("models"), list):
        return []
    return list(_visible(data["models"], cached=True))


def _exchange(process, timeout, *, subscription=False):
    deadline = time.monotonic() + timeout
    remaining = MAX_BYTES
    pending = bytearray()

    def send(**message):
        process.stdin.write(json.dumps(message).encode() + b"\n")
        process.stdin.flush()

    def receive(request_id):
        nonlocal remaining
        while True:
            seconds = deadline - time.monotonic()
            if seconds <= 0:
                raise CatalogDisconnected("读取 Codex 模型目录超时。")
            if b"\n" not in pending:
                if not selector.select(seconds):
                    raise CatalogDisconnected("读取 Codex 模型目录超时。")
                chunk = os.read(process.stdout.fileno(), 65536)
                if not chunk:
                    raise CatalogDisconnected("Codex 模型目录连接已中断。")
                remaining -= len(chunk)
                if remaining < 0:
                    raise RuntimeError("Codex 模型目录响应过大。")
                pending.extend(chunk)
                continue
            line, _, rest = pending.partition(b"\n")
            pending[:] = rest
            message = json.loads(line)
            if not isinstance(message, dict):
                raise ValueError()
            # Ignore unrelated notifications, never reflect their contents.
            if "method" in message or message.get("id") != request_id:
                continue
            if "error" in message or not isinstance(message.get("result"), dict):
                raise RuntimeError("Codex 未能返回模型目录。请检查本机 CLI 版本与配置。")
            return message["result"]

    with selectors.DefaultSelector() as selector:
        selector.register(process.stdout, selectors.EVENT_READ)
        send(id=0, method="initialize", params={"clientInfo": {"name": "polya", "version": "1.0.0"}})
        receive(0)
        send(method="initialized", params={})
        if subscription:
            send(id=1, method="account/read", params={"refreshToken": False})
            auth = receive(1)
            account = auth.get("account")
            if (
                not isinstance(account, dict)
                or account.get("type") != "chatgpt"
                or auth.get("requiresOpenaiAuth") is False
            ):
                raise LoginRequired("请在本机运行 codex login 并选择使用 ChatGPT 登录。")
            del account, auth
        models, cursors = [], set()
        params = {"limit": 100, "includeHidden": False}
        for page in range(1, 65):
            request_id = page + int(subscription)
            send(id=request_id, method="model/list", params=params)
            result = receive(request_id)
            if not isinstance(result.get("data"), list):
                raise ValueError()
            models.extend(_visible(result["data"]))
            cursor = result.get("nextCursor")
            if cursor is None:
                if not subscription:
                    return models
                # Older clients may lack rateLimits/read. A missing rate window
                # must not cause the picker to fall back to unverified models.
                try:
                    send(id=request_id + 1, method="account/rateLimits/read")
                    return models, _limits(receive(request_id + 1))
                except (OSError, ValueError, RuntimeError):
                    return models, []
            if not isinstance(cursor, str) or not cursor or len(json.dumps(cursor)) > 2048 or cursor in cursors:
                raise ValueError()
            cursors.add(cursor)
            params["cursor"] = cursor
    raise RuntimeError("Codex 模型目录分页过多。")


def _query(timeout, *, subscription):
    executable = shutil.which("codex")
    if not executable:
        raise RuntimeError("未找到本机 Codex CLI。")
    env = client_environment()
    command = [executable]
    if subscription:
        # Keep a local custom provider out of the subscription picker.
        command.extend(["-c", 'model_provider="openai"'])
    command.extend(["app-server", "--listen", "stdio://"])
    try:
        with (
            tempfile.TemporaryDirectory(prefix="polya-catalog-") as cwd,
            subprocess.Popen(
                command,
                cwd=cwd,
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            ) as process,
        ):
            try:
                return _exchange(process, timeout, subscription=subscription)
            finally:
                with suppress(BrokenPipeError):
                    process.stdin.close()
                try:
                    process.wait(timeout=0.25)
                except subprocess.TimeoutExpired:
                    # The npm launcher can have a separate native app-server child.
                    with suppress(ProcessLookupError):
                        os.killpg(process.pid, signal.SIGKILL)
    except (OSError, ValueError, RecursionError, subprocess.SubprocessError):
        raise RuntimeError("无法读取 Codex 模型目录。请检查本机 CLI 版本与配置。") from None


def list_models(*, timeout=8):
    return _query(timeout, subscription=False)


def subscription_catalog(*, timeout=8):
    """Return (model rows, rate windows) only after checking the active account type."""
    return _query(timeout, subscription=True)
