"""Transactional checkpoints, immutable artefacts and a non-rewindable call ledger."""

import fcntl
import json
import os
import sqlite3
import tempfile
import threading
import unicodedata
import zipfile
from contextlib import ExitStack, contextmanager, suppress
from pathlib import Path

from polya.core.errors import Problem, must
from polya.core.paths import RESOURCES, ROOT, WEB, source_files
from polya.core.storage import digest, encode, now
from polya.research import provenance
from polya.research.settings import (
    checked_brief,
    checked_settings,
    default_settings,
)

DATABASE = "research.sqlite3"
MAX_REF_COUNT = 64
MAX_REF_BYTES = 32 << 20
MAX_REFS_BYTES = 64 << 20
SCHEMA = 1
TERMINAL = {"partial", "refuted", "awaiting_acceptance", "needs_input"}
TABLES = """
CREATE TABLE checkpoints (
    revision INTEGER PRIMARY KEY, created TEXT NOT NULL, event TEXT NOT NULL,
    stage TEXT NOT NULL, engine TEXT NOT NULL, digest TEXT NOT NULL, state TEXT NOT NULL
);
CREATE TABLE control (id INTEGER PRIMARY KEY CHECK(id=1), status TEXT, reason TEXT, stop INTEGER);
INSERT INTO control VALUES (1, 'ready', '', 0);
CREATE TABLE events (id INTEGER PRIMARY KEY, created TEXT, revision INTEGER, status TEXT, note TEXT);
CREATE TABLE calls (
    id INTEGER PRIMARY KEY, revision INTEGER, role TEXT, subject TEXT,
    fingerprint TEXT, model TEXT, effort TEXT, started TEXT, finished TEXT,
    status TEXT, max_output_tokens INTEGER, reserved_tokens INTEGER, reserved_nano INTEGER,
    rates TEXT, response_id TEXT, returned_model TEXT, usage TEXT, cost_nano INTEGER,
    result TEXT, result_digest TEXT, error TEXT
);
CREATE INDEX lookup ON calls(revision, role, subject, fingerprint);
"""


def read_object(path):
    def unique(items):
        result = dict(items)
        must(len(items) == len(result), f"{path.name} 中有重复的 JSON 字段。")
        return result

    try:
        must(path.is_file() and not path.is_symlink(), f"需要普通文件 {path.name}。")
        return json.loads(path.read_text(encoding="utf8"), object_pairs_hook=unique)
    except (ValueError, OSError):
        raise Problem(400, f"无法读取 {path.name}，请核对 UTF-8 和 JSON 格式。") from None


def engine_files():
    """Archive only the checkout launchers, package sources and shared writing style."""
    paths = [ROOT / "polya", ROOT / "polya.py", RESOURCES / "STYLE.md", *source_files()]
    return {path.relative_to(ROOT).as_posix(): path.read_bytes() for path in paths}


def version(files=None):
    return digest({k: digest(v) for k, v in (files or engine_files()).items()})


def initial(spec, engine):
    stage = "needs_input" if spec["missing"] else "collect"
    return dict(
        brief=spec,
        engine=engine,
        stage=stage,
        sources={},
        searches=[],
        evidence={},
        literature=[],
        claims={},
        routes=[],
        failures=[],
        open=[],
        retries={},
        reviews=[],
        goal_status="conjecture",
        paper=None,
        delivery=None,
    )


def reference_name(name):
    must(
        isinstance(name, str)
        and name.strip()
        and name not in {".", ".."}
        and name.isprintable()
        and "/" not in name
        and "\\" not in name
        and len(name.encode()) <= 255,
        "参考文件名无效或过长，请使用不含路径的文件名。",
    )
    return name


def prepare_refs(refs):
    """Check the complete selection before touching the destination. No source paths are stored."""
    files, used = [], set()
    total = 0
    for name, raw in refs:
        must(len(files) < MAX_REF_COUNT, "每次最多添加 64 个参考文件。", 413)
        must(isinstance(raw, bytes) and 0 < len(raw) <= MAX_REF_BYTES, "参考文件不能为空或超过 32 MiB。", 413)
        total += len(raw)
        must(total <= MAX_REFS_BYTES, "参考文件总大小不能超过 64 MiB。", 413)
        # Provide the same names on case-sensitive disks and default macOS volumes.
        candidate = reference_name(name)
        number = 1
        while (key := unicodedata.normalize("NFC", candidate).casefold()) in used:
            number += 1
            path = Path(name)
            candidate = reference_name(f"{path.stem} ({number}){path.suffix}")
        used.add(key)
        files.append((candidate, raw))
    return files


def independent_root(root):
    resolved = root.resolve()
    # Compare identities too, since the volume may ignore letter case.
    if WEB.is_dir():
        must(
            not any(p.is_dir() and p.samefile(WEB) for p in (resolved, *resolved.parents)),
            "不能把私人资料放在网页静态资源目录中。",
        )
    must(not any((p / DATABASE).exists() for p in resolved.parents), "请在已有课题以外选择独立目录。")
    return resolved


def publish_workspace(stage, root):
    """Install exclusively, with the database last. Never recursively delete the user's directory."""

    def undo(target, original):
        with suppress(OSError):
            current = target.lstat()
            if not os.path.samestat(current, original):
                return
            if target.is_dir():
                target.rmdir()  # fails safely if another process added something
            elif current.st_mtime_ns == original.st_mtime_ns and current.st_size == original.st_size:
                target.unlink()

    with ExitStack() as rollback:
        for item in sorted(stage.rglob("*"), key=lambda p: (p == stage / DATABASE, len(p.parts))):
            target = root / item.relative_to(stage)
            if item.is_dir():
                target.mkdir(mode=0o700)
                rollback.callback(undo, target, target.stat())
            else:
                # Both names are in the new workspace, never linked to an author's file.
                os.link(item, target)
                rollback.callback(undo, target, item.stat())
        rollback.pop_all()


def create(root, spec, settings=None, *, refs=()):
    spec = checked_brief(spec)
    config = checked_settings(default_settings() if settings is None else settings)
    root = Path(root).expanduser()
    independent_root(root)
    must(
        not root.is_symlink() and (not root.exists() or (root.is_dir() and not any(root.iterdir()))),
        "请为课题选择新的或空的独立目录，已有文件不会被覆盖。",
    )
    files = prepare_refs(refs)
    new = not root.exists()
    root.mkdir(mode=0o700, parents=True, exist_ok=not new)
    try:
        # Build privately in the selected filesystem. A failed copy must not leave
        # a discoverable workspace. Keep a pre-existing empty directory intact.
        with tempfile.TemporaryDirectory(dir=root, prefix=".init-") as temp:
            stage = Path(temp)
            initialize(stage, spec, config, files)
            must(all(p.name == stage.name for p in root.iterdir()), "课题目录已改变，请重新选择。", 409)
            publish_workspace(stage, root)
    except BaseException:
        if new:
            with suppress(OSError):
                root.rmdir()  # only if still empty
        raise


def initialize(root, spec, config, files):
    from polya.research.sources import index_refs

    with (root / DATABASE).open("xb"):
        pass
    os.chmod(root / DATABASE, 0o600)
    for folder in ("ref", "sources", "versions", "paper", "engines", "reports"):
        (root / folder).mkdir(mode=0o700)
    for filename, data in (("brief.json", spec), ("config.json", config)):
        with (root / filename).open("x", encoding="utf8") as f:
            os.fchmod(f.fileno(), 0o600)
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")
    with Store(root, init=True) as store:
        state = initial(spec, store.archive_engine())
        state["refs"] = [
            dict(name=name, size=len(raw), sha256=store.artifact("ref/" + name, raw)) for name, raw in files
        ]
        index_refs(store, state, files)
        store.checkpoint(state, "init", status="ready")


class Store:
    def __init__(self, root, *, init=False, expected=None):
        self.root = Path(root).expanduser().resolve()
        self.expected = expected
        path = self.root / DATABASE
        must(
            path.is_file() and not path.is_symlink() and path.stat().st_nlink == 1,
            "找不到独立的 Pólya 研究工作区。请先运行 research init。",
        )
        for suffix in ("-journal", "-wal", "-shm"):
            must(not (self.root / (DATABASE + suffix)).is_symlink(), "数据库日志路径不能是符号链接。")
        self.mutex = threading.RLock()
        self.db = sqlite3.connect(path, timeout=10, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.execute("PRAGMA trusted_schema=OFF")
        if init:
            self.db.executescript(TABLES)
            self.db.execute(f"PRAGMA user_version={SCHEMA}")
        if self.db.execute("PRAGMA user_version").fetchone()[0] != SCHEMA:
            self.db.close()
            raise Problem(409, "工作区数据库版本不兼容。请使用对应版本的 Pólya。")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.db.close()

    def path(self, name):
        path = self.root / name
        must(
            not Path(name).is_absolute()
            and ".." not in Path(name).parts
            and path.resolve() == path
            and not path.is_symlink(),
            "不能通过链接或上级路径访问工作区之外的文件。",
        )
        return path

    def artifact(self, name, data):
        """Publish without replacing existing files, including on recovery."""
        path = self.path(name)
        path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
            tmp.write(data)
            tmp.flush()
            os.fsync(tmp.fileno())
        try:
            try:
                os.link(tmp.name, path)
            except FileExistsError:
                must(
                    path.is_file() and not path.is_symlink() and path.read_bytes() == data,
                    f"{name} 已有外部修改，保留原文件。",
                    409,
                )
        finally:
            os.unlink(tmp.name)
        return digest(data)

    def read_artifact(self, name, expected):
        path = self.path(name)
        must(
            path.is_file() and digest(data := path.read_bytes()) == expected,
            f"版本冲突，{name} 缺失或已改变。请保留改动并恢复原版本，或从历史检查点继续。",
            409,
        )
        return data

    def archive_engine(self):
        from io import BytesIO

        files = engine_files()
        key = version(files)
        output = BytesIO()
        with zipfile.ZipFile(output, "w") as archive:
            for name, contents in files.items():
                archive.writestr(zipfile.ZipInfo(name), contents, compress_type=zipfile.ZIP_DEFLATED)
        self.artifact(f"engines/{key}.zip", output.getvalue())
        return key

    def brief(self):
        # Opening a legacy workspace for inspection or correction must remain
        # possible even when its model description cannot safely be interpreted.
        return checked_brief(read_object(self.path("brief.json")), legacy=True)

    def config(self):
        return checked_settings(read_object(self.path("config.json")))

    def stamp(self, *, config=None, brief=None, engine=None):
        """Bind an author action to a specific workspace and the inputs shown to them."""
        from polya.research.settings import effective_price, model_for

        info = self.path(DATABASE).stat()
        rev = self.db.execute("SELECT revision, digest FROM checkpoints ORDER BY revision DESC LIMIT 1").fetchone()
        log = self.db.execute("SELECT (SELECT max(id) FROM calls), (SELECT max(id) FROM events)").fetchone()
        config = self.config() if config is None else config
        brief = self.brief() if brief is None else brief
        models = []
        for role in ("write", "referee"):
            try:
                model, effort = model_for(config, role)
                models.append(
                    (model, effort, effective_price(config, model) if config["provider"] == "openai" else None)
                )
            except Problem:
                models.append(None)
        return digest(
            [str(self.root), info.st_dev, info.st_ino, list(rev), list(log), engine or version(), models, brief, config]
        )

    def check_expected(self):
        if self.expected is not None:
            must(self.stamp() == self.expected, "工作区、用量或配置已改变，请刷新后重新确认。", 409)

    @contextmanager
    def exclusive(self):
        fd = os.open(self.path(".lock"), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise Problem(409, "工作区正在运行，请先暂停或查看 status。") from None
            self.check_expected()
            # No live runner owns these reservations after acquiring the OS lock.
            with self.db:
                self.db.execute("UPDATE calls SET status='interrupted', finished=? WHERE status='inflight'", (now(),))
            yield

    def active(self):
        try:
            with self.path(".lock").open("rb") as lock:
                fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        except FileNotFoundError:
            pass
        return False

    def control(self):
        with self.mutex:
            return dict(self.db.execute("SELECT status, reason, stop FROM control").fetchone())

    def pause(self):
        with self.mutex, self.db:
            self.db.execute("UPDATE control SET stop=1")
            self.event("pause_requested", "当前请求结束后保存。")

    def event(self, status, note):
        self.db.execute(
            "INSERT INTO events(created,revision,status,note) VALUES(?,(SELECT max(revision) FROM checkpoints),?,?)",
            (now(), status, note),
        )

    def status(self, status, reason=""):
        with self.mutex, self.db:
            self.db.execute("UPDATE control SET status=?, reason=?, stop=0", (status, reason))
            self.event(status, reason)

    def load(self, rev=None):
        if rev is None:
            row = self.db.execute("SELECT * FROM checkpoints ORDER BY revision DESC LIMIT 1").fetchone()
        else:
            row = self.db.execute("SELECT * FROM checkpoints WHERE revision=?", (rev,)).fetchone()
        must(row and digest(row["state"].encode()) == row["digest"], "检查点不存在或内容已经改变。", 409)
        return row["revision"], json.loads(row["state"])

    def checkpoint(self, state, event, *, status=None, reason=""):
        # Manual restore/sync and the runner must agree on terminal states.
        if state["stage"] in TERMINAL:
            status = state["stage"]
            if state["brief"]["missing"]:
                reason = "请补全 brief.json 并核对后清空 missing，再执行 research sync。"
            elif state["open"]:
                reason = state["open"][-1]["reason"]
            elif status == "awaiting_acceptance":
                reason = "请核对原文依据、审稿记录和 PDF。"
        data = encode(state)
        with self.mutex, self.db:
            cur = self.db.execute(
                "INSERT INTO checkpoints(created,event,stage,engine,digest,state) VALUES(?,?,?,?,?,?)",
                (now(), event, state["stage"], state["engine"], digest(data.encode()), data),
            )
            if status:
                self.db.execute("UPDATE control SET status=?, reason=?, stop=0", (status, reason))
            self.event(status or state["stage"], event)
            return cur.lastrowid

    def history(self):
        return [
            dict(r)
            for r in self.db.execute(
                "SELECT revision,created,event,stage,engine,digest FROM checkpoints ORDER BY revision"
            )
        ]

    def check_call(self, call_id, role, subject, payload):
        with self.mutex:
            row = self.db.execute(
                "SELECT result,result_digest FROM calls WHERE id=? AND role=? AND subject=? "
                "AND status='ok' AND cost_nano IS NOT NULL",
                (call_id, role, subject),
            ).fetchone()
        must(
            row and row["result"] == encode(payload) and row["result_digest"] == digest(payload),
            f"{role} 的调用记录与当前版本不一致。请检查账本并恢复完好的工作区。",
            409,
        )

    def verify(self, state):
        must(state["engine"] == version(), "引擎版本已变化。测试后使用 research upgrade，或恢复对应的代码快照。", 409)
        must(self.brief() == state["brief"], "课题输入已变化。请检查 brief.json 并执行 research sync。", 409)
        for source in state["sources"].values():
            for name, checksum in source["files"].items():
                self.read_artifact(name, checksum)
        # A verdict must still match the actual response of the corresponding
        # role, even if another job at the same revision later succeeded.
        for key, e in state["evidence"].items():
            if e["status"] == "verified":
                self.check_call(e.get("review_call"), "source_review", key, e.get("review"))
        for key, c in state["claims"].items():
            if c["status"] in {"candidate", "reviewed", "refuted"}:
                self.check_call(c.get("proposal_call"), "prove", key, c.get("candidate"))
            if c["status"] in {"reviewed", "refuted"}:
                r = c.get("receipt", {})
                self.check_call(r.get("call"), "referee", key, r.get("audit"))
                if c.get("prior"):
                    record = provenance.current(state, c)
                    self.check_call(record["call"], "prior_review", key, record["audit"])
        if state["paper"] and "math" in state["paper"]:
            r = state["paper"]["math"]
            self.check_call(r.get("call"), "paper_review", "article", r.get("audit"))
        draft = state.get("paper") or {}
        if draft.get("part") == "article":
            # The final review supplements the review of the mathematical body.
            review = next(
                (
                    r
                    for r in state["reviews"]
                    if r.get("part") == "body"
                    and r["call"] == draft["body_review_call"]
                    and r["digest"] == draft["body_digest"]
                ),
                None,
            )
            must(
                review
                and not review.get("blocked")
                and review["audit"]["decision"] == "clear"
                and review["audit"]["presentation"]["issues"] == [],
                "无法核对数学正文的审查记录。",
                409,
            )
            self.check_call(review["call"], "paper_review", "article", review["audit"])
            with self.mutex:
                row = self.db.execute(
                    "SELECT result,result_digest FROM calls WHERE id=? AND role='write' "
                    "AND subject='front' AND status='ok' AND cost_nano IS NOT NULL",
                    (draft.get("front_call"),),
                ).fetchone()
            must(
                row
                and row["result"]
                and digest(row["result"].encode()) == row["result_digest"] == draft.get("front_digest"),
                "摘要与引言的调用记录与当前版本不一致。",
                409,
            )
        for group in ("paper", "delivery"):
            if state[group]:
                for name, checksum in state[group]["files"].items():
                    self.read_artifact(name, checksum)
        if state["delivery"]:
            draft, delivery = state["paper"], state["delivery"]
            pages = state.get("build", {}).get("pages", [])
            must(
                draft and draft["kind"] == "polished" and draft["digest"] == delivery["digest"] and pages,
                "交付稿缺少当前版本的润色或编译记录。",
                409,
            )
            must(
                set(delivery["files"])
                == {delivery["base"] + "/" + name for name in ("main.tex", "references.bib", "main.pdf", "build.log")},
                "交付文件列表不完整。",
                409,
            )
            for filename in ("/main.tex", "/references.bib"):
                expected = draft["files"].get(draft["base"] + filename)
                must(
                    expected and delivery["files"].get(delivery["base"] + filename) == expected,
                    "交付稿与已审阅的候选版本不符。",
                    409,
                )
            for page in pages:
                self.read_artifact(page["preview"], page.get("sha256"))
