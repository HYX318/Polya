"""Workspace-scoped source access, frozen permissions and journalled changes."""
from contextlib import contextmanager
from copy import deepcopy
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import threading
import time
from uuid import uuid4

import manuscript
from manuscript import digest

TEXT = {"tex", "bib", "sty", "cls"}
FORMATS = TEXT | {"pdf", "eps", "png", "jpg", "jpeg"}
_LOCK = threading.RLock()


class Problem(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def must(test, message, status=400):
    if not test:
        raise Problem(status, message)


def read_json(path):
    return json.loads(path.read_bytes())


def store_json(path, value, *, indent=None):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(json.dumps(value, ensure_ascii=False, indent=indent).encode())
            if indent is not None:
                f.write(b"\n")
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            tmp.unlink()
            raise
    os.replace(tmp, path)
    directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def protected_ranges(source):
    """Character boundaries of verbatim math, commands, arguments and comments."""
    # Consume balanced arguments of unknown macros: a macro can change its
    # meaning based on any of its arguments. Prose outside macros stays editable.
    token = re.compile(r"\\begin\s*\{(equation\*?|align\*?|alignat\*?|multline\*?|gather\*?|flalign\*?|eqnarray\*?|math|displaymath|tikzpicture|verbatim\*?|lstlisting|minted|comment)\}|"
                       r"\\\[|\\\(|\$\$?|%|\\[A-Za-z@]+\*?|\\.|[{}&#_^~]")
    linebreak = re.compile(r"[\r\n]")
    argument = re.compile(r"[ \t]*([\[{])")
    i = 0
    while True:
        m = token.search(source, i)
        if not m:
            return
        s, start, i = m[0], m.start(), m.end()
        closing = None
        if m[1]:
            closing = r"\end{" + m[1] + "}"
        elif s in {r"\[", r"\(", "$", "$$"}:
            closing = {r"\[": r"\]", r"\(": r"\)"}.get(s, s)
        if closing:
            pattern = re.compile(r"(?<!\\)(?:\\\\)*" + re.escape(closing))
            finish = pattern.search(source, i)
            i = finish.end() if finish else len(source)
        elif s == "%":
            finish = linebreak.search(source, i)
            i = finish.start() if finish else len(source)
        elif s in (r"\verb", r"\verb*") and i < len(source):
            end = source.find(source[i], i + 1)
            i = end + 1 if end >= 0 else len(source)
        elif s.startswith("\\") and len(s) > 1 and s[1].isalpha():
            while True:
                arg = argument.match(source, i)
                if not arg:
                    break
                opening = arg[1]
                delim = "}" if opening == "{" else "]"
                depth, j = 1, arg.end()
                while depth and j < len(source):
                    ch = source[j]
                    if ch == "\\":
                        j += 2
                        continue
                    depth += (ch == opening) - (ch == delim)
                    j += 1
                i = min(len(source), j)
        yield start, i


def protected(source):
    return [source[a:b] for a, b in protected_ranges(source)]


def check_polish(before, after):
    must(protected(before) == protected(after), "文字修改须保留公式、标签、引文和结构命令。", 422)
    # Catch common prose-only changes of mathematical strength even without TeX.
    strength = re.compile(r"\b(?:unique(?:ness|ly)?|at most|at least|strict(?:ly)?|non-?strict(?:ly)?|"
                          r"uniform(?:ly)?|all|every|each|some|not|never|cannot|no)\b|"
                          r"不成立|不收敛|不连续|不唯一|至多|至少|唯一|一致收敛|逐点收敛", re.I)
    def signature(text, include_each=False):
        # An introductory 'first of all' is not a universal quantifier.
        text = re.sub(r"\b(?:first of all|after all|it is not (?:hard|difficult) to see that)\b", "", text, flags=re.I)
        text = re.sub(r"\s+", " ", text)
        signals = []
        for m in strength.finditer(text):
            term = m[0].lower()
            if term != "each" or include_each:
                signals.append("all" if term in ("every", "each") else term)
        for m in re.finditer(r"\b(?:unique(?:ness|ly)?|uniqueness of)\b", text, re.I):
            nearby = text[max(0, m.start()-40):m.end()+55].split(".")
            phrase = next((x for x in nearby if re.search("uniqu", x, re.I)), "")
            signals.append(tuple(re.findall(r"\b(?:speeds?|waves?|profiles?|solutions?)\b", phrase.lower())))
        return signals
    must(signature(before) == signature(after) or signature(before, True) == signature(after, True),
         "请保留原有量词、否定、唯一性和严格性。", 422)


def prose_text(target):
    """Text visible to the language editor, with disjoint prose kept apart."""
    text = target["text"]
    ranges = excluded_ranges(target)
    if not ranges:
        return text
    starts = [0] + [b for a, b in ranges]
    ends = [a for a, b in ranges] + [len(text)]
    return "\n\n[…]\n\n".join(text[a:b] for a, b in zip(starts, ends) if text[a:b].strip())


def excluded_ranges(target):
    return target.get("nonprose_ranges", target.get("bibliography_ranges", []))


def check_prose_range(target, before):
    a = target["text"].index(before)
    b = a + len(before)
    must(not any(a < end and start < b for start, end in excluded_ranges(target)),
         "这项建议触及参考文献表或其他受保护内容，请只修改正文。", 422)


def nonprose_ranges(source, path, bibliography):
    """Exclude material outside the body, even for a whole-file selection."""
    if not path.lower().endswith(".tex"):
        return [(0, len(source))]
    visible = manuscript.masked(source)
    begin = re.search(r"\\begin\s*\{document\}", visible)
    end = re.search(r"\\end\s*\{document\}", visible)
    spans = list(bibliography)
    if begin:
        spans.append((0, begin.end()))
    if end:
        spans.append((end.start(), len(source)))
    merged = []
    for a, b in sorted(spans):
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return merged


class Workspace:
    def __init__(self, root, wid, data, *, only_file=None):
        self.root = Path(root).expanduser().resolve(strict=True)
        must(self.root.is_dir(), "工作空间应为已有目录。")
        if only_file is not None:
            must(Path(only_file).name == only_file and Path(only_file).suffix.lower() == ".tex",
                 "请选择单个 TeX 文件。")
        self.only_file = only_file
        self.wid = wid
        self.data = Path(data)
        self.journal = self.data / "source-changes"
        self._paths = {}
        self._directories = {}
        self._candidates = {}
        self._outlines = {}
        self.journal.mkdir(mode=0o700, parents=True, exist_ok=True)
        with _LOCK:
            for record in self._logs():
                if record["status"] == "preparing":
                    self._rollback(record)

    def _fid(self, name):
        return "f-" + digest([self.wid, name])

    @staticmethod
    def _stamp(path):
        info = path.lstat()
        return (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns, info.st_size)

    def _catalog(self):
        if self.only_file is not None:
            # Opening ~/proof.tex must never enumerate the whole home directory.
            path = self.root / self.only_file
            self._paths = {self._fid(path.name): path.name} if not path.is_symlink() and path.is_file() else {}
            return self._paths
        if self._directories:
            try:
                if all(self._stamp(d) == saved for d, saved in self._directories.items()):
                    return self._paths
            except OSError:
                pass
        paths, directories = {}, {}
        for top, dirs, files in os.walk(self.root, followlinks=False):
            directories[Path(top)] = self._stamp(Path(top))
            dirs[:] = [d for d in sorted(dirs) if not d.startswith(".")
                       and d not in {"node_modules", "__pycache__"} and not (Path(top) / d).is_symlink()
                       and (Path(top) / d).resolve() != self.data.resolve()]
            for file in sorted(files):
                p = Path(top) / file
                if file.startswith(".") or p.suffix.lower()[1:] not in FORMATS or p.is_symlink() or not p.is_file():
                    continue
                name = p.relative_to(self.root).as_posix()
                paths[self._fid(name)] = name
        self._paths, self._directories = paths, directories
        return paths

    def _name(self, fid):
        if not isinstance(fid, str) or not re.fullmatch("f-[a-f0-9]{64}", fid):
            raise Problem(404, "文件不属于当前工作空间。")
        if fid not in self._paths:
            self._catalog()
        must(fid in self._paths, "文件不属于当前工作空间或已移走。", 404)
        return self._paths[fid]

    @contextmanager
    def _directory(self, fid):
        parts = Path(self._name(fid)).parts
        fd = None
        try:
            flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
            fd = os.open(self.root, flags)
            for part in parts[:-1]:
                child = os.open(part, flags, dir_fd=fd)
                os.close(fd)
                fd = child
            yield fd, parts[-1]
        except OSError as exc:
            raise Problem(409, "文件或父目录不可访问，可能已被移走或替换。") from exc
        finally:
            if fd is not None:
                os.close(fd)

    def path(self, fid):
        with self._directory(fid) as (parent, leaf):
            mode = os.stat(leaf, dir_fd=parent, follow_symlinks=False).st_mode
            must(stat.S_ISREG(mode), "请选择工作空间内的普通文件。", 403)
        return self.root / self._name(fid)

    def bytes(self, fid):
        with self._directory(fid) as (parent, leaf):
            fd = os.open(leaf, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
            with os.fdopen(fd, "rb") as src:
                must(stat.S_ISREG(os.fstat(fd).st_mode), "请选择普通文件。", 403)
                return src.read()

    def files(self):
        rows = []
        for fid, name in self._catalog().items():
            kind = Path(name).suffix.lower()[1:]
            candidate = False
            if kind == "tex":
                stamp = self._stamp(self.root / name)
                saved = self._candidates.get(fid)
                if not saved or saved[0] != stamp:
                    source = self.bytes(fid).decode("utf-8", errors="replace")
                    candidate = bool(re.search(r"\\documentclass\s*(?:\[[^\]]*\]\s*)?\{", manuscript.masked(source)))
                    self._candidates[fid] = stamp, candidate
                else:
                    candidate = saved[1]
            rows.append(dict(id=fid, path=name, kind=kind, main_candidate=candidate))
        return rows

    def read(self, fid):
        name = self._name(fid)
        must(Path(name).suffix.lower()[1:] in TEXT, "二进制资源请使用预览。", 415)
        data = self.bytes(fid)
        try:
            return dict(id=fid, path=name, text=data.decode("utf-8"), revision=digest(data))
        except UnicodeDecodeError:
            raise Problem(415, "此文件并非 UTF-8；请在编辑器中指定编码后另存。")

    def _replace(self, fid, old, new):
        with self._directory(fid) as (parent, name):
            temp = ".polya-" + uuid4().hex
            current = os.stat(name, dir_fd=parent, follow_symlinks=False)
            mode = stat.S_IMODE(current.st_mode)
            try:
                fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=parent)
                with os.fdopen(fd, "wb") as dest:
                    dest.write(new)
                    dest.flush()
                    os.fchmod(fd, mode)
                    os.fsync(fd)
                must(self.bytes(fid) == old, "源文件已变动，请比较最新版本。", 409)
                os.rename(temp, name, src_dir_fd=parent, dst_dir_fd=parent)
                os.fsync(parent)
            finally:
                try:
                    os.unlink(temp, dir_fd=parent)
                except FileNotFoundError:
                    pass

    def save(self, fid, text, revision):
        with _LOCK:
            before = self.read(fid)
            must(before["revision"] == revision, "文件已有外部修改，请比较两版再保存。", 409)
            must(isinstance(text, str), "源文件应为 UTF-8 文本。")
            self._replace(fid, before["text"].encode(), text.encode())
            return self.read(fid)

    def _bindings(self, main):
        path = self.data / ("bindings-" + self._fid(main) + ".json")
        return path, read_json(path) if path.exists() else {}

    def outline(self, main_fid):
        with _LOCK:
            must(self.path(main_fid).suffix.lower() == ".tex", "主文件应为 .tex 文件。")
            _, binding = self._bindings(main_fid)
            try:
                catalog = self._catalog()
                saved = self._outlines.get(main_fid)
                if saved:
                    paths, bound, versions, result = saved
                    if paths == catalog and bound == binding and all(
                        self._stamp(self.root / catalog[fid]) == v for fid, v in versions.items()
                    ):
                        return deepcopy(result)
                result = manuscript.outline(self, main_fid, binding)
                versions = {}
                for fid, version in result["revisions"].items():
                    # Only cache if the stat and the indexed content agree.
                    stamp = self._stamp(self.path(fid))
                    must(digest(self.bytes(fid)) == version, "稿件在索引时已变动，请刷新。", 409)
                    versions[fid] = stamp
                self._outlines[main_fid] = (catalog, binding, versions, result)
                return deepcopy(result)
            except UnicodeDecodeError:
                raise Problem(415, "主文件引用链中有非 UTF-8 文件，请先另存 UTF-8。")
            except ValueError as exc:
                raise Problem(400, str(exc)) from exc

    def bind(self, main_fid, revision, claim_id, proof_range_id):
        with _LOCK:
            outline = self.outline(main_fid)
            must(revision == outline["revision"], "请刷新大纲后再绑定。", 409)
            must(any(c["id"] == claim_id for c in outline["claims"]), "命题不存在。")
            proof = next((r for r in outline["unassigned_proofs"] if r["id"] == proof_range_id), None)
            must(proof is not None, "请选择尚未绑定的证明。")
            file, bindings = self._bindings(main_fid)
            bindings[proof["proof_id"]] = claim_id
            store_json(file, bindings)
            return self.outline(main_fid)

    def freeze(self, main_fid, revision, selections, mode):
        with _LOCK:
            out = self.outline(main_fid)
            must(out["revision"] == revision, "索引或稿件已变动，请刷新后重新选择目标。", 409)
            must(isinstance(selections, list) and selections, "请至少选择一个范围。")
            ranges = list(out["whole"] + out["unassigned_proofs"] + out["equations"])
            for sec in out["sections"]:
                ranges += sec["ranges"]
            for c in out["claims"]:
                ranges.extend(c["statement"] + c["proofs"])
            by_id = {r["id"]: r for r in ranges}
            targets = []
            exclusions, protected_by_file = {}, {}
            for sel in selections:
                must(isinstance(sel, dict), "目标格式不正确。")
                if "range_id" in sel:
                    must(isinstance(sel["range_id"], str), "请选择有效范围。")
                    r = by_id.get(sel["range_id"])
                    must(r is not None, "范围已变动或不属于当前稿件。", 409)
                else:
                    r = sel
                fid, start, end = (r.get(k) for k in ("file_id", "start", "end"))
                must(isinstance(fid, str) and fid in out["revisions"], "目标不在主文件的引用链内。", 403)
                raw = self.bytes(fid)
                must(r.get("revision") == out["revisions"][fid] == digest(raw), "目标文件已修改。", 409)
                must(type(start) is int and type(end) is int and 0 <= start < end <= len(raw), "选区超出文件范围。")
                try:
                    prefix = raw[:start].decode()
                    selected = raw[start:end].decode()
                except UnicodeDecodeError:
                    raise Problem(400, "选区必须位于 UTF-8 字符边界。")
                must(not any(t["file_id"] == fid and max(t["start"], start) < min(t["end"], end)
                             for t in targets), "选区重复或相互重叠。")
                targets.append(dict(id="target-" + uuid4().hex, file_id=fid, path=self._name(fid),
                                    start=start, end=end, text=selected, hash=digest(raw[start:end]),
                                    line=raw[:start].count(b"\n")+1, title=r.get("title", "选区"),
                                    range_id=sel.get("range_id"), revision=digest(raw)))
                if mode in ("language_flow", "polish"):
                    if fid not in exclusions:
                        source = raw.decode()
                        if self._name(fid).lower().endswith(".bib"):
                            exclusions[fid] = [(0, len(source))]
                        else:
                            pattern = r"\\begin\s*\{thebibliography\}.*?(?:\\end\s*\{thebibliography\}|\Z)"
                            exclusions[fid] = [m.span() for m in re.finditer(pattern, manuscript.masked(source), re.S)]
                        if mode == "polish":
                            for a, b in out.get("polish_exclusions", {}).get(fid, []):
                                exclusions[fid].append((len(raw[:a].decode()), len(raw[:b].decode())))
                            exclusions[fid] = nonprose_ranges(source, self._name(fid), exclusions[fid])
                            protected_by_file[fid] = list(protected_ranges(source))
                    lo, hi = len(prefix), len(prefix) + len(selected)
                    if mode == "polish":
                        must(not any(a < lo < b or a < hi < b for a, b in protected_by_file[fid]),
                             "请将选区边界移到公式、命令和注释之外。", 422)
                    overlap = [(max(lo, a) - lo, min(hi, b) - lo) for a, b in exclusions[fid] if lo < b and a < hi]
                    if overlap:
                        key = "nonprose_ranges" if mode == "polish" else "bibliography_ranges"
                        targets[-1][key] = overlap
            if mode in ("language_flow", "polish"):
                verb = "润色" if mode == "polish" else "审"
                must(any(prose_text(t).strip() for t in targets), f"该选区没有可{verb}的正文，请选择参考文献表以外的段落。", 422)
            return dict(id=uuid4().hex, wid=self.wid, main_id=main_fid, revision=revision,
                        revisions=out["revisions"], extra_revisions={}, bindings=out["bindings"],
                        selections=selections, targets=targets, mode=mode)

    def _logs(self):
        return [read_json(f) for f in sorted(self.journal.glob("*.json"))]

    def _record(self, log):
        store_json(self.journal / (log["id"] + ".json"), log)

    def changes(self):
        with _LOCK:
            return [dict(id=x["id"], status=x["status"], patches=x["patch_ids"], time=x["time"],
                         task=x["task"], undo_of=x.get("undo_of")) for x in
                    sorted(self._logs(), key=lambda x: x["time"], reverse=True)]

    def _history(self, frozen):
        logs = [log for log in self._logs() if log["task"] == frozen["id"] and log["status"] == "committed"]
        return sorted(logs, key=lambda log: log["time"])

    def _expected(self, frozen, history):
        expected = dict(frozen["revisions"])
        for log in history:
            for fid, file in log["files"].items():
                expected[fid] = file["after_hash"]
        return expected

    def stale(self, frozen):
        with _LOCK:
            must(self.wid == frozen["wid"], "任务属于其他工作空间。", 403)
            try:
                expected = self._expected(frozen, self._history(frozen))
                fresh = self.outline(frozen["main_id"])
                if expected != fresh["revisions"] or frozen.get("bindings", {}) != fresh["bindings"]:
                    return True
                return any(digest(self.bytes(fid)) != version
                           for fid, version in frozen.get("extra_revisions", {}).items())
            except (OSError, Problem):
                return True

    def _rollback(self, log):
        conflicts = []
        for fid in reversed(log.get("started", list(log["files"]))):
            file = log["files"][fid]
            try:
                current = self.bytes(fid)
                if digest(current) == file["after_hash"]:
                    self._replace(fid, current, file["before"].encode())
                elif digest(current) != file["before_hash"]:
                    conflicts.append(file["path"])
            except (OSError, Problem):
                conflicts.append(file["path"])
        log["status"] = "recovery_conflict" if conflicts else "rolled_back"
        log["conflicts"] = conflicts
        self._record(log)

    def _commit(self, task, patches, files, undo_of=None):
        change = dict(id="change-" + uuid4().hex, task=task, time=time.time_ns(),
                      patch_ids=[p["id"] for p in patches], files=files, status="preparing", undo_of=undo_of, started=[])
        self._record(change)
        try:
            for fid, file in files.items():
                change["started"].append(fid)
                self._record(change)
                self._replace(fid, file["before"].encode(), file["after"].encode())
            change["status"] = "committed"
            self._record(change)
        except BaseException:
            self._rollback(change)
            if change["conflicts"]:
                raise Problem(409, "检测到并发改写，已保留外部文件；可恢复快照保存在应用数据目录。")
            raise
        return dict(id=change["id"], patch_ids=change["patch_ids"], files=list(files))

    def apply(self, frozen, patches):
        with _LOCK:
            must(frozen["wid"] == self.wid, "任务属于其他工作空间。", 403)
            must(frozen["mode"] in {"language_flow", "polish", "joint"} and frozen.get("edit_scope") != "none",
                 "此次审查仅允许阅读。", 403)
            must(isinstance(patches, list) and patches, "请选择建议。")
            must(not self.stale(frozen), "稿件或引用依据已改变，请重新比较并复核。", 409)
            history = self._history(frozen)
            edits = {}
            seen = {p for log in history for p in log["patch_ids"]}
            targets = {t["id"]: t for t in frozen["targets"]}
            for p in patches:
                must(p.get("id") and p["id"] not in seen, "此建议重复或已被接受。", 409)
                seen.add(p["id"])
                t = targets.get(p.get("target_id"))
                must(t is not None, "目标未授权。", 403)
                must(not any(k in p and p[k] != t.get(k) for k in ("file_id", "path")), "补丁目标被篡改。", 403)
                before, after = p.get("before"), p.get("after")
                must(isinstance(before, str) and before and isinstance(after, str) and before != after, "原文及替换无效。")
                orig = t["text"].encode()
                needle = before.encode()
                at = orig.find(needle)
                must(at >= 0 and orig.find(needle, at+1) < 0, "原文不在选区内或无法唯一定位。", 422)
                if frozen["mode"] in ("language_flow", "polish"):
                    check_prose_range(t, before)
                start = t["start"] + at
                end = start + len(needle)
                must(not any(k in p and p[k] != v for k, v in (("start", start), ("end", end))),
                     "补丁不能指定选区之外的位置。", 403)
                fid = t["file_id"]
                shift = 0
                for log in history:
                    for e in log["files"].get(fid, {}).get("edits", []):
                        if e["base_end"] <= start:
                            shift += len(e["after"].encode()) - len(e["before"].encode())
                        elif e["base_start"] < end:
                            raise Problem(409, "建议与已接受的修改重叠。")
                edits.setdefault(fid, []).append(dict(base_start=start, base_end=end, pos=start+shift,
                                                     before=before, after=after, id=p["id"]))
            files = {}
            expected = self._expected(frozen, history)
            for fid, group in edits.items():
                raw = self.bytes(fid)
                must(digest(raw) == expected[fid], "文件版本冲突，请重新审查。", 409)
                modified = self._splice(raw, group)
                if frozen["mode"] in ("language_flow", "polish"):
                    check_polish(raw.decode(), modified.decode())
                elif frozen.get("protect_math"):
                    must(protected(raw.decode()) == protected(modified.decode()),
                         "此次授权要求保留公式、引用及结构命令。", 422)
                files[fid] = self._entry(fid, raw, modified, group)
            return self._commit(frozen["id"], patches, files)

    @staticmethod
    def _splice(raw, edits):
        out = bytearray()
        prev = 0
        for e in sorted(edits, key=lambda e: e["pos"]):
            pos = e["pos"]
            before = e["before"].encode()
            must(pos >= prev and raw[pos:pos+len(before)] == before, "修改重叠或原文已变动。", 409)
            out.extend(raw[prev:pos])
            e["applied_pos"] = len(out)
            out.extend(e["after"].encode())
            prev = pos + len(before)
        out.extend(raw[prev:])
        return bytes(out)

    def _entry(self, fid, before, after, edits):
        return dict(path=self._name(fid), before=before.decode(), before_hash=digest(before),
                    after=after.decode(), after_hash=digest(after), edits=edits)

    @staticmethod
    def _undo_position(saved, live, start, end):
        """Locate the original change conservatively after unrelated edits."""
        segment = saved[start:end]
        if not segment:
            # A deleted passage is a gap. Require unchanged text on both sides
            # of the gap, or the corresponding boundary of the file.
            if not saved:
                raise Problem(409, "删除位置已变化，请手动比较。")
        candidates = []
        if live.startswith(saved[:start]):
            candidates.append(start)
        if live.endswith(saved[end:]):
            candidates.append(len(live) - (len(saved)-end) - len(segment))
        if candidates:
            must(len(set(candidates)) == 1, "变更位置已被手动编辑，请比较两版。", 409)
            pos = candidates[0]
            must(pos >= 0 and live[pos:pos+len(segment)] == segment, "已接受的文本已被手动改写。", 409)
            if segment:
                return pos
        # Both outer regions may have independent edits. Never relocate solely
        # by finding the new word elsewhere; demand verifiable local neighbours.
        for margin in (64, 32, 16, 8):
            a = max(0, start-margin)
            b = min(len(saved), end+margin)
            anchor = saved[a:b]
            first = live.find(anchor)
            if (anchor and saved.find(anchor) == a and saved.find(anchor, a+1) == -1
                    and first >= 0 and live.find(anchor, first+1) == -1):
                mapped = first + start-a
                must(not candidates or candidates[0] == mapped, "删除位置已被手动编辑。", 409)
                return mapped
        raise Problem(409, "修改后的文本已变化或无法唯一定位，请手动比较。")

    def undo(self, change_id):
        with _LOCK:
            logs = self._logs()
            log = next((c for c in logs if c["id"] == change_id), None)
            must(log is not None, "找不到本项目的变更。", 404)
            must(log["status"] == "committed" and not log.get("undo_of") and not any(
                c.get("undo_of") == change_id and c["status"] == "committed" for c in logs), "此修改已撤销或无法撤销。", 409)
            files = {}
            for fid, file in log["files"].items():
                new = file["after"].encode()
                raw = self.bytes(fid)
                rev = []
                for e in file["edits"]:
                    pos = e["applied_pos"]
                    end = pos + len(e["after"].encode())
                    if new != raw:
                        pos = self._undo_position(new, raw, pos, end)
                    rev.append(dict(pos=pos, before=e["after"], after=e["before"], id=e["id"]))
                restored = self._splice(raw, rev)
                files[fid] = self._entry(fid, raw, restored, rev)
            return self._commit("undo-" + log["task"], [], files, undo_of=change_id)
