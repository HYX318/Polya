"""Workspace selection, application services and editor HTTP routes."""

import hashlib
import os
import re
import secrets
import shutil
import threading
from pathlib import Path
from urllib.parse import unquote, urlsplit

from polya.api.picker import choose_workspace_path
from polya.api.research import ResearchDesk
from polya.api.resources import build_output, raw_file, static_asset
from polya.core.contracts import editor as api_contract
from polya.core.errors import Problem
from polya.core.paths import RESOURCES, ROOT
from polya.core.storage import load_json, now, store_json
from polya.editor.requests import freeze_request, read_context
from polya.editor.retries import prepare_retry
from polya.editor.tasks import TaskManager
from polya.manuscript import builds
from polya.manuscript.workspace import Workspace
from polya.providers.codex import capabilities
from polya.providers.config import configured_provider
from polya.review import polishing


class Application:
    def __init__(self, data):
        self.data = Path(data).resolve()
        self.data.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.catalog_path = self.data / "recent.json"
        self.catalog = load_json(self.catalog_path, {})
        self.lock = threading.RLock()
        self.picker_lock = threading.Lock()
        self.build_locks = {}
        self.workspaces = {}
        self.tasks = TaskManager(self.data)
        self.token = secrets.token_urlsafe(32)
        self.research = ResearchDesk(self.data, self.token)
        self.example = self.data / "examples" / "two-limits"
        if not self.example.exists():
            shutil.copytree(
                ROOT / "examples/multi-file",
                self.example,
                ignore=shutil.ignore_patterns(
                    "*.aux",
                    "*.log",
                    "*.fls",
                    "*.fdb_latexmk",
                    "*.synctex.gz",
                    "*.out",
                    "*.toc",
                    "*.bbl",
                    "*.blg",
                    "*.bcf",
                    "*.run.xml",
                    ".DS_Store",
                ),
            )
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
            self.workspaces[wid] = Workspace(
                path.parent if single else path, wid, directory, only_file=path.name if single else None
            )
        return self.workspaces[wid]

    def preferences(self, wid, body=None) -> api_contract.Preferences:
        global_file = self.data / "preferences.json"
        main = self.catalog[wid]["main_id"]
        local_file = self.data / "workspaces" / wid / ("preferences-" + main + ".json")
        global_rules = load_json(global_file, {"global": (RESOURCES / "STYLE.md").read_text()})
        local = load_json(local_file)
        if local is None:
            template = (RESOURCES / "PAPER.md").read_text(encoding="utf8")
            anchors = re.search(r"<!-- anchors: (.*?) -->", template)
            labels = {c["label"] for c in self.ws(wid).outline(main)["claims"]}
            matches = anchors and anchors[1].split() and set(anchors[1].split()) <= labels
            local = {"paper": template if matches else "", "auto_compile": False}
        if body is not None:
            if any(k in body and not isinstance(body[k], str) for k in ("paper", "global")):
                raise Problem(422, "约定应为文本。")
            if "global" in body:
                global_rules["global"] = body["global"]
                store_json(global_file, global_rules)
            local.update({k: body[k] for k in ("paper", "auto_compile") if k in body})
            store_json(local_file, local)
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
        record.update(main_id=root, focus_id=fid, mains=mains, name=Path(record["path"]).name, opened=now())
        store_json(self.catalog_path, self.catalog)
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
            root = max(
                (p for p in known if source.is_relative_to(p)), key=lambda p: len(p.parts), default=source.parent
            )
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
        success = load_json(directory / main / "success.json")
        if success and builds.current(ws, success):
            for claim in outline["claims"]:
                number = success.get("numbers", {}).get(claim.get("label"))
                if number:
                    claim["number"] = number
        return outline

    def start(self, ws, wid, main, body, old_id=None, *, issue_id=None):
        frozen, body = freeze_request(ws, main, body)
        outline = self.outline(ws, wid, main, with_review_index=True)
        context = read_context(ws, frozen, outline, body)
        prefs = self.preferences(wid)
        context["preferences"] = prefs["global"] + "\n" + prefs["paper"]
        if old_id:
            return self.tasks.retry(wid, old_id, frozen, context, body, body.get("patch_id"), issue_id=issue_id)
        return self.tasks.start(wid, frozen, context, body)

    def dispatch(self, method, uri, body):
        parts = [unquote(p) for p in urlsplit(uri).path.split("/") if p]
        if not parts or parts[0] != "api":
            if method != "GET":
                raise Problem(405, "请求方式无效。")
            return static_asset(parts)
        if parts == ["api", "session"] and method == "GET":
            provider = configured_provider()
            return dict(
                token=self.token,
                example=str(self.example),
                dini_example=str(self.dini_example),
                math_writing=polishing.skill_info(),
                real_provider=provider,
                independent_polish_review=True,
                providers=capabilities(provider),
                engines=self.engines,
                language_flow=True,
                scoped_reviews=True,
                contextual_passages=True,
                issue_replies=True,
                targeted_literature_search=True,
                pdf_text=bool(shutil.which("pdftotext")),
            )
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
        return self._workspaces(method, parts[2:], body)

    def _workspaces(self, method, route, body):
        with self.lock:
            if not route:
                if method == "GET":
                    return sorted(self.catalog.values(), key=lambda r: r["opened"], reverse=True)
                if method == "POST":
                    return self.register(body.get("path"))
                raise Problem(405, "请求方式无效。")
            wid = route[0]
            ws = self.ws(wid)
            record = self.catalog[wid]
            branch = route[1:]
            main = record["main_id"]
            directory = self.data / "workspaces" / wid / "builds"
            if branch != ["builds"] or method != "POST":
                return self._workspace(ws, wid, record, branch, method, body, directory)
            if body.get("trusted") is not True:
                raise Problem(422, "请明确授权编译受信任的项目。")
            if not any(f["id"] == main and f["main_candidate"] for f in ws.files()):
                raise Problem(422, "当前是独立 TeX 片段。编译 PDF 请选择含有 documentclass 的主文件。")
            build_lock = self.build_locks.setdefault((wid, main), threading.Lock())
        # A build takes seconds. Other workspaces and tasks must remain available.
        if not build_lock.acquire(blocking=False):
            raise Problem(409, "该主文件正在编译，请稍后刷新。")
        try:
            return builds.compile_paper(ws, directory, main, wid, body.get("engine"))
        finally:
            build_lock.release()

    def _workspace(self, ws, wid, record, branch, method, body, directory):
        main = record["main_id"]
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
                store_json(self.catalog_path, self.catalog)
                return {"removed": True}
        if branch == ["files"] and method == "GET":
            return ws.files()
        if len(branch) == 2 and branch[0] in ("files", "raw"):
            fid = branch[1]
            if branch[0] == "raw" and method == "GET":
                return raw_file(ws, fid)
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
        if branch[:1] == ["tasks"]:
            return self._task(ws, wid, main, branch[1:], method, body)
        if branch == ["builds"] and method == "GET":
            return builds.latest(ws, directory, main, wid)
        if len(branch) in (2, 3) and branch[0] == "builds" and method == "GET":
            return build_output(directory, branch)
        raise Problem(404, "接口不存在或请求方式无效。")

    def _task(self, ws, wid, main, route, method, body):
        if not route and method == "GET":
            return self.tasks.list(wid)
        if not route and method == "POST":
            return self.start(ws, wid, main, body)
        if len(route) not in (1, 2):
            raise Problem(404, "接口不存在或请求方式无效。")

        tid = route[0]
        task = self.tasks.reconcile(wid, tid, ws)
        if method == "GET" and len(route) == 1:
            return dict(task, stale=ws.stale(self.tasks.get_frozen(wid, tid)))
        if method == "GET" and route[1:] == ["events"]:
            return task["events"]
        if method != "POST" or len(route) != 2:
            raise Problem(404, "接口不存在或请求方式无效。")

        action = route[1]
        if action == "cancel":
            return self.tasks.cancel(wid, tid)
        if task["main_id"] != main:
            raise Problem(409, "请先切回该任务的主文件。")
        if action == "retry" or (action == "feedback" and body.get("action") == "regenerate"):
            retry = prepare_retry(ws, task, self.tasks.get_frozen(wid, tid), action, body)
            return self.start(ws, wid, main, retry.request, retry.task_id, issue_id=retry.issue_id)
        if action == "feedback":
            return self.tasks.feedback(wid, tid, body)
        if action == "apply":
            if body.get("revision") != task["revision"]:
                raise Problem(409, "建议版本已变化，请刷新后再接受。")
            return self.tasks.apply(wid, tid, body, ws)
        raise Problem(404, "接口不存在或请求方式无效。")
