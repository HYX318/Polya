"""Explicit, bounded TeX builds in a private staging directory."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import uuid


def available_engines():
    return [name for name in ("pdflatex", "xelatex", "lualatex") if shutil.which(name)]


def build_warning(line):
    # BibTeX also prints function statistics such as "warning$ -- 0".
    return bool(re.search(r"\bwarning(?!\$)\b|overfull|underfull|missing character|undefined references|"
                          r"multiply defined|^! ", line, re.I))


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def save_json(path, obj):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf8", dir=path.parent,
                                     delete=False) as f:
        json.dump(obj, f, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)


def load_json(path, default=None):
    return json.loads(path.read_text(encoding="utf8")) if path.exists() else default


def snapshot(workspace, stage):
    hashes = {}
    for item in workspace.files():
        raw = workspace.bytes(item["id"])
        hashes[item["path"]] = hashlib.sha256(raw).hexdigest()
        dest = stage / item["path"]
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(raw)
    return hashes


def tracked_inputs(stage, work, out, main, hashes, outline):
    # TeX's recorder also sees figures and local packages. BibTeX runs in a
    # separate process, so include the indexer's literal bibliography inputs.
    names = {main.as_posix()}
    fls = out / main.with_suffix(".fls").name
    if fls.is_file():
        for entry in fls.read_text(errors="replace").splitlines():
            if entry.startswith("INPUT "):
                path = (work / entry[6:]).resolve()
                if path.is_relative_to(stage):
                    names.add(path.relative_to(stage).as_posix())
    else:
        names.update(hashes)
    names.update(outline)
    return {name: hashes[name] for name in sorted(names) if name in hashes}


def source_version(hashes):
    return hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()


def current(workspace, record):
    inputs = record.get("inputs", {})
    files = {f["path"]: f["id"] for f in workspace.files()}
    return bool(inputs) and all(name in files and
        hashlib.sha256(workspace.bytes(files[name])).hexdigest() == value
        for name, value in inputs.items())


def latest(workspace, directory, main_id, wid):
    record = load_json(directory / main_id / "latest.json", {"status": "idle"})
    success = load_json(directory / main_id / "success.json")
    if success:
        record.update(pdf_url=f"/api/workspaces/{wid}/builds/{success['id']}/pdf",
                      pdf_time=success["time"], source_revision=success["source_revision"],
                      stale=record["status"] != "success" or
                      not current(workspace, success))
    return record


def compile_paper(workspace, directory, main_id, wid, engine):
    from workspace import Problem
    if engine not in available_engines():
        raise Problem(422, "所选 TeX 引擎不可用。请安装 MacTeX 或打开已有 PDF。")
    main = workspace.path(main_id).relative_to(workspace.root)
    bid = uuid.uuid4().hex
    base = directory / main_id
    output = base / bid
    output.mkdir(parents=True, mode=0o700)
    with tempfile.TemporaryDirectory(dir=base) as tmp:
        scratch = Path(tmp)
        stage = scratch / "src"
        chain = set(workspace.outline(main_id)["files"])
        source_names = [row["path"] for row in workspace.files() if row["id"] in chain]
        hashes = snapshot(workspace, stage)
        work = stage / main.parent
        out = scratch / "out"
        out.mkdir()
        latexmk = shutil.which("latexmk")
        args = ["-recorder", "-no-shell-escape", "-no-parse-first-line", "-interaction=nonstopmode",
                "-halt-on-error", "-file-line-error"]
        main_arg = "./" + main.name
        if latexmk:
            mode = {"pdflatex": "-pdf", "xelatex": "-xelatex", "lualatex": "-lualatex"}[engine]
            cmd = [latexmk, "-norc", mode, "-outdir=" + str(out),
                   "-" + engine + "=" + engine + " " + " ".join(args) + " %O %S",
                   "-no-shell-escape", main_arg]
        else:
            cmd = [shutil.which(engine), *args, "-output-directory=" + str(out), main_arg]
        env = {"PATH": os.environ.get("PATH", os.defpath), "HOME": str(scratch),
               "TMPDIR": str(scratch), "openin_any": "p", "openout_any": "p",
               "TEXMFOUTPUT": str(out), "TEXMFHOME": str(scratch / "texmf"),
               "TEXMFCNF": os.pathsep, "LC_ALL": "C"}
        log = scratch / "console.log"
        timed_out = False
        with log.open("wb") as stream:
            for _ in range(1 if latexmk else 2):
                proc = subprocess.Popen([sys.executable, __file__, "--limited", *cmd],
                                        cwd=work, env=env, stdin=subprocess.DEVNULL,
                                        stdout=stream, stderr=subprocess.STDOUT,
                                        start_new_session=True)
                try:
                    code = proc.wait(timeout=75)
                except subprocess.TimeoutExpired:
                    os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait()
                    timed_out, code = True, -1
                if code:
                    break
        # Keep the last lines, removing staging paths from diagnostics.
        with log.open("rb") as stream:
            stream.seek(max(0, log.stat().st_size - 32000))
            diagnostic = stream.read().decode("utf8", "replace")
        diagnostic = diagnostic.replace(str(stage) + "/", "").replace(str(scratch), "[编译缓存]")
        files = {f["path"] for f in workspace.files()}
        errors = []
        for source, line, message in re.findall(r"(?:^|\n)([^\n:]+\.tex):(\d+):\s*([^\n]+)", diagnostic):
            candidate = (main.parent / source.strip()).as_posix()
            errors.append(dict(path=candidate if candidate in files else main.as_posix(),
                               line=int(line), message=message))
        pdf = out / main.with_suffix(".pdf").name
        ok = code == 0 and pdf.is_file() and pdf.stat().st_size > 0
        if not ok and not errors:
            errors.append(dict(path=main.as_posix(), line=1,
                               message="编译超时" if timed_out else "编译失败，请查看日志"))
        inputs = tracked_inputs(stage, work, out, main, hashes, source_names)
        # Inspect the final engine pass, not latexmk's transient first-pass
        # diagnostics. The last 10 kB of console output can miss an early warning.
        warnings = []
        for ext in (".log", ".blg"):
            report = out / main.with_suffix(ext).name
            if report.is_file():
                with report.open(encoding="utf8", errors="replace") as stream:
                    for line in stream:
                        if build_warning(line):
                            warnings.append(line.strip()[:500])
                        if len(warnings) == 200:
                            warnings.append("Warning list truncated")
                            break
        record = dict(id=bid, main_id=main_id, status="success" if ok else "failed", warnings=warnings,
                      engine=engine, time=now(), source_revision=source_version(inputs), inputs=inputs, errors=errors,
                      log=diagnostic[-10000:])
        if ok:
            shutil.copyfile(pdf, output / "output.pdf")
            # The engine's aux file supplies confirmed display numbers.
            aux = out / main.with_suffix(".aux").name
            numbers = {}
            for part in out.rglob("*.aux") if aux.exists() else []:
                numbers.update(re.findall(r"\\newlabel\{([^{}]+)\}\{\{([0-9A-Za-z.()-]+)\}",
                                          part.read_text(encoding="utf8", errors="replace")))
            record["numbers"] = numbers
            save_json(base / "success.json", record)
        save_json(output / "build.json", record)
        save_json(base / "latest.json", record)
    return latest(workspace, directory, main_id, wid)


if __name__ == "__main__" and sys.argv[1:2] == ["--limited"]:
    import resource
    resource.setrlimit(resource.RLIMIT_CPU, (50, 55))
    resource.setrlimit(resource.RLIMIT_FSIZE, (128 << 20, 128 << 20))
    os.execv(sys.argv[2], sys.argv[2:])
