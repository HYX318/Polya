#!/usr/bin/env python3
"""Pólya 本地科研工作台与数学论文编辑器。"""
import argparse
import hashlib
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path
import re
from dataclasses import dataclass
import secrets
import shutil
import subprocess
import sys
import threading
import webbrowser
from urllib.parse import quote, unquote, urlsplit

import api_contract
import builds
import polishing
from model_config import configured_provider, load_project_env
from tasks import ACTIVE, TaskManager, capabilities
from workspace import Workspace, Problem

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "web"
TEXT_TYPES = {".tex", ".bib", ".sty", ".cls"}
MAX_BODY = 32 << 20


def data_root():
    if os.getenv("POLYA_DATA"):
        return Path(os.environ["POLYA_DATA"]).expanduser()
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/Pólya"
    return Path(os.getenv("XDG_DATA_HOME", Path.home() / ".local/share")) / "polya"


def choose_workspace_path(kind):
    titles = {"file": "选择 TeX 文件", "folder": "选择论文文件夹",
              "research-parent": "选择新课题的上级目录", "research-folder": "选择研究工作目录"}
    if kind not in titles:
        raise Problem(422, "请选择 TeX 文件或文件夹。")
    file_mode = kind == "file"
    title = titles[kind]
    if sys.platform == "darwin":
        script = '''ObjC.import("AppKit");
function run(args) {
    const app = $.NSApplication.sharedApplication;
    app.setActivationPolicy($.NSApplicationActivationPolicyAccessory);
    app.activateIgnoringOtherApps(true);
    const panel = $.NSOpenPanel.openPanel;
    const files = args[0] === "file";
    panel.canChooseFiles = files;
    panel.canChooseDirectories = !files;
    panel.canCreateDirectories = args[0] === "research-folder" || args[0] === "research-parent";
    if (panel.canCreateDirectories) panel.showsHiddenFiles = true;
    if (files) panel.allowedFileTypes = ["tex"];
    panel.allowsMultipleSelection = false;
    panel.message = args[1];
    panel.prompt = "选择";
    return panel.runModal === $.NSModalResponseOK ? ObjC.unwrap(panel.URL.path) : "";
}'''
        command = ["/usr/bin/osascript", "-l", "JavaScript", "-e", script, kind, title]
    elif shutil.which("zenity"):
        option = "--file-filter=TeX | *.[tT][eE][xX]" if file_mode else "--directory"
        command = ["zenity", "--file-selection", option, "--title", title]
    elif shutil.which("kdialog"):
        command = ["kdialog", "--title", title, "--getopenfilename" if file_mode else "--getexistingdirectory", str(Path.home())]
        if file_mode:
            command.append("TeX (*.[tT][eE][xX])")
    else:
        raise Problem(503, "当前桌面没有可用的选择器，请使用路径打开。")
    try:
        result = subprocess.run(command, capture_output=True)
    except OSError as exc:
        raise Problem(503, "无法打开系统选择器，请使用路径打开。") from exc
    if result.returncode:
        if sys.platform != "darwin" and result.returncode == 1 and not result.stderr.strip():
            return None
        raise Problem(503, "系统选择器未能打开，请重试或使用路径打开。")
    return os.fsdecode(result.stdout.removesuffix(b"\n")) or None


@dataclass
class Resource:
    content: bytes
    mime: str
    filename: str = ""


class Application:
    def __init__(self, data):
        from research.web import ResearchDesk
        self.data = Path(data).resolve()
        self.data.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.catalog_path = self.data / "recent.json"
        self.catalog = builds.load_json(self.catalog_path, {})
        self.lock = threading.RLock()
        self.picker_lock = threading.Lock()
        self.build_locks = {}
        self.workspaces = {}
        self.tasks = TaskManager(self.data)
        self.token = secrets.token_urlsafe(32)
        self.research = ResearchDesk(self.data, self.token, Resource)
        self.example = self.data / "examples" / "two-limits"
        if not self.example.exists():
            shutil.copytree(ROOT / "example", self.example, ignore=shutil.ignore_patterns(
                "*.aux", "*.log", "*.fls", "*.fdb_latexmk", "*.synctex.gz", "*.out", "*.toc",
                "*.bbl", "*.blg", "*.bcf", "*.run.xml", ".DS_Store"))
        self.dini_example = self.data / "examples" / "dini"
        if not self.dini_example.exists():
            self.dini_example.mkdir(mode=0o700, parents=True)
            shutil.copyfile(ROOT / "examples/dini/main.tex", self.dini_example / "main.tex")
        self.engines = builds.available_engines()

    def ws(self, wid):
        if wid not in self.catalog:
            raise Problem(404, "工作空间未打开，请重新选择目录。")
        if wid not in self.workspaces:
            directory = self.data / "workspaces" / wid
            directory.mkdir(parents=True, mode=0o700, exist_ok=True)
            record = self.catalog[wid]
            path = Path(record["path"])
            single = record.get("single_file")
            self.workspaces[wid] = Workspace(path.parent if single else path, wid, directory,
                                             only_file=path.name if single else None)
        return self.workspaces[wid]

    def preferences(self, wid, body=None) -> api_contract.Preferences:
        global_file = self.data / "preferences.json"
        main = self.catalog[wid]["main_id"]
        local_file = self.data / "workspaces" / wid / ("preferences-" + main + ".json")
        global_rules = builds.load_json(global_file, {"global": (ROOT / "STYLE.md").read_text()})
        local = builds.load_json(local_file)
        if local is None:
            template = (ROOT / "PAPER.md").read_text(encoding="utf8")
            anchors = re.search(r"<!-- anchors: (.*?) -->", template)
            labels = {c["label"] for c in self.ws(wid).outline(main)["claims"]}
            matches = anchors and anchors[1].split() and set(anchors[1].split()) <= labels
            local = {"paper": template if matches else "", "auto_compile": False}
        if body is not None:
            if any(k in body and not isinstance(body[k], str) for k in ("paper", "global")):
                raise Problem(422, "约定应为文本。")
            if "global" in body:
                global_rules["global"] = body["global"]
                builds.save_json(global_file, global_rules)
            local.update({k: body[k] for k in ("paper", "auto_compile") if k in body})
            builds.save_json(local_file, local)
        return dict(**global_rules, **local)

    def select_tex(self, ws, record, *, name=None, fid=None) -> api_contract.Workspace:
        """Open the requested source, retaining the document that supplies its context."""
        tex = {f["id"]: f for f in ws.files() if f["kind"] == "tex"}
        if not tex:
            raise Problem(422, "该文件夹中没有可打开的 .tex 文件。")
        mains = [dict(id=f["id"], path=f["path"]) for f in tex.values() if f["main_candidate"]]
        previous = record.get("main_id")
        if name is not None:
            fid = next((i for i, f in tex.items() if f["path"] == name), "")
        elif fid is None:
            # Reopen the previous file if it still exists. A directory of
            # standalone fragments needs no synthetic document or wrapper.
            default = mains or list(tex.values())
            fid = next((i for i in (record.get("focus_id"), previous) if i in tex), None)
            if not fid:
                fid = next((f["id"] for f in default if f["path"] == "main.tex"), default[0]["id"])
        if not isinstance(fid, str) or fid not in tex:
            raise Problem(422, "请选择当前项目中的 .tex 文件。")

        root = fid
        if not tex[fid]["main_candidate"]:
            # Use the real index, including nested inputs, comment masking and
            # path checks. An unrelated broken document must not block opening.
            candidates = sorted(mains, key=lambda m: (m["id"] != previous, m["path"] != "main.tex"))
            if previous in tex and previous != fid and not tex[previous]["main_candidate"]:
                # A standalone proof can itself include another TeX fragment.
                candidates.insert(0, tex[previous])
            for candidate in candidates:
                try:
                    outline = ws.outline(candidate["id"])
                except (Problem, OSError):
                    continue
                if fid in outline["revisions"]:
                    root = candidate["id"]
                    break
        if root == fid:
            # Resolve the index before changing the saved focus, so an
            # unreadable file leaves the current document usable.
            ws.outline(root)
        record.update(main_id=root, focus_id=fid, mains=mains, name=Path(record["path"]).name, opened=builds.now())
        builds.save_json(self.catalog_path, self.catalog)
        return record

    def register(self, path) -> api_contract.Workspace:
        if not isinstance(path, str) or not path.strip():
            raise Problem(422, "请选择本地论文目录或 TeX 文件。")
        selected = Path(path).expanduser().resolve()
        source = selected if selected.is_file() else None
        root = selected
        if source is not None:
            if source.suffix.lower() != ".tex":
                raise Problem(422, "请选择 .tex 文件。")
            # Reuse a previously opened project so its history and sibling
            # inputs remain accessible when selecting a nested file.
            known = (Path(w["path"]) for w in self.catalog.values() if not w.get("single_file"))
            root = max((p for p in known if source.is_relative_to(p)),
                       key=lambda p: len(p.parts), default=source.parent)
        if not root.is_dir() or (root.is_relative_to(self.data) and root not in (self.example, self.dini_example)):
            raise Problem(422, "请选择具体的论文文件夹。")
        single = root == root.parent or root == Path.home() or self.data.is_relative_to(root)
        if single and not source:
            raise Problem(422, "请选择具体的论文文件夹或单个 .tex 文件。")
        entry = source if single else root
        wid = hashlib.sha256(os.fsencode(entry)).hexdigest()[:32]
        created = wid not in self.catalog
        if created:
            self.catalog[wid] = dict(id=wid, path=str(entry), main_id=None, single_file=single)
        try:
            name = source.relative_to(root).as_posix() if source else None
            return self.select_tex(self.ws(wid), self.catalog[wid], name=name)
        except Exception:
            if created:
                self.catalog.pop(wid, None)
                self.workspaces.pop(wid, None)
            raise

    def outline(self, ws, wid, main, *, with_review_index=False) -> api_contract.Outline:
        outline = ws.outline(main)
        if not with_review_index:
            outline.pop("context_passages", None)
            outline.pop("polish_exclusions", None)
        directory = self.data / "workspaces" / wid / "builds"
        success = builds.load_json(directory / main / "success.json")
        if success and builds.current(ws, success):
            for claim in outline["claims"]:
                number = success.get("numbers", {}).get(claim.get("label"))
                if number:
                    claim["number"] = number
        return outline

    def start(self, ws, wid, main, body, old_id=None, *, issue_id=None):
        if body.get("main_id", main) != main:
            raise Problem(409, "主文件已切换，请重新选择目标。")
        mode = body.get("mode", "polish")
        if mode not in ("language_flow", "joint", "polish", "literature", "reasoning"):
            raise Problem(422, "请选择任务模式。")
        if mode in ("polish", "language_flow"):
            body = dict(body, mode=mode, web_search=False, reference_ids=[])
        if body.get("provider") not in ("demo", "codex", "openai"):
            raise Problem(422, "请选择模型服务。")
        if body["provider"] != "demo":
            if body["provider"] != configured_provider():
                raise Problem(409, "该任务的模型服务与 POLYA_PROVIDER 不一致，请切回原服务或新建任务。")
            if body.get("consent") is not True:
                raise Problem(422, "启动模型前请确认提供所列手稿上下文。")
        frozen = ws.freeze(main, body.get("revision"), body.get("targets", []), mode)
        edit_scope = body.get("edit_scope", "selected_ranges")
        if edit_scope not in ("selected_ranges", "none"):
            raise Problem(422, "请选择有效的修改范围。")
        instructions = body.get("instructions", "")
        if not isinstance(instructions, str):
            raise Problem(422, "任务要求需要文本。")
        frozen["edit_scope"] = "none" if mode in ("literature", "reasoning") or re.search(
            r"只(?:读|审阅|审查|提建议)|不(?:要)?(?:写回|改稿|改正文)", instructions) else edit_scope
        frozen["protect_math"] = bool(re.search(r"不(?:要)?(?:动|改|改动)公式|保留公式", instructions))
        if re.search(r"(?:不要动|不要改|不动|保留)(?:定理|引理)?陈述", instructions):
            statements = [r for c in ws.outline(main)["claims"] for r in c["statement"]]
            if frozen["edit_scope"] != "none" and any(
                t["file_id"] == r["file_id"] and t["start"] < r["end"] and r["start"] < t["end"]
                for t in frozen["targets"] for r in statements
            ):
                raise Problem(422, "当前选区含受保护的陈述，请仅选中需要修改的证明。")
        outline = self.outline(ws, wid, main, with_review_index=True)
        if "review_scope" in body:
            frozen["review_scope"] = body["review_scope"]
        refs = body.get("reference_ids", [])
        if not isinstance(refs, list) or not all(isinstance(fid, str) for fid in refs):
            raise Problem(422, "请选择文献文件。")
        frozen["reference_ids"] = list(dict.fromkeys(refs))
        context_files = {}
        for fid in dict.fromkeys(outline["files"] + refs):
            path = ws.path(fid)
            if path.suffix.lower() in TEXT_TYPES:
                source = ws.read(fid)
                context_files[path.relative_to(ws.root).as_posix()] = source["text"]
                if fid not in outline["files"]:
                    frozen.setdefault("extra_revisions", {})[fid] = source["revision"]
                elif source["revision"] != frozen["revisions"][fid]:
                    raise Problem(409, "上下文版本已改变，请刷新后重试。")
            elif fid in refs and path.suffix.lower() == ".pdf":
                from pdf_reference import extract_reference
                raw = ws.bytes(fid)
                context_files[path.relative_to(ws.root).as_posix()] = extract_reference(raw)
                frozen.setdefault("extra_revisions", {})[fid] = hashlib.sha256(raw).hexdigest()
            elif fid in refs:
                raise Problem(422, "请选择 TeX、BibTeX 或 PDF 文献。")
        if ws.stale(frozen) or outline["revision"] != frozen["revision"]:
            raise Problem(409, "读取上下文时稿件已修改，请刷新选区。")
        prefs = self.preferences(wid)
        context = dict(files=context_files, outline=outline,
                       reference_paths=[ws.path(fid).relative_to(ws.root).as_posix() for fid in frozen["reference_ids"]],
                       preferences=prefs["global"] + "\n" + prefs["paper"])
        if old_id:
            return self.tasks.retry(wid, old_id, frozen, context, body, body.get("patch_id"),
                                    issue_id=issue_id)
        return self.tasks.start(wid, frozen, context, body)

    def dispatch(self, method, uri, body):
        parts = [unquote(p) for p in urlsplit(uri).path.split("/") if p]
        if not parts or parts[0] != "api":
            if method != "GET":
                raise Problem(405, "请求方式无效。")
            name = "/".join(parts) or "index.html"
            asset = (STATIC / name).resolve()
            if not asset.is_relative_to(STATIC) or not asset.is_file() or asset.suffix not in (
                    ".html", ".js", ".css", ".woff2", ".svg", ".png", ".ico"):
                raise Problem(404, "资源不存在。")
            return asset
        if parts == ["api", "session"] and method == "GET":
            provider = configured_provider()
            return dict(token=self.token, example=str(self.example), dini_example=str(self.dini_example),
                        math_writing=polishing.skill_info(), real_provider=provider, independent_polish_review=True,
                        providers=capabilities(provider), engines=self.engines,
                        language_flow=True, scoped_reviews=True, contextual_passages=True, issue_replies=True, targeted_literature_search=True,
                        pdf_text=bool(shutil.which("pdftotext")))
        if parts == ["api", "pick-folder"] and method == "POST":
            if not self.picker_lock.acquire(blocking=False):
                raise Problem(409, "系统选择器已经打开。")
            try:
                return {"path": choose_workspace_path(body.get("kind", "folder"))}
            finally:
                self.picker_lock.release()
        if parts[1:2] == ["research"]:
            return self.research.dispatch(method, parts[2:], body)
        if parts[1:2] != ["workspaces"]:
            raise Problem(404, "接口不存在。")
        with self.lock:
            if len(parts) == 2:
                if method == "GET":
                    return sorted(self.catalog.values(), key=lambda r: r["opened"], reverse=True)
                if method == "POST":
                    return self.register(body.get("path"))
                raise Problem(405, "请求方式无效。")
            wid = parts[2]
            ws = self.ws(wid)
            record = self.catalog[wid]
            branch = parts[3:]
            main = record["main_id"]
            directory = self.data / "workspaces" / wid / "builds"
            if not branch:
                if method == "GET":
                    return record
                if method == "PATCH":
                    fid = body.get("file_id", body.get("main_id"))
                    if not isinstance(fid, str):
                        raise Problem(422, "请选择 TeX 文件。")
                    return self.select_tex(ws, record, fid=fid)
                if method == "DELETE":
                    self.catalog.pop(wid)
                    self.workspaces.pop(wid, None)
                    builds.save_json(self.catalog_path, self.catalog)
                    return {"removed": True}
            if branch == ["files"] and method == "GET":
                return ws.files()
            if len(branch) == 2 and branch[0] in ("files", "raw"):
                fid = branch[1]
                if branch[0] == "raw" and method == "GET":
                    path = ws.path(fid)
                    if path.suffix.lower() not in (".pdf", ".jpg", ".jpeg", ".png", ".eps"):
                        raise Problem(422, "请选择 PDF 或图像资源。")
                    return Resource(ws.bytes(fid), mimetypes.guess_type(path.name)[0] or "application/octet-stream")
                if branch[0] == "files":
                    if method == "GET":
                        return ws.read(fid)
                    if method == "PUT":
                        ws.save(fid, body["text"], body["revision"])
                        return ws.read(fid)
            if branch == ["outline"] and method == "GET":
                return self.outline(ws, wid, main)
            if branch == ["bindings"] and method == "POST":
                ws.bind(main, body["revision"], body["claim_id"], body["proof_range_id"])
                return self.outline(ws, wid, main)
            if branch == ["preferences"] and method in ("GET", "PUT"):
                return self.preferences(wid, body if method == "PUT" else None)
            if branch == ["changes"] and method == "GET":
                return ws.changes()
            if len(branch) == 3 and branch[::2] == ["changes", "undo"] and method == "POST":
                return ws.undo(branch[1])
            if branch == ["tasks"]:
                if method == "GET":
                    return self.tasks.list(wid)
                if method == "POST":
                    return self.start(ws, wid, main, body)
            if len(branch) in (2, 3) and branch[0] == "tasks":
                tid = branch[1]
                task = self.tasks.reconcile(wid, tid, ws)
                if method == "GET" and len(branch) == 2:
                    return dict(task, stale=ws.stale(self.tasks.get_frozen(wid, tid)))
                if method == "GET" and branch[2:] == ["events"]:
                    return task["events"]
                if method == "POST" and len(branch) == 3:
                    action = branch[2]
                    if action == "cancel":
                        return self.tasks.cancel(wid, tid)
                    if task["main_id"] != main:
                        raise Problem(409, "请先切回该任务的主文件。")
                    mode = body.get("mode", task["mode"])
                    if action == "retry" and task["mode"] != "polish" and body.keys() <= {"consent"}:
                        mode = "language_flow"
                    convert = mode in ("language_flow", "polish") and task["mode"] != mode
                    if convert and task["status"] in ACTIVE:
                        raise Problem(409, "请先结束当前审查，再按语言与逻辑重审。")
                    # An explicitly requested change of review scope can start with the currently
                    # configured service. Clients that did not identify the new mode keep their provider.
                    provider = (configured_provider() if convert and body.get("mode") == mode
                                and task["provider"] != "demo" else task["provider"])
                    if action == "retry" and "issue_id" in body:
                        if any(key not in ("issue_id", "consent", "web_search", "mode") for key in body) or mode not in (task["mode"], "language_flow"):
                            raise Problem(422, "单项复核沿用原问题的范围和参考材料。")
                        web = body.get("web_search", False)
                        if type(web) is not bool or (web and (task["provider"] == "demo" or mode in ("polish", "language_flow"))):
                            raise Problem(422, "公开文献检索仅适用于真实模型的数学或文献审查。")
                        issue = next((i for i in task["issues"] if i["id"] == body["issue_id"]), None)
                        if issue is None:
                            raise Problem(404, "这项任务中找不到所选问题。")
                        old = self.tasks.get_frozen(wid, tid)
                        if ws.stale(dict(old, extra_revisions={}) if convert else old):
                            raise Problem(409, "稿件已变，请在当前版本重新选择原文审查。")
                        selections = [s for s, t in zip(old["selections"], old["targets"])
                                      if t["id"] == issue["target_id"]]
                        if len(selections) != 1:
                            raise Problem(422, "这条旧意见缺少可核对的选区，请重新选中原文。")
                        request = dict(mode=mode, provider=provider, revision=old["revision"],
                                       targets=selections, review_scope="selected",
                                       edit_scope="none", web_search=web, consent=body.get("consent") is True,
                                       instructions="" if convert else task.get("instructions", ""),
                                       reference_ids=old.get("reference_ids", list(old.get("extra_revisions", {}))))
                        if convert:
                            return self.start(ws, wid, main, request)
                        return self.start(ws, wid, main, request, tid, issue_id=issue["id"])
                    if action == "retry" or (action == "feedback" and body.get("action") == "regenerate"):
                        old = self.tasks.get_frozen(wid, tid)
                        if ws.stale(dict(old, extra_revisions={}) if convert else old) and not body.get("targets"):
                            raise Problem(409, "稿件已变，请在当前版本重新选择范围后启动审查。")
                        selections = old["selections"]
                        pid = body.get("patch_id") or (body.get("id") if action == "feedback" else None)
                        if pid and not body.get("targets"):
                            wanted = next((p["target_id"] for p in task["patches"] if p["id"] == pid), None)
                            if wanted is None:
                                raise Problem(404, "未找到需要重新审阅的建议。")
                            selections = [sel for sel,t in zip(selections, old["targets"]) if t["id"] == wanted]
                        request = dict(mode=mode, provider=provider, revision=old["revision"],
                                       targets=selections, reference_ids=old.get("reference_ids", list(old.get("extra_revisions", {}))),
                                       edit_scope=old.get("edit_scope", "selected_ranges"), instructions="" if convert else task.get("instructions", ""),
                                       web_search=task.get("web_search", False))
                        if not pid and "targets" not in body and "review_scope" in old:
                            request["review_scope"] = old["review_scope"]
                        request.update(body)
                        if action == "feedback":
                            comment = body.get("text", "")
                            if comment:
                                request["instructions"] = request["instructions"] + "\n" + comment
                            request["patch_id"] = body.get("id") or body.get("patch_id")
                        if convert and task["edit_scope"] == "none":
                            request["edit_scope"] = "none"
                        return self.start(ws, wid, main, request, None if convert else tid)
                    if action == "feedback":
                        return self.tasks.feedback(wid, tid, body)
                    if action == "apply":
                        if body.get("revision") != task["revision"]:
                            raise Problem(409, "建议版本已变化，请刷新后再接受。")
                        return self.tasks.apply(wid, tid, body, ws)
            if branch == ["builds"] and method == "GET":
                return builds.latest(ws, directory, main, wid)
            if len(branch) in (2, 3) and branch[0] == "builds" and method == "GET":
                bid = branch[1]
                if not re.fullmatch("[0-9a-f]{32}", bid):
                    raise Problem(404, "编译记录不存在。")
                matches = list(directory.glob("*/" + bid + "/build.json"))
                if len(matches) == 1:
                    if len(branch) == 2:
                        return builds.load_json(matches[0])
                    pdf = matches[0].with_name("output.pdf")
                    if branch[2] == "pdf" and pdf.is_file():
                        return pdf
                raise Problem(404, "编译产物不存在。")
            if branch != ["builds"] or method != "POST":
                raise Problem(404, "接口不存在或请求方式无效。")
            if body.get("trusted") is not True:
                raise Problem(422, "请明确授权编译受信任的项目。")
            if not any(f["id"] == main and f["main_candidate"] for f in ws.files()):
                raise Problem(422, "当前是独立 TeX 片段。编译 PDF 请选择含有 documentclass 的主文件。")
            build_lock = self.build_locks.setdefault((wid, main), threading.Lock())
        if not build_lock.acquire(blocking=False):
            raise Problem(409, "该主文件正在编译，请稍后刷新。")
        try:
            return builds.compile_paper(ws, directory, main, wid, body.get("engine"))
        finally:
            build_lock.release()


class Handler(BaseHTTPRequestHandler):
    server_version = "Polya/1"

    def handle_request(self):
        app = self.server.app
        port = self.server.server_address[1]
        host = self.headers.get("Host", "")
        try:
            if host not in (f"127.0.0.1:{port}", f"localhost:{port}"):
                raise Problem(403, "请从启动时显示的本机地址打开。")
            origin = self.headers.get("Origin")
            if (origin and origin != "http://" + host) or self.headers.get("Sec-Fetch-Site") == "cross-site":
                raise Problem(403, "来源不匹配，请回到本地编辑器。")
            path = urlsplit(self.path).path
            session = path in ("/api/session", "/api/research/session")
            if unquote(path).lstrip("/").startswith("api/") and not session:
                cookies = self.headers.get("Cookie", "").split(";")
                if not any(secrets.compare_digest(c.strip(), "polya=" + app.token) for c in cookies):
                    raise Problem(403, "本地会话已失效，请刷新页面。")
            payload = {}
            if self.command != "GET":
                if not secrets.compare_digest(self.headers.get("X-Polya-Token", ""), app.token):
                    raise Problem(403, "缺少有效的本机会话令牌，请刷新页面。")
                length = int(self.headers.get("Content-Length", "0"))
                limit = MAX_BODY
                if self.command == "POST" and path == "/api/research/create":
                    limit = 90 << 20  # 64 MiB of base64-encoded references plus the brief
                elif re.fullmatch(r"/api/research/(parse|[a-f0-9]{24}/sources)", path):
                    limit = 45 << 20
                if not 0 <= length <= limit:
                    raise Problem(413, "请求过大，请缩小选区。")
                if length:
                    payload = json.loads(self.rfile.read(length))
                    if not isinstance(payload, dict):
                        raise Problem(422, "请求需要 JSON 对象。")
            result = app.dispatch(self.command, self.path, payload)
            if isinstance(result, Path):
                self.send_payload(200, result.read_bytes(), mimetypes.guess_type(result.name)[0] or "application/octet-stream")
            elif isinstance(result, Resource):
                self.send_payload(200, result.content, result.mime, filename=result.filename)
            else:
                self.send_json(200, result, session=session)
        except Problem as exc:
            self.send_json(exc.status, {"code": HTTPStatus(exc.status).name, "error": str(exc), "message": str(exc)})
        except (KeyError, ValueError, TypeError) as exc:
            self.send_json(422, {"code": "INVALID_INPUT", "error": f"输入无效，请重新选择文件或范围。{exc}"})
        except (FileNotFoundError, PermissionError, UnicodeError) as exc:
            self.send_json(409, {"code": "FILE_CHANGED", "error": "文件不可读或已移动，请刷新工作空间。"})
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as exc:
            print("Pólya request failed:", type(exc).__name__, file=sys.stderr)
            self.send_json(500, {"code": "LOCAL_ERROR", "error": "本地操作失败，请核对文件权限并刷新。"})

    do_GET = do_POST = do_DELETE = do_PATCH = do_PUT = handle_request

    def send_json(self, status, value, session=False):
        self.send_payload(status, json.dumps(value, ensure_ascii=False).encode(), "application/json; charset=utf-8", session)

    def send_payload(self, status, content, mime, session=False, filename=""):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(content)))
        if filename and re.fullmatch("[A-Za-z0-9_.-]+", filename):
            self.send_header("Content-Disposition", 'attachment; filename="' + filename + '"')
        elif filename:
            self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + quote(filename, safe=""))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-src 'self' blob:; object-src 'self'; frame-ancestors 'self'; base-uri 'none'; form-action 'none'")
        if session:
            self.send_header("Set-Cookie", f"polya={self.server.app.token}; Path=/api/; HttpOnly; SameSite=Strict")
        self.end_headers()
        self.wfile.write(content)

    def log_message(self, *args):
        pass


def open_browser(url):
    try:
        if webbrowser.open_new_tab(url):
            return
    except (OSError, webbrowser.Error):
        pass
    print(f"请在浏览器中打开 {url}", file=sys.stderr, flush=True)


def main():
    if sys.argv[1:2] == ["research"]:
        from research.cli import main as research_main
        return research_main(sys.argv[2:])
    p = argparse.ArgumentParser(description=__doc__)
    p.epilog = "自主科研命令请运行 python3 polya.py research --help"
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--data", type=Path, default=data_root())
    p.add_argument("--no-browser", action="store_true", help="仅启动服务，手动打开地址")
    p.add_argument("--research", action="store_true", help="直接打开科研工作台，不自动选择目录或启动研究")
    args = p.parse_args()
    try:
        load_project_env()
        if not args.research:
            configured_provider()
    except (OSError, ValueError) as exc:
        p.exit(1, f"模型配置无效。{exc}\n")
    os.umask(0o077)
    try:
        import fcntl
        args.data.mkdir(mode=0o700, exist_ok=True, parents=True)
        with (args.data / "server.lock").open("a") as lock, ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                p.exit(1, "此数据目录已有运行中的 Pólya 进程。\n")
            server.app = Application(args.data)
            url = f"http://127.0.0.1:{server.server_port}" + ("/research.html" if args.research else "")
            print(f"Pólya   {url}   Ctrl-C 退出", flush=True)
            if not args.no_browser:
                threading.Thread(target=open_browser, args=(url,), daemon=True).start()
            server.serve_forever()
    except KeyboardInterrupt:
        pass
    except OSError as exc:
        p.exit(1, f"本地服务无法启动：{exc}\n")


if __name__ == "__main__":
    sys.exit(main())
