"""Read-only model discovery shared by Pólya's CLI and web settings.

The CLI describes its picker. Only the user's own API key can establish API
catalog visibility. Neither list establishes that a research request will work.
"""

import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from polya.core.contracts.research import ResearchModelCatalog
from polya.core.errors import must
from polya.providers import openai_api
from polya.research import codex_catalog, settings


def defaults():
    """Expose only validated, non-secret selectors, preserving unset vs empty."""
    result = settings.model_defaults()
    for key, value in result.items():
        if key.endswith("model"):
            if not settings.model_id(value):
                result[key] = ""
        elif not settings.valid_effort(value):
            result[key] = None
    return result


def _cli(offline):
    if not offline:
        try:
            return codex_catalog.list_models(), "live"
        except RuntimeError:
            pass
    entries = codex_catalog.cached_models()
    return entries, "cache" if entries else "unavailable"


def _api(offline):
    if offline:
        return None, "离线模式，未查询 API 目录。"
    if not os.getenv("OPENAI_API_KEY", "").strip():
        return None, "未配置 OPENAI_API_KEY，无法核对 API 目录。"
    try:
        return openai_api.list_models(), None
    except RuntimeError as exc:
        # Never forward external error text or a provider response to the browser.
        status = re.search(r"HTTP ([0-9]{3})\b", str(exc))
        if status:
            code = status.group(1)
            hint = {
                "401": "请检查 API 凭证。",
                "403": "请检查项目的模型目录权限。",
                "429": "请求过于频繁，请稍后刷新。",
            }.get(code, "请稍后刷新。")
            return None, f"模型目录返回 HTTP {code}。{hint}"
        return None, "未能读取 OpenAI 模型目录，请检查网络、代理和凭证后刷新。"


def _subscription(offline, notices):
    if offline:
        notices.append("离线模式，未核对 Codex 登录状态及订阅限额。")
        rows, source = _cli(True)
        return rows, source, []
    try:
        rows, windows = codex_catalog.subscription_catalog()
    except codex_catalog.LoginRequired:
        notices.append("请在本机运行 codex login 并选择使用 ChatGPT 登录。")
    except codex_catalog.CatalogDisconnected:
        notices.append("本机 Codex 目录进程中断或未及时响应。请检查 CLI 运行权限、本机数据目录和网络。")
    except RuntimeError:
        notices.append("未能确认 Codex 订阅目录。请检查本机 CLI 版本、ChatGPT 登录状态和网络后刷新。")
    else:
        if not windows:
            notices.append("当前未取得 Codex 订阅限额，请在 Codex 中核对用量。")
        return rows, "live", windows
    return [], "unavailable", []


def discover(*, offline=False, provider="openai") -> ResearchModelCatalog:
    """Query metadata only, independently of any workspace, runner or budget."""
    must(provider in ("openai", "codex"), "不支持的科研执行方式。")
    notices = []
    if provider == "codex":
        local, source, windows = _subscription(offline, notices)
        remote, issue = None, None
        selectors = dict(model="", review_model="", reasoning_effort=None, review_reasoning_effort=None)
    else:
        with ThreadPoolExecutor(max_workers=2) as pool:
            cli = pool.submit(_cli, offline)
            remote, issue = _api(offline)
            local, source = cli.result()
        selectors = defaults()
    if source == "cache":
        notices.append("使用 Codex CLI 本机缓存，模型和级别可能已变化。")
    elif source == "unavailable" and provider == "openai":
        notices.append("未取得 Codex CLI 目录，无法列出各模型的推理级别。")
    if issue:
        notices.append(issue)
    api_ids = {row["id"] for row in remote or [] if settings.model_id(row.get("id"))}
    choices = {}
    secret = os.getenv("OPENAI_API_KEY", "").strip()
    for row in local:
        model = row.get("model") or row.get("id")
        if row.get("hidden") or not settings.model_id(model) or model in choices:
            continue
        label = row.get("displayName")
        if (
            not isinstance(label, str)
            or not label.strip()
            or not label.isprintable()
            or len(label) > 120
            or "sk-" in label
            or (secret and secret in label)
        ):
            label = model
        levels = []
        for item in row.get("supportedReasoningEfforts", []):
            effort = item.get("reasoningEffort") if isinstance(item, dict) else None
            if effort and settings.valid_effort(effort) and effort not in levels:
                levels.append(effort)
        default = row.get("defaultReasoningEffort")
        choices[model] = dict(
            id=model,
            label=label,
            efforts=levels,
            default_effort=default if default in levels else None,
            cli=True,
            api=model in api_ids if remote is not None else None,
        )
    # /v1/models contains IDs, not per-model reasoning levels. Never borrow a
    # similarly named model's capabilities, including those of an alias.
    for model in sorted(api_ids - choices.keys()):
        choices[model] = dict(id=model, label=model, efforts=[], default_effort=None, cli=False, api=True)
    if not choices and (provider == "openai" or source == "live"):
        notices.append("当前目录没有可选模型。请检查配置后刷新，已保存的设置会保留。")
    result = dict(
        models=list(choices.values()),
        notices=notices,
        cli_source=source,
        api_source="live" if remote is not None else "unavailable",
        defaults=selectors,
    )
    if provider == "codex":
        result["subscription_limits"] = windows
    return result


class Catalog:
    """A short-lived, per-server cache. Concurrent tabs share one in-flight lookup."""

    def __init__(self):
        self.lock = threading.Lock()
        self.entries = {}

    def get(self, refresh=False, provider="openai"):
        must(provider in ("openai", "codex"), "不支持的科研执行方式。")
        with self.lock:
            expires, value = self.entries.get(provider, (0, None))
            if refresh or value is None or time.monotonic() >= expires:
                value = discover(provider=provider)
                ttl = 300 if value["api_source"] == "live" else 30
                self.entries[provider] = time.monotonic() + ttl, value
            return value
