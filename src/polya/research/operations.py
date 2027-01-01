"""Workspace diagnostics, explicit probes and detached research processes."""

import os
import select
import stat
import subprocess
import sys
import threading
from uuid import uuid4

from polya.core.errors import Problem, must
from polya.core.paths import ROOT
from polya.core.schema import choice, obj
from polya.providers.config import load_project_env
from polya.research import meter, pricing, report, settings, sources, workflow
from polya.research.store import Store


def doctor(store, *, snapshot=None):
    import shutil

    from polya.manuscript import builds

    _, state = store.load()
    config = store.config()
    codex = config["provider"] == "codex"
    checks = {}

    def credentials():
        if not codex:
            return settings.credentials()
        if snapshot:
            # Polling the local desk must not launch a client or refresh a login.
            must(shutil.which("codex"), "未找到 Codex CLI，请安装并用 ChatGPT 登录。", 403)
        else:
            from polya.research import subscription

            subscription.check_login()

    if snapshot:
        checks["workspace"] = snapshot["reason"] if snapshot["status"] == "conflict" else "ok"
    for name, action in (
        ("workspace", lambda: store.verify(state)),
        ("credentials", credentials),
        ("writing_rules", lambda: settings.writing_rules(state["brief"])),
    ):
        if name in checks:
            continue
        try:
            action()
            checks[name] = "ok"
        except Problem as exc:
            checks[name] = str(exc)
    blockers = list(state["brief"]["missing"])
    if state["brief"].get("model_tex"):
        try:
            checks["model_tex"] = settings.model_lock(state["brief"])
        except Problem as exc:
            checks["model_tex"] = ""
            blockers.append(str(exc))
    for name in ("workspace", "credentials"):
        if checks[name] != "ok":
            blockers.append(checks[name])
    for role in ("write", "referee"):
        try:
            model, effort = settings.model_for(config, role)
            if codex:
                checks[role] = dict(
                    model=model, effort=effort, price_configured=False, price_source="subscription", rates=None
                )
                continue
            rates, source = settings.effective_price(config, model)
            issue = settings.price_issue(model, rates)
            checks[role] = dict(
                model=model, effort=effort, price_configured=not issue, price_source=source, rates=rates
            )
            if issue:
                blockers.append(issue)
        except Problem as exc:
            checks[role] = str(exc)
            blockers.append(str(exc))
    usage = snapshot["usage"] if snapshot else meter.summary(store)
    budget = config["budget"]
    if (
        usage["calls"] >= budget["max_calls"]
        or usage["total_tokens"] + usage.get("reserved_tokens", 0) >= budget["max_tokens"]
        or (
            not codex
            and usage.get("cost_nano", 0) + usage.get("reserved_nano", 0) >= settings.nanodollars(budget["max_usd"])
        )
    ):
        blockers.append("累计预算至少一项没有余额。请核对调用次数、token" + (" 上限。" if codex else " 和美元上限。"))
    for key, item in state["sources"].items():
        if item["required"] and not (item["files"] and item["allow_api"]):
            blockers.append(f"必需原文 {key} 缺文件或" + ("模型读取授权。" if codex else " API 授权。"))
    if config["public_queries"] and not (config["tools"]["arxiv"] or config["tools"]["crossref"]):
        blockers.append("已配置检索词，请核对公开检索授权。")
    return dict(
        offline=True,
        provider=config["provider"],
        checks=checks,
        pricing=pricing.PRICING,
        missing=state["brief"]["missing"],
        model_blockers=list(dict.fromkeys(blockers)),
        usage=usage,
        stage_budgets=config["stage_budgets"],
        budget=config["budget"],
        tools=config["tools"],
        public_queries=config["public_queries"],
        literature_mode=config["literature_mode"],
        available_engines=builds.available_engines(),
        programs={name: bool(shutil.which(name)) for name in ("latexmk", "bibtex", "pdftotext", "pdftoppm")},
        sources={
            k: dict(
                access=s["access"],
                allow_api=s["allow_api"],
                required=s["required"],
                purpose=sources.purpose(s, state["brief"]),
            )
            for k, s in state["sources"].items()
        },
    )


def probe(store, args):
    settings.limit_int(args.max_tokens, "探针 token 上限", 1)
    with store.exclusive():
        rev, state = store.load()
        store.verify(state)
        config = store.config()
        must(config["provider"] == "openai", "单次 API 连通测试仅适用于 OpenAI API 模式。", 403)
        store.check_expected()
        config["stage_output_tokens"]["probe"] = min(
            512, config["stage_output_tokens"].get("probe", config["max_output_tokens"])
        )
        gateway = meter.Gateway(store, config, lambda: store.verify(state))
        result = gateway.call(
            rev,
            "probe",
            uuid4().hex,
            "Synthetic connectivity test. Return a JSON object with status equal to ok.",
            obj(status=choice("ok")),
            per_request=dict(max_usd=args.max_usd, max_tokens=args.max_tokens),
        )
        return dict(result=result, usage=meter.summary(store))


def background(args):
    cmd = [
        sys.executable,
        "-B",
        str(ROOT / "polya.py"),
        "research",
        args.action,
        "--workspace",
        str(args.workspace.expanduser().resolve()),
    ]
    if args.max_steps:
        cmd.extend(["--max-steps", str(args.max_steps)])
    with Store(args.workspace) as store:
        must(not store.active(), "已有研究进程。", 409)
        state = store.load()[1]
        if state["stage"] in workflow.TERMINAL and not (args.action == "resume" and workflow.can_repair(store, state)):
            return report.status(store)
        # Pin the provider and other inputs until the child takes its exclusive lock.
        approved = getattr(args, "expected", None)
        if not approved:
            load_project_env()
            approved = store.stamp()
        log = store.path("runner.log")
        fd = os.open(log, os.O_APPEND | os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            os.close(fd)
            raise Problem(409, "后台日志必须是工作区内的独立普通文件。")
    with os.fdopen(fd, "a") as stream:
        read, write = os.pipe()
        try:
            env = dict(os.environ, POLYA_START_PIPE=str(write), POLYA_CONFIRMED_INPUT=approved)
            proc = subprocess.Popen(
                cmd,
                cwd=ROOT,
                start_new_session=True,
                stdin=subprocess.DEVNULL,
                stdout=stream,
                stderr=stream,
                pass_fds=(write,),
                env=env,
            )
            if getattr(args, "expected", None):
                # The web service may live for weeks. Reap completed children
                # without holding their sessions open or tying them to the UI.
                threading.Thread(target=proc.wait, daemon=True).start()
        finally:
            os.close(write)
        try:
            ready, _, _ = select.select([read], [], [], 10)
            must(ready and os.read(read, 1) == b"1", "后台进程未确认启动，请查看 status 和 runner.log。")
        finally:
            os.close(read)
    return dict(pid=proc.pid, log=str(log), message="已启动，请用 status 查看进度。")


def started():
    fd = os.environ.pop("POLYA_START_PIPE", None)
    if fd:
        try:
            pipe = int(fd)
            if pipe > 2 and stat.S_ISFIFO(os.fstat(pipe).st_mode):
                os.write(pipe, b"1")
                os.close(pipe)
        except (ValueError, OSError):
            pass
