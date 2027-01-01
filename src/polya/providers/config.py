"""Configuration shared by the editor and the batch review command."""

import os
import shlex

from polya.core.paths import ROOT


def load_project_env(path=ROOT / ".env"):
    """Load only Pólya's model settings. Exported environment variables take precedence."""
    if not path.is_file():
        return
    proxy_keys = {"HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"}
    keys = {
        "POLYA_PROVIDER",
        "POLYA_MATH_WRITING_SKILL",
        "POLYA_APPLIED_MATH_WRITING_SKILL",
        "OPENAI_API_KEY",
        "OPENAI_MODEL",
        "OPENAI_REASONING_EFFORT",
        "OPENAI_REVIEW_MODEL",
        "OPENAI_REVIEW_REASONING_EFFORT",
    } | proxy_keys
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        key, separator, value = line.strip().partition("=")
        key = key.strip()
        if not separator or key not in keys or key in os.environ or (key in proxy_keys and key.lower() in os.environ):
            continue
        try:
            words = shlex.split(value, comments=True)
        except ValueError:
            raise ValueError(f".env 第 {line_no} 行的引号未闭合。") from None
        if len(words) > 1:
            raise ValueError(f".env 第 {line_no} 行需要一个配置值。")
        os.environ[key] = words[0] if words else ""


def configured_provider():
    provider = os.getenv("POLYA_PROVIDER", "codex").strip().lower()
    if provider not in ("codex", "openai"):
        raise ValueError("POLYA_PROVIDER 请选择 openai 或 codex。")
    return provider


def api_settings():
    model = os.getenv("OPENAI_MODEL", "").strip()
    if not model:
        raise ValueError("请为 OPENAI_MODEL 设置官方模型 ID。")
    effort = os.getenv("OPENAI_REASONING_EFFORT", "medium").strip()
    return model, effort or None


def review_settings():
    """Use the same OpenAI account. A separate model is optional."""
    model, effort = api_settings()
    reviewer = os.getenv("OPENAI_REVIEW_MODEL", "").strip() or model
    level = os.getenv("OPENAI_REVIEW_REASONING_EFFORT")
    return reviewer, effort if level is None else level.strip() or None
