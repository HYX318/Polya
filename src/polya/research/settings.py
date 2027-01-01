"""Explicit permissions and unit prices. A new workspace cannot spend anything."""

import os
import re
from decimal import ROUND_CEILING, Decimal, InvalidOperation
from pathlib import Path

from polya.core.errors import Problem, must
from polya.core.paths import RESOURCES
from polya.manuscript.analysis import masked, math_regions
from polya.research.pricing import STANDARD_PRICES
from polya.review import polishing

REVIEWERS = {"source_review", "referee", "prior_review", "paper_review", "polish_review"}
ROLES = REVIEWERS | {"catalogue", "literature", "explore", "plan", "prove", "write", "polish", "probe"}
LITERATURE_MODES = ("on_demand", "exhaustive")
PROVIDERS = ("openai", "codex")
IDENTIFIER = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,47}")
MODEL = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,150}")


def _contains_key(value):
    key = os.getenv("OPENAI_API_KEY", "").strip()
    return bool(key and key in value)


def model_id(value):
    return (
        isinstance(value, str)
        and MODEL.fullmatch(value)
        and not re.search(r"(?:^|[:.])sk-", value)
        and not _contains_key(value)
    )


def valid_effort(value):
    return isinstance(value, str) and re.fullmatch("[a-z_]{0,32}", value) and not _contains_key(value)


def default_settings():
    return {
        "provider": "openai",
        "model": "",
        "reasoning_effort": None,
        "review_model": "",
        "review_reasoning_effort": None,
        "budget": {"max_calls": 0, "max_tokens": 0, "max_usd": "0"},
        "stage_budgets": {},
        "prices_per_million": {},
        "max_output_tokens": 8192,
        "stage_output_tokens": {},
        "timeout_seconds": 900,
        "concurrency": 1,
        "max_revisions": 2,
        "tools": {"arxiv": False, "crossref": False, "download_arxiv": False, "share_arxiv": False, "compile": False},
        "literature_mode": "on_demand",
        "public_queries": [],
        "results_per_query": 3,
    }


def brief(topic, goal, background="", constraints=(), applied=False):
    return dict(
        topic=topic,
        goal=goal,
        background=background,
        constraints=list(constraints),
        assumptions={},
        definitions={},
        notation={},
        cases={},
        preferences="",
        applied=applied,
        target_tex="",
        missing=[],
    )


# Start and end at TeX token boundaries. Skip prose inside displays, including
# nested groups. This is a literal check, not a test of mathematical equivalence.
_MATH_TOKEN = re.compile(
    r"(?P<prose>\\(?:text(?:it|bf|normal|rm|up|sc)?|emph|intertext|mbox|label|ref|eqref|cite)\s*\{)"
    r"|\\(?:[a-zA-Z@]+|.)|.",
    re.S,
)


def _model_occurs(math, formula):
    if formula not in math:
        return False
    depth = 0
    ends_in_command = re.search(r"\\[a-zA-Z@]+$", formula)
    for token in _MATH_TOKEN.finditer(math):
        if token.lastgroup == "prose" or (depth and token[0] == "{"):
            depth += 1
        elif depth:
            if token[0] == "}":
                depth -= 1
        elif math.startswith(formula, token.start()):
            end = token.start() + len(formula)
            if not ends_in_command or not re.match(r"[a-zA-Z@]", math[end : end + 1]):
                return True
    return False


_LOCK_HINT = (
    "model_tex 只接受单行 LaTeX 公式，例如 f(t,x,u)。请把周期性等文字条件完整移到研究约束，核对研究范围后再保存。"
)


def _formula_only(value):
    """Reject prose at the input boundary. This does not prove an expression is meaningful."""
    if not value.isascii() or any(m.lastgroup == "prose" for m in _MATH_TOKEN.finditer(value)):
        return False
    # Allow named operators and indices without treating their names as prose.
    text = re.sub(r"(?:_|\\(?:operatorname|mathrm|mathit|mathsf|mathbf))\s*\{[a-zA-Z]+\}", " x ", value)
    text = re.sub(r"\\[a-zA-Z@]+", " x ", text)
    words = re.findall(r"[a-zA-Z]+", text)
    return bool(words or re.search(r"\d", text)) and not any(
        len(w) >= 4
        or w.lower()
        in {"let", "is", "be", "are", "if", "and", "or", "for", "the", "has", "use", "we", "not", "any", "all", "odd"}
        for w in words
    )


# Some older workspaces locked a short description of a coefficient, not its
# TeX. Only accept one unambiguous function of simple named variables. Never
# select an arbitrary substring of an equation or choose between alternatives.
_DESCRIBED_FUNCTION = re.compile(
    r"(?:(?:考虑|取|设|令)?\s*(?:非线性项|反应项|反应函数|非线性函数|核函数|扩散核|函数)\s*(?:为|是|记为|写作)\s*)?"
    r"(?P<call>[a-zA-Z]\s*\(\s*[a-zA-Z](?:\s*,\s*[a-zA-Z])*\s*\))"
    r"(?P<tail>[\u3400-\u9fff，、。,:：a-zA-Z\s]*)"
)


def model_lock(spec):
    """Resolve the inline formula only. Keep the original brief bound to every receipt."""
    value = spec.get("model_tex", "")
    if not value or _formula_only(value):
        return value
    match = _DESCRIBED_FUNCTION.fullmatch(value)
    must(
        match
        and re.search(r"[\u3400-\u9fff]", value)
        and all(v in match["call"] for v in re.findall(r"[a-zA-Z]+", match["tail"]))
        and not re.search(r"或|不是|改为|替换", match["tail"]),
        "旧主模型说明中无法唯一识别应锁定的公式。" + _LOCK_HINT,
        422,
    )
    must(
        value not in spec.get("target_tex", ""),
        "锁定的目标陈述 target_tex 含旧主模型说明。请先核对英文陈述与公式，不能自动改写。",
        422,
    )
    return match["call"]


def require_model(spec, statement, *, historical=False):
    """An author-supplied formula belongs in actual math, never just a note or comment."""
    raw = spec.get("model_tex")
    if historical and raw and any(_model_occurs(math, raw) for _, _, math in math_regions(masked(statement))):
        # The old checks and receipts bound the whole literal description.
        # This exception only permits inspecting the original recorded statement.
        return
    formula = model_lock(spec)
    if formula:
        must(raw == formula or raw not in statement, "请用英文陈述主模型的全部条件，仅把公式写入数学环境。", 422)
        must(
            any(_model_occurs(math, formula) for _, _, math in math_regions(masked(statement))),
            f"主模型与作者指定的 model_tex 不符。请在数学公式中原样保留 ${formula}$，参考资料中的特例不能代替主模型。",
            422,
        )


def checked_brief(data, *, legacy=False):
    must(
        isinstance(data, dict) and not data.keys() - brief("", "").keys() - {"model_tex"},
        "brief.json 含未知字段。请参考 research init 生成的格式。",
    )
    spec = {**brief("", ""), **data}
    for key in ("topic", "goal", "background", "preferences", "target_tex"):
        must(isinstance(spec[key], str), f"{key} 应为文本。")
    must(not spec["target_tex"] or spec["target_tex"].strip(), "target_tex 为空时请使用空字符串。")
    formula = spec.pop("model_tex", "")
    must(isinstance(formula, str), "model_tex 应为不含数学分隔符的单行公式。")
    if formula.strip():
        formula = formula.strip()
        must(
            len(formula) <= 500
            and formula.isprintable()
            and not re.search(r"[$%]|\\[()\[\]]|\\(?:begin|end)\b", formula),
            "model_tex 限 500 个字符，请去掉数学分隔符、百分号及环境。",
        )
        # Use the same restricted TeX vocabulary as the eventual manuscript.
        from polya.research.fragments import fragment

        spec["model_tex"] = fragment(formula)
        must(_model_occurs(formula, formula), "model_tex 应以数学内容开始，请去掉文字说明或标签。")
        must(legacy or _formula_only(formula), _LOCK_HINT)
        if spec["target_tex"]:
            require_model(spec, spec["target_tex"], historical=legacy)
    must(spec["topic"].strip() and spec["goal"].strip(), "请明确填写 topic 和 goal。")
    for key in ("constraints", "missing"):
        must(
            isinstance(spec[key], list) and all(isinstance(x, str) and x.strip() for x in spec[key]),
            f"{key} 应为文本列表。",
        )
    used = set()
    for key in ("assumptions", "definitions", "notation", "cases"):
        items = spec[key]
        must(
            isinstance(items, dict)
            and all(IDENTIFIER.fullmatch(k) and isinstance(v, str) and v.strip() for k, v in items.items()),
            f"{key} 需要 ID 到非空文本的映射。",
        )
        must(not used.intersection(items), "假设、定义、记号和情形的 ID 不能重复。")
        used.update(items)
    must(type(spec["applied"]) is bool, "applied 应为布尔值。")
    return spec


def number(value):
    try:
        n = Decimal(str(value))
    except InvalidOperation:
        raise Problem(400, "请以十进制数字填写预算和价格。") from None
    must(
        n.is_finite() and 0 <= n <= 10**9 and n.as_tuple().exponent >= -9, "预算和价格必须是非负有限数，最多九位小数。"
    )
    return n


def nanodollars(usd):
    return int((number(usd) * 10**9).to_integral_value(rounding=ROUND_CEILING))


def usd(nano):
    return format(Decimal(nano) / 10**9, "f")


def limit_int(n, field, lo=0, hi=10**12):
    must(type(n) is int and lo <= n <= hi, f"{field} 必须是 {lo} 到 {hi} 之间的整数。")


def effective_price(config, model):
    """Resolve at use time, leaving the workspace's explicit overrides alone.

    A legacy quote containing only matching Standard fields can be completed.
    Never mix a negotiated short price with a guessed long price.
    """
    saved = config["prices_per_million"].get(model, {})
    standard = STANDARD_PRICES.get(model)
    if standard and all(key in standard and number(value) == number(standard[key]) for key, value in saved.items()):
        return dict(standard), "standard"
    if saved:
        return dict(saved), "custom"
    return None, "missing"


def price_issue(model, rates):
    """Validate an effective quote before any dispatch, including probes."""
    if not rates:
        return (
            f"{model} 没有已核实的 Standard 价格。请改选已定价的模型，"
            "或在「模型与预算」配置已核实的自定义单价（prices_per_million）。"
        )
    reference = STANDARD_PRICES.get(model)
    if reference and "long_threshold" in reference and rates.get("long_threshold") != reference["long_threshold"]:
        return (
            f"{model} 需要完整的短、长两档 prices_per_million，短档输入上限为 "
            f"{reference['long_threshold']} tokens（含缓存）。请核对自定义报价或移除该行以采用 Standard 价。"
        )
    return ""


def _check_rates(rates):
    base = {"input", "output", "cached_input"}
    extra = {"long_threshold", "long_input", "long_output", "long_cached_input"}
    must(
        isinstance(rates, dict) and {"input", "output"} <= rates.keys() <= base | extra,
        "每个模型需填写 input 和 output 单价，请核对字段。",
    )
    tiered = bool(extra.intersection(rates))
    if tiered:
        must(
            {"long_threshold", "long_input", "long_output"} <= rates.keys(),
            "分档计价需要同时填写短档输入上限、长档输入和长档输出单价。",
        )
        limit_int(rates["long_threshold"], "短档输入上限", 1, 10**9)
    for prefix in ("", "long_") if tiered else ("",):
        price = number(rates[prefix + "input"])
        must(price > 0 and number(rates[prefix + "output"]) > 0, "输入和输出单价须大于零。")
        if prefix + "cached_input" in rates:
            must(number(rates[prefix + "cached_input"]) <= price, "缓存读取单价不能高于同档输入价。")


def checked_settings(data):
    defaults = default_settings()
    # Never inherit the editor's provider. Viewing old projects must be read-only.
    if isinstance(data, dict):
        data = {"literature_mode": defaults["literature_mode"], "provider": "openai", **data}
    must(isinstance(data, dict) and data.keys() == defaults.keys(), "config.json 字段缺失或含未知字段。")
    must(data["provider"] in PROVIDERS, "provider 仅支持 openai 或 codex。")
    must(data["literature_mode"] in LITERATURE_MODES, "literature_mode 仅支持 on_demand 或 exhaustive。")
    for key in ("model", "review_model"):
        must(data[key] == "" or model_id(data[key]), "模型 ID 格式不正确。")
    for key in ("reasoning_effort", "review_reasoning_effort"):
        must(data[key] is None or valid_effort(data[key]), "请核对推理级别。")
    for key in ("stage_budgets", "stage_output_tokens"):
        must(isinstance(data[key], dict) and not data[key].keys() - ROLES, f"{key} 含未知角色。")
    for budget in [data["budget"], *data["stage_budgets"].values()]:
        must(isinstance(budget, dict) and budget and not budget.keys() - defaults["budget"].keys(), "请核对预算字段。")
        for key, n in budget.items():
            if key == "max_usd":
                number(n)
            else:
                limit_int(n, key)
    must(data["budget"].keys() == defaults["budget"].keys(), "全局预算需要调用次数、token 和美元三个上限。")
    prices = data["prices_per_million"]
    must(isinstance(prices, dict), "请按模型配置单价。")
    for model, rates in prices.items():
        must(model_id(model), "请核对单价表中的模型 ID。")
        _check_rates(rates)
    for n in [data["max_output_tokens"], *data["stage_output_tokens"].values()]:
        limit_int(n, "输出上限", 16, 1000000)
    limit_int(data["timeout_seconds"], "超时秒数", 1, 86400)
    limit_int(data["max_revisions"], "返修上限", 0, 50)
    limit_int(data["concurrency"], "并发数", 1, 8)
    limit_int(data["results_per_query"], "单次检索结果上限", 1, 10)
    tools = data["tools"]
    must(
        isinstance(tools, dict)
        and tools.keys() == defaults["tools"].keys()
        and all(type(flag) is bool for flag in tools.values()),
        "请逐项填写工具权限 true 或 false。",
    )
    must(not tools["download_arxiv"] or tools["arxiv"], "下载 arXiv 原文须同时启用 arxiv 检索。")
    queries = data["public_queries"]
    must(
        isinstance(queries, list)
        and len(queries) <= 12
        and all(isinstance(q, str) and q.strip() and len(q) <= 180 and q.isprintable() for q in queries),
        "最多填写 12 个允许公开检索的关键词组合，每个不超过 180 个字符。",
    )
    return data


def model_defaults():
    result = {}
    for prefix in ("", "review_"):
        name = "OPENAI_" + prefix.upper()
        result[prefix + "model"] = os.getenv(name + "MODEL", "").strip()
        effort = os.getenv(name + "REASONING_EFFORT")
        result[prefix + "reasoning_effort"] = effort.strip() if effort is not None else None
    return result


def resolve_models(config, env):
    """Resolve both roles together. Empty effort omits the API argument, None inherits."""
    if config.get("provider") == "codex":
        env = dict(model="", review_model="", reasoning_effort=None, review_reasoning_effort=None)
    result = {}
    model, effort = "", ""
    for prefix in ("", "review_"):
        key, level = prefix + "model", prefix + "reasoning_effort"
        model = config[key] or env[key] or model
        override = env[level] if config[level] is None else config[level]
        if override is not None:
            effort = override
        result.update({key: model, level: effort})
    return result


def model_for(settings, role):
    # Deliberately do not inherit the editor's provider or its fallback model.
    models = resolve_models(settings, model_defaults())
    prefix = "review_" if role in REVIEWERS else ""
    model, effort = models[prefix + "model"], models[prefix + "reasoning_effort"]
    hint = (
        "请从 Codex 订阅目录选择研究与写作模型。"
        if settings.get("provider") == "codex"
        else "请配置有权限的 OpenAI 模型 ID（OPENAI_MODEL 或 config.json）。"
    )
    must(model_id(model), hint, 403)
    must(valid_effort(effort), "请检查推理级别。", 403)
    return model, effort or None


def credentials():
    key = os.getenv("OPENAI_API_KEY", "").strip()
    must(key and all(33 <= ord(ch) <= 126 for ch in key), "请在环境变量或项目 .env 中配置 OPENAI_API_KEY。", 403)


def writing_rules(spec):
    """Only the installed rules and explicitly supplied project preferences."""
    home = Path(os.getenv("CODEX_HOME") or "~/.codex").expanduser() / "skills"
    root = Path(os.getenv("POLYA_MATH_WRITING_SKILL") or home / "math-writing").expanduser()
    if root.name == "SKILL.md":
        root = root.parent
    skill = polishing.load_skill()
    files = [RESOURCES / "STYLE.md", root / "references" / "adaptation-audit.md"]
    if spec["applied"]:
        applied = Path(os.getenv("POLYA_APPLIED_MATH_WRITING_SKILL") or home / "applied-math-writing").expanduser()
        files.append(applied if applied.name == "SKILL.md" else applied / "SKILL.md")
    text = []
    for path in files:
        try:
            value = path.read_text(encoding="utf-8").strip()
            if not value:
                raise ValueError
        except (OSError, ValueError):
            raise Problem(400, f"请安装或配置完整的写作规则（{path.parent.name}/{path.name}）。") from None
        text.append(value)
    return dict(skill=skill, preferences="\n\n".join(text + [spec["preferences"]]))
