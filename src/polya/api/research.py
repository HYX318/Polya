"""Local research desk. Model discovery reads metadata. Only a confirmed launch can run inference."""

import argparse
import json
import secrets
import sqlite3
import threading
import time
from pathlib import Path

from polya.api import research_files as web_files
from polya.api.resources import Resource
from polya.core.contracts.research import ResearchActivity, ResearchOverview
from polya.core.errors import Problem, must
from polya.core.paths import ROOT
from polya.core.storage import digest, now, store_json
from polya.research import (
    demand,
    manage,
    model_catalog,
    operations,
    pricing,
    report,
    settings,
    sources,
    workflow,
)
from polya.research.store import DATABASE, Store, create, read_object, version


def flag(body, key):
    value = body.get(key, False)
    must(type(value) is bool, f"请确认 {key}。")
    return value


def natural(value):
    must(
        type(value) in (str, int) and str(value).isascii() and str(value).isdigit() and 1 <= int(value) <= 2**63 - 1,
        "编号无效。",
    )
    return int(value)


def activity(store) -> ResearchActivity:
    """Cheap invalidation cursor, including activity before a step has committed."""
    row = store.db.execute(
        "SELECT max(revision), (SELECT max(id) FROM events), "
        "(SELECT max(id) FROM calls), (SELECT count(*) FROM calls WHERE status='inflight') "
        "FROM checkpoints"
    ).fetchone()
    files = []
    for name in ("brief.json", "config.json"):
        path = store.path(name)
        files.append(str(path.stat().st_mtime_ns) if path.exists() else None)
    return dict(revision=row[0], event=row[1], call=row[2], inflight=row[3], active=store.active(), files=files)


def snapshot(store) -> ResearchOverview:
    # A brief read transaction avoids mixing an old proof and a new review.
    with store.db:
        store.db.execute("BEGIN")
        cursor = activity(store)
        _, state = store.load()
        status = report.status(store)
        config = brief = diagnostic = None
        errors = []
        for name, read in (("config.json", store.config), ("brief.json", store.brief)):
            try:
                value = read()
            except Problem as exc:
                errors.append(name + " · " + str(exc))
            else:
                if name == "config.json":
                    config = value
                else:
                    brief = value
        if config:
            diagnostic = operations.doctor(store, snapshot=status)
        engine = version()
        # Bind to what we read, never a later file edit during this response.
        stamp = store.stamp(config=config, brief=brief, engine=engine) if config and brief else None
        start = None
        if state["stage"] not in workflow.TERMINAL:
            start = "resume" if status["status"] in {"interrupted", "paused", "running"} else "run"
        elif config and workflow.can_repair(store, state):
            start = "resume"
        events = [dict(e) for e in store.db.execute("SELECT * FROM events ORDER BY id DESC LIMIT 200")]
        return dict(
            path=str(store.root),
            activity=cursor,
            start=start,
            status=status,
            stamp=stamp,
            engine=engine,
            brief=brief,
            state=state,
            config=config,
            doctor=diagnostic,
            errors=errors,
            calls=report.calls(store),
            events=events,
            history=store.history(),
        )


def location_diagnostic(store, src, pages, item, readings=()):
    """Replay only the local placement checks for an old rejected passage."""
    saved = sources.saved_reading(store, src, item.get("reading_call"))
    if saved is None:
        return dict(matched=False, message="缺少当次研读记录，无法复查引文与原件的对应关系。")
    subject, result = saved
    checksum = src["files"][src["original"]]
    must(item.get("original_sha256", checksum) == checksum, "原件或页文本与当次研读版本不符。", 409)
    candidates = result.get("evidence", [])
    finding = next((x for x in candidates if all(x[k] == item[k] for k in ("page", "quote", "locator"))), None)
    must(finding, "页码、引文或定位信息与当次研读返回不符。", 409)
    if subject.startswith((src["id"] + ".lookup", src["id"] + ".prior")):
        windows = next((r["windows"] for r in readings if r["part"] == subject and "windows" in r), {})
        block = demand.slices(pages, windows)
    else:
        block = next((part for n, part in enumerate(sources.passages(pages), 1) if subject == f"{src['id']}.{n}"), None)
    if not block:
        return dict(matched=False, message="无法还原当次研读片段，未确认引文位置。")
    try:
        located = sources.locate_reading(src, block, pages, finding)
    except Problem as exc:
        # A locator can fail even when the quote is verbatim. Check both
        # scopes before making that distinction in the historical viewer.
        try:
            for scope in (block, pages):
                sources.quote_position(scope, finding["page"], finding["quote"])
        except Problem as mismatch:
            return dict(matched=False, message=mismatch.message)
        return dict(matched=False, message="引文在指定页逐字匹配且仅出现一次。" + exc.message)
    anchor = {
        "literal": "定位短语匹配",
        "tex_range": "首尾标签定义各有一处，顺序及位置与引文相符",
        "tex_items": "分项标签均属于指定陈述，且在引文中按指定顺序出现",
        "tex_proof": "引文位于指定陈述紧接的证明中，两个记号均在引文的数学环境内出现",
    }[located["locator_kind"]]
    return dict(
        matched=True,
        original_sha256=checksum,
        message=f"原件与研读版本一致。引文在指定页逐字匹配且仅出现一次。{anchor}。仅供对照，未作数学核实。",
    )


def source_edit(store, body):
    doc = body.get("source", {})
    must(isinstance(doc, dict), "文献信息格式无效。")
    fields = {k: doc[k] for k in ("id", "title", "authors", "year", "version", "doi", "url", "purpose") if k in doc}
    must(all(isinstance(v, str) for v in fields.values()), "请检查文献字段。")
    key = fields.pop("id", "").strip()
    replace = flag(body, "replace")
    _, state = store.load()
    file = None
    if "ref" in body:
        must(body.get("file") is None, "参考文件和新上传的原文只能选择一项。")
        name, raw = web_files.read_reference(store, state, body["ref"])
        file = raw, Path(name).suffix.lower(), name
    elif body.get("file") is not None:
        raw, suffix = web_files.upload(body["file"])
        file = raw, suffix, body["file"]["name"]
    previous = state["sources"].get(key)
    must(bool(previous) == replace, "文献 ID 已使用或原记录已改变，请核对后重新选择。", 409)
    return manage.add_source(
        store,
        key,
        version_name=fields.pop("version", None),
        **fields,
        upload=file,
        replace=replace,
        return_id=True,
        allow_api=flag(doc, "allow_api"),
        required=flag(doc, "required"),
        update_required="required" in doc,
    )


def ready(store, body):
    """Terms displayed in the final confirmation. No reservations or external requests."""
    must(not store.active(), "该课题有活动进程，请先查看进度。", 409)
    store.check_expected()
    _, state = store.load()
    doctor = operations.doctor(store)
    checks = doctor["checks"]
    config = store.config()
    action = body.get("action")
    must(action in ("run", "resume", "probe"), "请选择启动、恢复或单次连通测试。")
    options = dict(action=action)
    if action == "probe":
        must(config["provider"] == "openai", "单次 API 连通测试仅适用于 OpenAI API 模式。", 403)
        settings.limit_int(body.get("max_tokens"), "测试 token 上限", 1)
        must(settings.nanodollars(body.get("max_usd")) > 0, "请设置单次测试费用上限。")
        options.update(max_tokens=body["max_tokens"], max_usd=body["max_usd"])
        settings.credentials()
        model, _ = settings.model_for(config, "probe")
        rates, _ = settings.effective_price(config, model)
        issue = settings.price_issue(model, rates)
        must(not issue, issue)
        store.verify(state)
    else:
        if body.get("max_steps") is not None:
            settings.limit_int(body["max_steps"], "步骤上限", 1)
        options["max_steps"] = body.get("max_steps")
        must(
            state["stage"] not in workflow.TERMINAL or (action == "resume" and workflow.can_repair(store, state)),
            "当前阶段需要作者处理，不能运行。",
            409,
        )
        must(not doctor["model_blockers"], "\n".join(doctor["model_blockers"]), 409)
        if state["stage"] == "compile":
            must(config["tools"]["compile"], "请授权在本机编译候选稿。")
        if state["stage"] in ("write", "polish"):
            must(checks["writing_rules"] == "ok", checks["writing_rules"])
        if not config["tools"]["share_arxiv"]:
            must(
                not any(s["origin"] == "arxiv" and s["files"] and s["allow_api"] for s in state["sources"].values()),
                "请先重新分析资料或恢复 arXiv 原文授权。",
                409,
            )
    store.check_expected()
    shared = []
    if action != "probe":
        for key, doc in state["sources"].items():
            reading = (
                doc["origin"] == "arxiv"
                and doc["files"]
                and config["tools"]["share_arxiv"]
                and not doc.get("private")
                and state["stage"] in {"collect", "retrieve"}
            )
            if doc["allow_api"] or reading:
                shared.append(key)
    # The confirmation describes the prices that will actually be charged.
    # Keep the saved workspace configuration limited to explicit overrides.
    models = {r: checks[r] for r in ("write", "referee")}
    for check in models.values():
        if isinstance(check, dict) and check["rates"]:
            config["prices_per_million"][check["model"]] = check["rates"]
    return dict(
        options=options,
        models=models,
        pricing=doctor["pricing"],
        config=config,
        usage=doctor["usage"],
        stage=state["stage"],
        shared=shared,
    )


class ResearchDesk:
    """A registry of explicitly opened directories, separate from editor workspaces."""

    def __init__(self, data, token):
        self.file = data / "research-recent.json"
        self.token = token
        self.engine = version()
        self.lock = threading.RLock()
        self.tickets = {}
        self.models = model_catalog.Catalog()

    def recent(self):
        return read_object(self.file) if self.file.is_file() else {}

    @staticmethod
    def template():
        # A missing example must not prevent work on unrelated projects.
        try:
            return settings.checked_brief(read_object(ROOT / "examples/research/nonlocal-continuity.json"))
        except Problem:
            return None

    def register(self, body, *, new):
        root = web_files.workspace_path(body, opening=not new)
        if new:
            create(root, body.get("brief"), refs=web_files.references(body.get("refs", [])))
        with Store(root) as store:
            _, state = store.load()
            item = dict(path=str(root), topic=state["brief"]["topic"], opened=now())
        stat = (root / DATABASE).stat()
        item["identity"] = [stat.st_dev, stat.st_ino]
        wid = digest(item["path"])[:24]
        with self.lock:
            recent = self.recent()
            recent.pop(wid, None)
            recent[wid] = item
            store_json(self.file, dict(list(recent.items())[-40:]))
        return dict(id=wid, path=str(root))

    def get_root(self, wid):
        with self.lock:
            item = self.recent().get(wid)
        must(item, "请先选择或打开课题目录。", 404)
        root = Path(item["path"])
        must(root.resolve() == root and (root / DATABASE).is_file(), "目录不可用。请重新选择课题目录。", 409)
        stat = (root / DATABASE).stat()
        must([stat.st_dev, stat.st_ino] == item["identity"], "目录中的工作区已替换，请重新打开。", 409)
        return root

    def dispatch(self, method, parts, body):
        try:
            if method == "POST" and parts[-1:] not in (["pause"], ["report"], ["open"], ["parse"]):
                must(version() == self.engine, "本机代码已更新，请重启 Pólya 网页服务后再操作。", 409)
            if method == "GET":
                if parts == ["session"]:
                    return dict(token=self.token)
                if not parts:
                    with self.lock:
                        items = [
                            dict(id=k, path=v["path"], topic=v["topic"], opened=v["opened"])
                            for k, v in reversed(list(self.recent().items()))
                        ]
                    return dict(
                        recent=items,
                        defaults=settings.brief("", ""),
                        roles=sorted(settings.ROLES),
                        template=self.template(),
                        standard_prices=pricing.STANDARD_PRICES,
                        pricing=pricing.PRICING,
                    )
            if method == "POST":
                if parts == ["models"]:
                    provider = body.get("provider", "openai")
                    must(
                        body.keys() <= {"refresh", "provider"} and provider in settings.PROVIDERS,
                        "模型目录只接受执行方式和刷新选项。",
                    )
                    return self.models.get(refresh=flag(body, "refresh"), provider=provider)
                if parts == ["parse"]:
                    return web_files.import_brief(body.get("file"))
                if parts == ["directories"]:
                    return web_files.child_projects(body)
                if parts in (["create"], ["open"]):
                    return self.register(body, new=parts == ["create"])
            must(parts, "接口不存在。", 404)
            wid, route = parts[0], parts[1:]
            if method == "DELETE" and not route:
                with self.lock:
                    recent = self.recent()
                    must(wid in recent, "没有该记录。", 404)
                    del recent[wid]
                    store_json(self.file, recent)
                return dict(forgotten=True)
            with Store(self.get_root(wid)) as store:
                if method == "GET":
                    return self.read(store, route)
                if method == "POST" and len(route) == 1:
                    return self.change(store, wid, route[0], body)
                raise Problem(405, "请求方式无效。")
        except (sqlite3.Error, OSError) as exc:
            raise Problem(409, "无法访问课题目录或数据库，请检查文件位置、格式和读写权限。") from exc
        except (ValueError, KeyError, TypeError, OverflowError) as exc:
            raise Problem(422, "请检查课题数据、配置和输入格式。") from exc

    def read(self, store, route):
        if not route:
            return snapshot(store)
        if route == ["activity"]:
            return activity(store)
        if route == ["report.zip"]:
            data = report.snapshot(store)
            revision = data["status"]["revision"]
            return Resource(web_files.archive(report.documents(data)), "application/zip", f"research-r{revision}.zip")
        if route == ["report"]:
            data = report.snapshot(store)
            return dict(text=report.markdown(data["state"], data["status"]))
        if len(route) == 2:
            if route[0] == "checkpoints":
                return store.load(natural(route[1]))[1]
            if route[0] == "calls":
                row = store.db.execute("SELECT * FROM calls WHERE id=?", (natural(route[1]),)).fetchone()
                must(row and row["result"], "没有对应的完整结构化返回。", 404)
                value = json.loads(row["result"])
                must(digest(value) == row["result_digest"], "调用记录已改变。", 409)
                return dict(result=value, call=report.call_details(row))
        if len(route) in (3, 4) and route[0] == "pages":
            state = store.load(natural(route[1]))[1]
            src = state["sources"].get(route[2])
            must(src and src["files"], "尚未取得该原文。", 404)
            name = src["original"]
            store.read_artifact(name, src["files"][name])
            pages = sources.local_pages(store, src)
            if len(route) == 4:
                item = state["evidence"].get(route[3])
                must(
                    item and item["source"] == route[2] and item["status"] == "rejected",
                    "未找到该原文对应的定位失败记录。",
                    404,
                )
                return dict(pages=pages, diagnostic=location_diagnostic(store, src, pages, item, state["literature"]))
            return dict(pages=pages)
        if len(route) == 3 and route[0] == "diff":
            return dict(text=report.compare(store, natural(route[1]), natural(route[2])))
        if len(route) == 4 and route[0] == "artifact":
            return web_files.resource(store, natural(route[1]), route[2], route[3])
        raise Problem(404, "没有这份研究材料。")

    def change(self, store, wid, action, body):
        if action == "pause":
            must(store.active(), "当前没有活动进程。", 409)
            store.pause()
            return dict(requested=True)
        if action == "report":
            return dict(path=report.export(store))
        stamp = body.get("stamp")
        must(isinstance(stamp, str) and stamp, "请先刷新检查点。", 409)
        store.expected = stamp
        if action == "prepare":
            terms = ready(store, body)
            ticket = secrets.token_urlsafe()
            with self.lock:
                self.tickets = {k: t for k, t in self.tickets.items() if t[0] > time.monotonic() and t[1] != wid}
                self.tickets[ticket] = (time.monotonic() + 300, wid, stamp, terms)
            return dict(ticket=ticket, terms=terms)
        if action == "launch":
            must(flag(body, "confirmed"), "请明确确认执行方式、用量和资料授权。", 403)
            with self.lock:
                ticket = self.tickets.pop(body.get("ticket"), None)
            must(
                ticket and ticket[0] > time.monotonic() and ticket[1:3] == (wid, stamp),
                "启动确认已失效，请重新检查。",
                409,
            )
            terms = ticket[3]
            options = terms["options"]
            must(terms == ready(store, options), "启动条件已改变，请重新检查。", 409)
            args = argparse.Namespace(workspace=store.root, expected=stamp, **options)
            # The normal CLI runner rechecks the approved stamp *under* its
            # exclusive OS lock, including changes made while it was starting.
            if args.action == "probe":
                return operations.probe(store, args)
            return operations.background(args)
        if action == "brief":
            must(isinstance(body.get("brief"), dict), "请提供课题描述。")
            manage.sync(store, proposed=body["brief"], accept_goal=flag(body, "accept_goal"))
            with self.lock:
                items = self.recent()
                if wid in items:
                    items[wid]["topic"] = body["brief"]["topic"]
                    store_json(self.file, items)
        elif action == "sync":
            manage.sync(
                store, accept_goal=flag(body, "accept_goal"), rescan=flag(body, "rescan"), rewrite=flag(body, "rewrite")
            )
        elif action == "config":
            manage.configure(store, body.get("config"))
            with self.lock:
                self.tickets = {k: t for k, t in self.tickets.items() if t[1] != wid}
        elif action == "sources":
            key = source_edit(store, body)
            return dict(revision=store.load()[0], source_id=key)
        elif action == "remove-source":
            manage.remove_source(store, body.get("id"))
        elif action == "amend":
            must(isinstance(body.get("statement"), str), "请填写命题陈述。")
            manage.amend(store, natural(body["revision"]), body["claim"], body["statement"])
        elif action == "restore":
            manage.restore(store, natural(body["revision"]))
        elif action == "upgrade":
            manage.upgrade(store)
        elif action == "accept":
            must(flag(body, "confirmed"), "需要作者确认。")
            manage.accept(store, natural(body["revision"]))
        else:
            raise Problem(404, "没有这项研究操作。")
        return dict(revision=store.load()[0])
