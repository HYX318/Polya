"""Validate review requests and bind them to the authorized source ranges."""

import hashlib
import json
import re
from dataclasses import dataclass

from polya.core.errors import Problem
from polya.editor.prompts import FIRST
from polya.editor.state import digest, event, queued_task
from polya.manuscript.pdf_reference import extract_reference
from polya.providers.config import configured_provider
from polya.review.context import reading_claims, review_context

TEXT_TYPES = {".tex", ".bib", ".sty", ".cls"}


def scoped_options(options):
    if not isinstance(options, dict):
        raise Problem(400, "任务设置格式不正确。")
    mode, provider = options.get("mode"), options.get("provider")
    if mode not in FIRST or provider not in ("demo", "codex", "openai"):
        raise Problem(400, "请选择有效的任务模式和 Provider。")
    instructions = options.get("instructions", "")
    if not isinstance(instructions, str) or len(instructions) > 30000:
        raise Problem(400, "请输入不超过 30000 个字符的任务要求。")
    web = options.get("web_search", False)
    rounds = options.get("max_revision_rounds", 1)
    if type(web) is not bool or type(rounds) is not int or rounds not in (0, 1):
        raise Problem(400, "请核对检索开关和修订轮数（0 或 1）。")
    if provider != "demo" and options.get("consent") is not True:
        raise Problem(400, "请先确认本次提供给模型的稿件范围。")
    return dict(
        mode=mode,
        provider=provider,
        instructions=instructions,
        consent=options.get("consent") is True,
        web_search=web and mode not in ("polish", "language_flow"),
        max_revision_rounds=0 if mode == "language_flow" else rounds,
    )


def freeze_request(ws, main, body):
    """Resolve and validate the requested permissions before reading any attachments."""
    if body.get("main_id", main) != main:
        raise Problem(409, "主文件已切换，请重新选择目标。")
    mode = body.get("mode", "polish")
    if mode not in FIRST:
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
    frozen["edit_scope"] = (
        "none"
        if mode in ("literature", "reasoning")
        or re.search(r"只(?:读|审阅|审查|提建议)|不(?:要)?(?:写回|改稿|改正文)", instructions)
        else edit_scope
    )
    frozen["protect_math"] = bool(re.search(r"不(?:要)?(?:动|改|改动)公式|保留公式", instructions))
    if re.search(r"(?:不要动|不要改|不动|保留)(?:定理|引理)?陈述", instructions):
        statements = [r for c in ws.outline(main)["claims"] for r in c["statement"]]
        if frozen["edit_scope"] != "none" and any(
            t["file_id"] == r["file_id"] and t["start"] < r["end"] and r["start"] < t["end"]
            for t in frozen["targets"]
            for r in statements
        ):
            raise Problem(422, "当前选区含受保护的陈述，请仅选中需要修改的证明。")
    return frozen, body


def read_context(ws, frozen, outline, body):
    """Read a consistent copy of each selected file and record its revision."""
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
            raw = ws.bytes(fid)
            context_files[path.relative_to(ws.root).as_posix()] = extract_reference(raw)
            frozen.setdefault("extra_revisions", {})[fid] = hashlib.sha256(raw).hexdigest()
        elif fid in refs:
            raise Problem(422, "请选择 TeX、BibTeX 或 PDF 文献。")
    if ws.stale(frozen) or outline["revision"] != frozen["revision"]:
        raise Problem(409, "读取上下文时稿件已修改，请刷新选区。")
    return dict(
        files=context_files,
        outline=outline,
        reference_paths=[ws.path(fid).relative_to(ws.root).as_posix() for fid in frozen["reference_ids"]],
    )


@dataclass(frozen=True)
class PreparedReview:
    task: dict
    frozen: dict
    context: dict
    range_claims: dict


def prepare_review(frozen, context, opts, skill, *, prior_issues, prior_replies, prior_sources, review_of):
    """Build the durable task and its separate, bounded in-memory context."""
    automatic = opts["mode"] == "polish"
    outline = context.get("outline", {})
    reading_format = dict(
        preamble=outline.get("reading_preamble", ""),
        refs={c["label"]: c["number"] for c in outline.get("claims", []) if c.get("label") and c.get("number")},
    )
    whole_ids = {r["id"] for r in outline.get("whole", [])}
    selected_ids = {t.get("range_id") for t in frozen["targets"]}
    covers_paper = bool(whole_ids) and selected_ids == whole_ids and len(whole_ids) == len(frozen["targets"])
    scope = frozen.get("review_scope", "whole" if covers_paper else "selected")
    if scope not in ("selected", "whole"):
        raise Problem(422, "请选择有效的审查范围。")
    if scope == "whole" and not covers_paper:
        raise Problem(422, "全文审查需要明确选中完整稿件。")
    frozen = dict(frozen, review_scope=scope)
    statements = reading_claims(context, frozen["targets"])
    context = review_context(context, frozen["targets"], scope, prepare_search=opts["web_search"], mode=opts["mode"])
    size = len(json.dumps(context, ensure_ascii=False).encode())
    if automatic:
        size += sum(len(t["text"].encode()) for t in frozen["targets"])
    if opts["provider"] != "demo" and size > 1_800_000:
        raise Problem(413, "本次模型读取上下文超过 1.8 MB，请缩小读取范围。")
    task = queued_task(frozen, opts, prior_issues, prior_replies, prior_sources)
    if opts["provider"] == "openai":
        task.update(model=opts["model"], reasoning_effort=opts["reasoning_effort"], usage_calls=[])
    if automatic:
        if opts["provider"] == "openai":
            task.update(review_model=opts["review_model"], review_reasoning_effort=opts["review_reasoning_effort"])
        if skill:
            task.update(skill="math-writing", skill_digest=digest(skill))
            # Freeze a complete skill for this job without serializing its contents
            # in task history, sending a local path, or enabling CLI filesystem tools.
            context["_skill"] = skill
    if context.get("public_citations"):
        task["search"]["citations"] = context["public_citations"]
    task["reading_claims"] = statements
    task["reading_format"] = reading_format
    if review_of:
        task["review_of"] = review_of
    task["context_files"] = list(context["files"])
    task["context_excerpts"] = context.get("context_excerpts", [])
    event(task, "orchestrator", "queued", "已冻结版本和授权范围。")

    # Indexed ownership resolves older reports locally, including proof IDs
    # for directly referenced statements whose proofs are not model input.
    range_claims = {r["id"]: c["id"] for c in outline.get("claims", []) for r in c["statement"] + c["proofs"]}
    return PreparedReview(task, frozen, context, range_claims)
