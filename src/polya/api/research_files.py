"""Browser file inputs and revision-scoped, checksum-verified local downloads."""

import base64
import binascii
import json
import zipfile
from io import BytesIO
from pathlib import Path

from polya.api.resources import Resource
from polya.core.errors import Problem, must
from polya.manuscript import pdf_reference
from polya.research import settings
from polya.research.store import (
    DATABASE,
    MAX_REF_BYTES,
    MAX_REF_COUNT,
    independent_root,
    reference_name,
)

TEXT = "text/plain; charset=utf-8"
PAPER_FILES = {"main.tex": TEXT, "references.bib": TEXT, "build.log": TEXT, "main.pdf": "application/pdf"}


def workspace_path(body, *, opening=False):
    raw, child = body.get("path"), body.get("child", "")
    must(
        isinstance(raw, str) and raw.strip() and "\x00" not in raw and (raw == "~" or raw.startswith(("/", "~/"))),
        "请选择本机目录，或填写完整路径。",
    )
    root = Path(raw).expanduser()
    must(".." not in root.parts and not root.is_symlink(), "请使用实际目录，不能包含上级路径或目录链接。")
    if "child" in body:
        must(not opening and root.is_dir(), "请选择已存在的上级目录。")
        must(
            isinstance(child, str)
            and child
            and child == child.strip()
            and child.isprintable()
            and child not in (".", "..")
            and "/" not in child
            and "\\" not in child,
            "子目录名称不能为空或包含路径分隔符。",
        )
        root = root / child
        must(not root.exists() and not root.is_symlink(), "该子目录已存在。请换一个名称，或直接选择空目录。", 409)
    return independent_root(root)


def child_projects(body):
    """Only list names one level below the directory selected by the author."""
    parent = workspace_path(body, opening=True)
    must(parent.is_dir(), "请先选择已存在的上级目录。")
    matches = []
    for child in parent.iterdir():
        if child.is_symlink() or not child.is_dir():
            continue
        db = child / DATABASE
        if not db.is_symlink() and db.is_file() and db.stat().st_nlink == 1:
            matches.append(dict(name=child.name, path=str(child)))
    return dict(entries=sorted(matches, key=lambda row: row["name"].casefold()))


def upload(file, *, reference=False):
    must(
        isinstance(file, dict) and isinstance(file.get("name"), str) and isinstance(file.get("data"), str),
        "请选择一个文件。",
    )
    # Never interpret a browser filename as a local path.
    name = file["name"]
    must(name and name.isprintable() and "/" not in name and "\\" not in name, "文件名无效。")
    suffix = Path(name).suffix.lower()
    if reference:
        limit, message = MAX_REF_BYTES, "参考文件上限 32 MiB。"
    else:
        limit = pdf_reference.MAX_PDF_BYTES if suffix == ".pdf" else pdf_reference.MAX_TEXT_BYTES
        message = "PDF 上限 32 MiB，其他文件上限 1 MiB。"
    must(len(file["data"]) <= (limit + 2) // 3 * 4, message, 413)
    try:
        raw = base64.b64decode(file["data"], validate=True)
    except (ValueError, binascii.Error):
        raise Problem(422, "文件未完整传送，请重新选择。") from None
    must(0 < len(raw) <= limit, "文件为空或过大。", 413)
    return raw, suffix


def references(files):
    must(isinstance(files, list), "请提供参考文件列表。")
    must(len(files) <= MAX_REF_COUNT, "每次最多添加 64 个参考文件。", 413)
    for file in files:
        raw, _ = upload(file, reference=True)
        yield file["name"], raw


def read_reference(store, state, index):
    """Only the original, checkpointed bytes can be downloaded or registered."""
    refs = state.get("refs", [])
    must(type(index) is int and 0 <= index < len(refs), "没有这个参考文件。", 404)
    item = refs[index]
    name = reference_name(item["name"])
    path = store.path("ref/" + name)
    must(
        path.is_file() and path.stat().st_size == item["size"] <= MAX_REF_BYTES,
        "参考文件缺失或已改变，请核对 ref/ 内的副本。",
        409,
    )
    return name, store.read_artifact("ref/" + name, item["sha256"])


def import_brief(file):
    """Extract locally for the author to edit. No storage, model or network."""
    raw, suffix = upload(file)
    if suffix == ".pdf":
        text = "\n\n".join(pdf_reference.extract_pages(raw).values())
    else:
        must(suffix in {".md", ".txt", ".tex", ".json"}, "请提供 TXT、Markdown、TeX、PDF 或课题 JSON。")
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeError:
            raise Problem(422, "请将课题文件另存为 UTF-8。") from None
    must(text.strip() and "\x00" not in text, "没有可用的问题描述。")
    if suffix == ".json":

        def unique(items):
            result = dict(items)
            must(len(items) == len(result), "课题文件中有重复字段。")
            return result

        try:
            return dict(brief=settings.checked_brief(json.loads(text, object_pairs_hook=unique)))
        except ValueError:
            raise Problem(422, "课题文件不是有效的 JSON。") from None
    return dict(text=text.strip(), title=Path(file["name"]).stem)


def archive(files):
    stream = BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as bundle:
        for name, data in files.items():
            bundle.writestr(name, data)
    return stream.getvalue()


def resource(store, revision, kind, name):
    """Only serve files explicitly referenced by a selected checkpoint."""
    _, s = store.load(revision)
    if kind == "ref":
        must(name.isascii() and name.isdigit() and len(name) <= 2, "参考文件编号无效。", 404)
        filename, raw = read_reference(store, s, int(name))
        return Resource(raw, "application/octet-stream", filename)
    if kind == "source":
        src = s["sources"].get(name, {})
        path = src.get("original", "")
        must(path.startswith("sources/") and path in src["files"], "没有这份原文。", 404)
        suffix = Path(path).suffix
        must(suffix in {".tex", ".txt", ".md", ".pdf"}, "原文格式无效。", 409)
        mime = "application/pdf" if suffix == ".pdf" else TEXT
        return Resource(store.read_artifact(path, src["files"][path]), mime)
    if kind == "page":
        page = next((p for p in s.get("build", {}).get("pages", []) if str(p["page"]) == name), None)
        must(page and page["preview"].startswith("versions/"), "没有此页预览。", 404)
        return Resource(store.read_artifact(page["preview"], page.get("sha256")), "image/png")
    if kind in {"paper", "delivery"} and s[kind]:
        item = s[kind]
        must(item["base"].startswith("versions/" if kind == "paper" else "paper/"), "版本路径无效。", 409)

        def read(filename):
            path = item["base"] + "/" + filename
            must(filename in PAPER_FILES and path in item["files"], "版本内没有该文件。", 404)
            return store.read_artifact(path, item["files"][path])

        if kind == "delivery" and name == "paper.zip":
            from polya.research.paper import verify_delivery

            must(store.load()[0] == revision, "请重新核对最新交付稿。", 409)
            store.verify(s)
            verify_delivery(store, s)
            return Resource(archive({k: read(k) for k in PAPER_FILES}), "application/zip", f"paper-r{revision}.zip")
        data = read(name)
        return Resource(data, PAPER_FILES[name])
    raise Problem(404, "检查点中没有这份材料。")
