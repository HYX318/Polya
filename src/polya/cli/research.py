"""Pólya research. Only run/resume and a separately authorised API probe generate model output."""

import argparse
import json
import os
import sqlite3
import stat
import sys
from pathlib import Path

from polya.core.errors import Problem, must
from polya.core.storage import store_json
from polya.providers.config import load_project_env
from polya.research import (
    manage,
    model_catalog,
    pricing,
    report,
    settings,
    workflow,
)
from polya.research.operations import background, doctor, probe, started
from polya.research.store import MAX_REF_BYTES, Store, create, read_object

PRICE_FIELDS = {
    "input": "常规输入",
    "output": "常规输出",
    "cached_input": "常规缓存输入",
    "long_input": "长上下文输入",
    "long_output": "长上下文输出",
    "long_cached_input": "长上下文缓存输入",
}


def parser():
    top = argparse.ArgumentParser(prog="polya research", description="独立数学研究工作区 · OpenAI API 或 Codex 订阅")
    commands = top.add_subparsers(dest="action", required=True)

    def command(name, help_text):
        p = commands.add_parser(name, help=help_text, description=help_text)
        p.add_argument("--workspace", type=Path, required=True, help="独立课题目录")
        return p

    init = command("init", "创建研究工作区，不联网")
    either = init.add_mutually_exclusive_group(required=True)
    either.add_argument("--topic")
    either.add_argument("--brief", type=Path, help="JSON 课题文件")
    init.add_argument("--goal")
    init.add_argument("--model-tex", help="锁定单行 LaTeX 公式，不加数学分隔符。文字条件请用 --constraint")
    init.add_argument("--background", default="", help="研究背景文本")
    init.add_argument("--constraint", action="append", default=[])
    init.add_argument("--applied", action="store_true")
    init.add_argument("--config", type=Path, help="不含凭证的 JSON 配置")
    init.add_argument(
        "--ref",
        type=Path,
        action="append",
        default=[],
        metavar="PATH",
        help="复制到课题的 ref/，可重复使用。自动登记可读取的原文，默认仅限本机。",
    )

    models = commands.add_parser("models", help="列出工作台可选模型和推理级别，不启动研究")
    models.add_argument("--provider", choices=settings.PROVIDERS, default="openai")
    models.add_argument("--offline", action="store_true", help="只读本机 Codex CLI 缓存，不联网")
    configure = command("configure", "调整预算、模型、文献策略和工具权限，更多分阶段选项见 config.json")
    configure.add_argument(
        "--provider",
        choices=settings.PROVIDERS,
        help="手动选择 openai（API）或 codex（本机 ChatGPT 登录）。仅影响后续调用。",
    )
    configure.add_argument("--pick-models", action="store_true", help="按工作台的目录选择两个角色的模型和推理级别")
    for key in ("model", "review-model", "reasoning-effort", "review-reasoning-effort", "max-usd"):
        configure.add_argument("--" + key)
    prices = configure.add_argument_group("模型单价（美元 / 百万 token）")
    prices.add_argument(
        "--standard-prices",
        action="store_true",
        help="可选，将已匹配的 Standard 价写入配置。通常无需指定，默认自动计价。",
    )
    prices.add_argument("--long-threshold", type=int, help="研究与写作模型的短档输入上限（含缓存），超过时使用长档")
    for key, label in PRICE_FIELDS.items():
        prices.add_argument("--" + key.replace("_", "-") + "-price", metavar="USD", help=f"研究与写作模型的{label}单价")
    for key in (
        "max-calls",
        "max-tokens",
        "max-output-tokens",
        "max-revisions",
        "timeout-seconds",
        "concurrency",
        "results-per-query",
    ):
        configure.add_argument("--" + key, type=int)
    configure.add_argument(
        "--literature-mode",
        choices=settings.LITERATURE_MODES,
        help="默认 on_demand 先研究问题，按需查阅资料。exhaustive 先做文献整理和核查。",
    )
    configure.add_argument("--query", action="append", help="允许公开的检索词，可重复，整体替换原列表")
    configure.add_argument("--clear-queries", action="store_true")
    for name in settings.default_settings()["tools"]:
        configure.add_argument("--" + name.replace("_", "-"), action=argparse.BooleanOptionalAction)

    add = command("add-source", "复制指定原文或登记缺失文献，默认不授权 API 读取")
    add.add_argument("--id", help="本地新文件可自动分配 ID。登记链接或替换时需指定 ID。")
    for key in ("title", "authors", "year", "version", "url", "doi"):
        add.add_argument("--" + key)
    add.add_argument("--file", type=Path, help="指定本机 PDF、TXT、Markdown 或 TeX 文件，无需填写书目")
    add.add_argument(
        "--purpose",
        choices=("model", "reference"),
        help="model 仅供参考数学模型和定义，reference 作为候选参考文献。用途不授予 API 读取权限。",
    )
    add.add_argument("--allow-api", action="store_true", help="授权 OpenAI API 读取此项文本与元数据")
    add.add_argument("--required", action="store_true", help="原文缺失或无权限时暂停")
    add.add_argument(
        "--replace",
        action="store_true",
        help="按 ID 更新资料、用途或授权。省略 --file 保留原文，省略 --allow-api 撤回授权。",
    )

    for name in ("run", "resume"):
        run = command(name, "显式启动或恢复研究，可能产生 OpenAI API 费用")
        run.add_argument(
            "--max-steps", type=int, help="本次最多完成的阶段步骤数，含本地步骤。达到后暂停，可用 resume 继续。"
        )
        run.add_argument("--background", action="store_true", help="以独立后台进程运行")
    command("pause", "请求在当前调用结束后暂停")
    command("status", "查看状态、阻塞、检查点和累计用量")
    command("doctor", "离线核对配置、授权和编译工具，不验证在线权限")
    command("report", "导出阶段报告、证据、依赖图与日志")
    command("history", "列出所有检查点")
    command("show", "查看指定版本的完整研究记录").add_argument("--revision", type=int)
    command("calls", "查看调用账本，指定 ID 可读该次结构化返回").add_argument("--id", type=int)
    diff = command("diff", "比较两个检查点的稿件或研究记录")
    diff.add_argument("first", type=int)
    diff.add_argument("second", type=int)
    command("restore", "从旧检查点新建版本，保留全部费用和历史").add_argument("--revision", type=int, required=True)
    amend = command("amend", "修改一条候选陈述并重查下游，课题目标不变")
    amend.add_argument("--revision", type=int, required=True)
    amend.add_argument("--claim", required=True)
    amend.add_argument("--statement", required=True)
    sync = command("sync", "确认 brief.json 修改并重新检查受影响的命题")
    sync.add_argument("--accept-goal-change", action="store_true")
    sync.add_argument("--rewrite", action="store_true")
    sync.add_argument("--rescan", action="store_true")
    command("upgrade", "先跑离线测试，再采用当前工程版本")
    command("accept", "作者确认验收当前交付版本，不投稿").add_argument("--revision", type=int, required=True)
    probe = command("probe", "只发送合成 JSON 任务，最多一次 API 调用，计入本工作区预算")
    probe.add_argument("--confirm-api", action="store_true", required=True)
    probe.add_argument("--max-usd", required=True)
    probe.add_argument("--max-tokens", type=int, required=True)
    return top


def _choose(title, options, current):
    """Write the menu to stderr, leaving stdout available for the JSON result."""
    print(f"\n{title}", file=sys.stderr)
    for i, (value, label) in enumerate(options):
        print(f"  {i:>2}  {label}" + ("  ✓" if value == current else ""), file=sys.stderr)
    print("输入编号，回车保留勾选项，q 取消 > ", end="", file=sys.stderr, flush=True)
    try:
        answer = input().strip()
    except (KeyboardInterrupt, EOFError):
        answer = "q"
    if not answer and any(v == current for v, _ in options):
        return current
    if answer.lower() == "q":
        raise Problem(400, "已取消，未更改配置。")
    must(answer in {str(i) for i in range(len(options))}, "请选择列表中的编号，未更改配置。")
    return options[int(answer)][0]


def _pick_models(config, catalog):
    for notice in catalog["notices"]:
        print(notice, file=sys.stderr)
    entries = {row["id"]: row for row in catalog["models"]}
    must(entries, "没有可供选择的模型，未更改配置。")
    subscription = config["provider"] == "codex"
    print(
        "使用本机 Codex 的 ChatGPT 登录，订阅不足时暂停，不回退到 API。"
        if subscription
        else "级别来自 Codex CLI。能否用于科研以实际 OpenAI API 支持为准。",
        file=sys.stderr,
    )
    models = []
    for key, row in entries.items():
        label = key if key == row["label"] else f"{row['label']} · {key}"
        note = "（仅 API 目录）" if not row["cli"] else "（API 未列出）" if row["api"] is False else ""
        models.append((key, label + note))
    env = catalog["defaults"]
    before = settings.resolve_models(config, env)
    selection = {}
    for prefix, title in (("", "研究与写作"), ("review_", "独立审稿")):
        key, level = prefix + "model", prefix + "reasoning_effort"
        defaults = settings.resolve_models({**config, **selection, key: "", level: None}, env)
        base, inherited = defaults[key], defaults[level]
        choices = list(models) if subscription and not prefix else [("", "继承 · " + (base or "未配置")), *models]
        if not subscription and config[key] and config[key] not in entries:
            choices.append((config[key], config[key] + "（保留现值）"))
        selection[key] = _choose(title + "模型", choices, config[key])
        model = selection[key] or base
        entry = entries.get(model, {})
        levels = entry.get("efforts", [])
        default = "CLI 默认" if subscription else "API 默认"
        choices = [(None, "继承 · " + (inherited or default)), ("", default + "（省略参数）")]
        choices.extend((v, v + ("（CLI 默认）" if v == entry.get("default_effort") else "")) for v in levels)
        current = config[level]
        if not subscription and current and current not in levels and model == before[key]:
            choices.append((current, current + "（保留现值）"))
        if model != before[key] and current and current not in levels:
            current = ""
        selection[level] = _choose(title + "推理级别", choices, current)
        effort = inherited if selection[level] is None else selection[level]
        must(
            not effort
            or effort in levels
            or (not subscription and (not levels or (model, effort) == (before[key], before[level]))),
            f"{title}模型未列出该推理级别，请重新选择。未更改配置。",
        )
    return selection


def _standard_prices(config):
    """Only fill absent prices or complete a matching older tariff."""
    prices = config["prices_per_million"]
    models = dict.fromkeys(settings.model_for(config, role)[0] for role in ("write", "referee"))
    missing = [m for m in models if m not in pricing.STANDARD_PRICES and m not in prices]
    must(not missing, "、".join(missing) + " 无匹配的标准价，请先在 prices_per_million 配置实际单价。未更改配置。")
    for model in models:
        rates, source = settings.effective_price(config, model)
        current = prices.get(model, {})
        if model not in pricing.STANDARD_PRICES:
            print(f"{model} 无匹配的标准价，保留已有单价。", file=sys.stderr)
        elif source == "custom":
            issue = settings.price_issue(model, current)
            must(not issue, f"{issue}已有自定义单价，请手动核对阈值和长档报价。未更改配置。")
            print(f"{model} 保留已有自定义单价。", file=sys.stderr)
        else:
            prices[model] = {**rates, **current}


def configure(store, args):
    rates = {key: value for key in PRICE_FIELDS if (value := getattr(args, key + "_price")) is not None}
    if args.long_threshold is not None:
        rates["long_threshold"] = args.long_threshold
    must(not (args.standard_prices and rates), "--standard-prices 不能同时指定单价或 --long-threshold。")
    selection = {}
    if args.pick_models:
        must(
            all(getattr(args, k) is None for k in settings.model_defaults()),
            "--pick-models 不能和指定模型或推理级别的参数同时使用。",
        )
        load_project_env()
        store.expected = store.stamp()
        current = store.config()
        if args.provider:
            current["provider"] = args.provider
        selection = _pick_models(current, model_catalog.discover(provider=current["provider"]))
    with store.exclusive():
        config = store.config()
        previous = config["provider"]
        config.update(selection)
        for fields in (config, config["budget"], config["tools"]):
            for key in fields:
                value = getattr(args, key, None)
                if value is not None:
                    fields[key] = value
        if args.query or args.clear_queries:
            config["public_queries"] = args.query or []
        must(
            config["provider"] == "openai" or not (args.standard_prices or rates),
            "Codex 订阅不按 API 单价计费。原有 API 单价和美元上限会保留。",
        )
        if args.standard_prices or rates:
            load_project_env()
        if args.standard_prices:
            _standard_prices(config)
        elif rates:
            model, _ = settings.model_for(config, "write")
            config["prices_per_million"].setdefault(model, {}).update(rates)
        config = settings.checked_settings(config)
        if previous != config["provider"]:
            shared = [key for key, item in store.load()[1]["sources"].items() if item["allow_api"]]
            destination = "本机 Codex 当前登录的 ChatGPT 账号" if config["provider"] == "codex" else "OpenAI API"
            print(
                f"后续模型调用将使用{destination}。课题保留已有资料授权（{', '.join(shared) or '无'}）。"
                "请在启动或恢复前核对账号和资料范围。",
                file=sys.stderr,
            )
        store_json(store.path("config.json"), config, indent=2)
        return config


def reference_files(paths):
    """Read only files explicitly selected at init. Never persist source paths."""
    for item in paths:
        try:
            path = item.expanduser()
            must(stat.S_ISREG(path.lstat().st_mode), f"--ref 请选择普通文件，不能是目录或链接（{path.name}）。")
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as stream:
                info = os.fstat(fd)
                must(
                    stat.S_ISREG(info.st_mode) and 0 < info.st_size <= MAX_REF_BYTES,
                    f"--ref 需要非空普通文件，每个最大 32 MiB（{path.name}）。",
                )
                raw = stream.read(info.st_size + 1)
                must(
                    len(raw) == info.st_size and os.fstat(fd).st_mtime_ns == info.st_mtime_ns,
                    f"复制期间参考文件已改变，请重新选择（{path.name}）。",
                )
        except (OSError, RuntimeError) as exc:
            raise Problem(400, f"无法读取 --ref 文件（{item.name}），请核对路径和权限。") from exc
        yield path.name, raw


def execute(args):
    action = args.action
    if action == "models":
        load_project_env()
        return model_catalog.discover(offline=args.offline, provider=args.provider)
    if action == "init":
        must(
            not args.brief or not (args.goal or args.background or args.constraint or args.applied or args.model_tex),
            "使用 --brief 时请把课题输入全部写在该文件内。",
        )
        spec = (
            read_object(args.brief)
            if args.brief
            else settings.brief(args.topic, args.goal or "", args.background, args.constraint, args.applied)
        )
        if args.model_tex:
            spec["model_tex"] = args.model_tex
        create(args.workspace, spec, read_object(args.config) if args.config else None, refs=reference_files(args.ref))
    if action in {"run", "resume"}:
        if args.max_steps is not None:
            settings.limit_int(args.max_steps, "max-steps", 1)
        if args.background:
            return background(args)
    expected = os.environ.pop("POLYA_CONFIRMED_INPUT", None) if action in {"run", "resume"} else None
    with Store(args.workspace, expected=expected) as store:
        if action == "init" and args.ref:
            _, state = store.load(1)
            return dict(
                report.status(store),
                source_ids={d["filename"]: k for k, d in state["sources"].items()},
                ref_errors={r["name"]: r["error"] for r in state["refs"] if r.get("error")},
            )
        if action == "configure":
            return configure(store, args)
        if action == "add-source":
            must(args.id or (args.file and not args.replace), "登记链接或使用 --replace 时请指定 --id。")
            key = manage.add_source(
                store,
                args.id,
                title=args.title,
                authors=args.authors,
                year=args.year,
                version_name=args.version,
                url=args.url,
                doi=args.doi,
                filename=args.file,
                required=args.required,
                allow_api=args.allow_api,
                replace=args.replace,
                purpose=args.purpose,
                return_id=True,
            )
            return dict(report.status(store), source_id=key)
        if action in {"doctor", "probe", "run", "resume"}:
            try:
                load_project_env()
            except (ValueError, OSError):
                if action in {"run", "resume"}:
                    with store.exclusive():
                        store.status("paused", "请检查项目 .env 格式和读取权限。")
                raise Problem(400, "请检查项目 .env 格式和读取权限。") from None
        if action == "doctor":
            return doctor(store)
        if action == "probe":
            return probe(store, args)
        if action == "history":
            return store.history()
        if action == "show":
            return store.load(args.revision)[1]
        if action == "calls":
            if args.id is None:
                return report.calls(store)
            row = store.db.execute("SELECT result FROM calls WHERE id=?", (args.id,)).fetchone()
            must(row and row["result"], "没有对应的完整结构化返回。")
            return json.loads(row["result"])
        if action == "diff":
            return report.compare(store, args.first, args.second)
        if action == "restore":
            manage.restore(store, args.revision)
        if action == "amend":
            manage.amend(store, args.revision, args.claim, args.statement)
        if action == "sync":
            manage.sync(store, accept_goal=args.accept_goal_change, rewrite=args.rewrite, rescan=args.rescan)
        if action == "upgrade":
            manage.upgrade(store)
        if action == "accept":
            manage.accept(store, args.revision)
        if action == "pause":
            if store.active():
                store.pause()
            elif store.load()[1]["stage"] not in workflow.TERMINAL:
                with store.exclusive():
                    store.status("paused", "当前没有活动进程。")
        if action == "report":
            return report.export(store)
        if action in {"run", "resume"}:
            workflow.run(store, args.max_steps, on_start=started, resume=action == "resume")
            return dict(report.status(store), report=report.export(store))
        return report.status(store)


def main(argv=None):
    args = parser().parse_args(argv)
    old = os.umask(0o077)
    try:
        data = execute(args)
        print(data if isinstance(data, str) else json.dumps(data, ensure_ascii=False, indent=2))
        if args.action in {"run", "resume"} and data.get("status") in {
            "paused",
            "partial",
            "needs_input",
            "conflict",
            "interrupted",
        }:
            return 2
        return 0
    except Problem as exc:
        print(exc, file=sys.stderr)
        return 1
    except (OSError, ValueError, sqlite3.Error) as exc:
        print(f"操作未完成（{type(exc).__name__}）。请检查工作区、配置和权限。", file=sys.stderr)
        return 1
    finally:
        os.umask(old)
