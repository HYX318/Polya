"""Host-owned articles, immutable draft versions and the editor's exact polish pipeline."""

import re
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

from polya.core.errors import Problem, must
from polya.core.storage import digest
from polya.manuscript import builds
from polya.manuscript.tex_index import CITE, LABEL, REF, keys
from polya.manuscript.workspace import Workspace
from polya.research import attribution, graph, provenance, sources, structure
from polya.research.fragments import LABEL_ID, fragment
from polya.research.settings import require_model
from polya.review import polish_review
from polya.review.context import review_context

_CLASS = "\\documentclass[11pt,reqno]{amsart}\n"
_THEOREMS = r"""\usepackage{amsmath,amssymb,amsthm}
\newtheorem{theorem}{Theorem}[section]
\newtheorem{lemma}[theorem]{Lemma}
\theoremstyle{definition}
\newtheorem{definition}[theorem]{Definition}
\newtheorem{assumption}{Assumption}
\theoremstyle{remark}
\newtheorem{remark}[theorem]{Remark}
\numberwithin{equation}{section}
"""
# The default amsart running title cannot wrap. Do not abbreviate an
# author's title or suppress an overfull box. Center the manuscript on A4
# and use folios. Map CM extension glyphs (e.g. large delimiters) to
# Unicode before the fonts are loaded so Poppler can emit valid -bbox XML.
LEGACY_PREAMBLE = _CLASS + _THEOREMS
PREAMBLE = (
    _CLASS
    + r"""\usepackage[noTeX]{mmap}
\usepackage[a4paper,hcentering,textwidth=33pc,textheight=50pc,footskip=24pt]{geometry}
\pagestyle{plain}
"""
    + _THEOREMS
)


def plain(value):
    must(not any(c in value for c in "\\{}^~\x00"), "标题或书目元数据中不能有 TeX 命令。")
    return re.sub(r"([&%#_$])", r"\\\1", " ".join(value.split()))


def bibliography(state, cited):
    entries = []
    for key in sorted(cited):
        s = state["sources"][key]
        must(sources.complete_metadata(s), f"文献 {key} 的书目信息不完整，不能写入参考文献。")
        manuscript = s.get("kind") == "local_manuscript"
        note = s["version"]
        if manuscript:
            # A bibliography receipt retained across a rescan cannot replace evidence.
            evidence = next(
                (
                    k
                    for k, item in state.get("evidence", {}).items()
                    if item["source"] == key and item["status"] == "verified"
                ),
                None,
            )
            must(evidence, f"手稿 {key} 缺少独立核对的证据，不能写入参考文献。")
            graph.usable(state, evidence, comparison=True)
            note = "Local manuscript, undated. " + note
        elif s["doi"]:
            note += ", DOI " + s["doi"]
        elif s["url"] and s["origin"] != "arxiv":
            note += ", " + s["url"]
        if s["origin"] == "arxiv":
            note = "arXiv " + note
        kind = "unpublished" if manuscript else "misc"
        fields = ["author = {" + plain(s["authors"]) + "}", "title = {{" + plain(s["title"]) + "}}"]
        if not manuscript:
            fields.append("year = {" + s["year"] + "}")
        fields.append("note = {" + plain(note) + "}")
        entries.append("@" + kind + "{" + key + ",\n  " + ",\n  ".join(fields) + "\n}\n")
    return "\n".join(entries)


def _preliminaries(blocks):
    for block in blocks:
        env, label, text = block["kind"], block["label"], fragment(block["text"])
        if env == "paragraph":
            must(not label, "说明段落不单独编号。")
            yield text
        else:
            must(
                env in {"definition", "assumption"} and LABEL_ID.fullmatch(label) and not label.startswith("cl:"),
                "定义与假设需要独立的字面标签。",
            )
            yield "\n".join([r"\begin{" + env + r"}\label{" + label + "}", text, r"\end{" + env + "}"])


def _front_matter(tex, result):
    """Insert the opening once, without asking the writer to reproduce the body."""
    before, marker, after = tex.partition(r"\maketitle")
    must(marker and marker not in after and r"\begin{abstract}" not in tex, "数学正文的题头已改变。", 409)
    opening = "\n\n".join(
        [
            r"\begin{abstract}" + "\n" + fragment(result["abstract"]) + "\n" + r"\end{abstract}",
            marker,
            r"\section{Introduction}",
            fragment(result["introduction"]),
        ]
    )
    return before + opening + after


def current_template(tex):
    """Refresh only the known host prefix. Never parse or edit the author's text."""
    if tex.startswith(LEGACY_PREAMBLE + r"\title{"):
        return PREAMBLE + tex[len(LEGACY_PREAMBLE) :]
    return tex


def complete(state, tex, result):
    must(state["paper"].get("part") == "body", "缺少可补写摘要和引言的数学正文。")
    verify_paper(state)
    full = _front_matter(current_template(tex), result)
    check_document(state, full)
    return full


def headings(tex):
    # Resolve the one host-owned compound heading for a plain text outline.
    return [
        ("Proof of the main theorem" if title.startswith("Proof of Theorem~") else title)
        for title in re.findall(r"^\\section\{(.+)\}$", tex, re.M)
    ]


def assemble(state, result):
    graph.verify_claims(state)
    claims, target = state["claims"], state["target"]
    items = graph.indexed(result["claims"], "稿件命题")
    graph.exact(list(items), claims, "稿件命题")
    plan = provenance.plan(state)
    cited = {row["source"] for row in plan}
    targets = attribution.citation_targets(claims, plan)
    for key, item in items.items():
        text = fragment(item["statement"]) + "\n" + fragment(item["proof"])
        allowed = set(targets["proof_sources"][key])
        if set(keys(CITE, text)) != allowed:
            message = attribution.citation_feedback(items.values(), targets)
            raise Problem(400, message or "各命题的引用须与已核查文献一致。")
    feedback = structure.reference_feedback(items.values(), structure.claim_references(claims))
    must(not feedback, feedback)
    sections = structure.plan(claims, target, result.get("sections", []))
    model = state["brief"].get("model_tex") or state["brief"]["applied"]
    opening = "The model and main results" if model else "Notation and main results"
    parts = [
        PREAMBLE + r"\title{" + plain(result["title"]) + "}\n" + r"\date{}",
        r"\begin{document}",
        r"\maketitle",
        r"\section{" + opening + "}",
        fragment(result["setting"]),
        *_preliminaries(result.get("preliminaries", [])),
    ]

    def statement(k, env):
        parts.append(
            "\n".join(
                [r"\begin{" + env + r"}\label{cl:" + k + "}", items[k]["statement"].strip(), r"\end{" + env + "}"]
            )
        )

    def proof(k):
        parts.append("\n".join([r"\begin{proof}", items[k]["proof"].strip(), r"\end{proof}"]))

    statement(target, "theorem")
    for section in sections:
        parts.append(r"\section{" + section["title"] + "}")
        if section["lead"].strip():
            parts.append(fragment(section["lead"]))
        for k in section["lemmas"]:
            statement(k, "lemma")
            proof(k)
    if sections:
        parts.append(r"\section{Proof of Theorem~\ref{cl:" + target + "}}")
    proof(target)
    if result["discussion"]:
        parts.append(
            r"\begin{remark}\label{rem:scope}" + "\n" + fragment(result["discussion"]) + "\n" + r"\end{remark}"
        )
    if cited:
        parts += [r"\bibliographystyle{plain}", r"\bibliography{references}"]
    parts.append(r"\end{document}")
    tex = "\n\n".join(parts) + "\n"
    if "abstract" in result:
        tex = _front_matter(tex, result)
    check_document(state, tex)
    return tex, bibliography(state, cited)


def locked_block(state):
    statement = state["brief"]["target_tex"].strip()
    if not statement:
        return ""
    return "\n".join((r"\begin{theorem}\label{cl:" + state["target"] + "}", statement, r"\end{theorem}"))


def check_document(state, tex):
    must(
        not re.search(r"[\u3400-\u9fff\uf900-\ufaff]", tex),
        "英文论文中夹有中文说明。请把条件完整写成英文，数学环境只保留相应公式。",
        422,
    )
    labels = LABEL.findall(tex)
    must(len(labels) == len(set(labels)) and all(LABEL_ID.fullmatch(k) for k in labels), "稿件有重复或无效标签。")
    must(set(keys(REF, tex)) <= set(labels), "稿件含未定义的交叉引用。")
    structure.no_forward_conditions(tex)
    must({k[3:] for k in labels if k.startswith("cl:")} == state["claims"].keys(), "稿件没有逐项对应审查过的命题。")
    locked = locked_block(state)
    if locked:
        must(tex.count(locked) == 1, "正文必须保留作者锁定的 target_tex。", 422)
    if state["brief"].get("model_tex"):
        header = r"\begin{theorem}\label{cl:" + state["target"] + "}"
        _, start, body = tex.partition(header)
        statement, end, _ = body.partition(r"\end{theorem}")
        must(start and end, "未找到主定理，无法核对主模型。", 422)
        require_model(state["brief"], statement)
    plan = provenance.plan(state)
    citations = {row["source"] for row in plan}
    must(set(keys(CITE, tex)) == citations, "全文含未核查或缺失的引用。")
    attribution.check_positions(state, tex, plan)


def save_draft(store, rev, tex, bib, kind):
    base = "versions/%06d-%s-%s" % (rev, kind, digest([tex, bib])[:12])
    files = {
        base + "/main.tex": store.artifact(base + "/main.tex", tex.encode()),
        base + "/references.bib": store.artifact(base + "/references.bib", bib.encode()),
    }
    return dict(base=base, files=files, kind=kind, digest=digest([tex, bib]))


def derived_draft(store, rev, tex, bib, kind, previous):
    """Carry authorship and composition provenance, never another version's approvals."""
    draft = save_draft(store, rev, tex, bib, kind)
    for field in (
        "part",
        "sections",
        "author_call",
        "rules_digest",
        "body_digest",
        "body_review_call",
        "front_call",
        "front_digest",
    ):
        if field in previous:
            draft[field] = previous[field]
    return draft


def read_draft(store, state):
    paper = state["paper"]
    tex, bib = [
        store.read_artifact(paper["base"] + "/" + f, paper["files"][paper["base"] + "/" + f]).decode()
        for f in ("main.tex", "references.bib")
    ]
    must(paper["digest"] == digest([tex, bib]), "稿件版本冲突。")
    return tex, bib


def stage_workspace(tmp, tex, bib):
    directory = Path(tmp) / "source"
    directory.mkdir()
    (directory / "main.tex").write_bytes(tex.encode())
    (directory / "references.bib").write_bytes(bib.encode())
    ws = Workspace(directory, "research", Path(tmp) / "meta")
    main = next(f["id"] for f in ws.files() if f["path"] == "main.tex")
    return ws, main


def polish(tex, bib, rules, invoke, retries, *, locked=""):
    with TemporaryDirectory(prefix="polya-draft-") as tmp:
        ws, main = stage_workspace(tmp, tex, bib)
        outline = ws.outline(main)
        frozen = ws.freeze(
            main,
            outline["revision"],
            [{"range_id": r["id"]} for r in outline["whole"] if r["path"] == "main.tex"],
            "polish",
        )
        targets = frozen["targets"]
        for i, target in enumerate(targets):
            target["id"] = f"section-{i + 1}"
            if locked and locked in target["text"]:
                start = target["text"].index(locked)
                target["nonprose_ranges"] = sorted([*target.get("nonprose_ranges", []), (start, start + len(locked))])
        context = review_context(
            dict(files={"main.tex": tex}, outline=outline, preferences=rules["preferences"]),
            targets,
            "selected",
            mode="polish",
        )
        if locked:
            context["files"]["locked-theorem.tex"] = locked
        edits, receipt = polish_review.run(
            targets, context, "保留全部数学推导、文献和结论强度。", rules["skill"], invoke, retries=retries
        )
        if edits:
            must(polish_review.approved(receipt, edits), "未找到当前改动的润色复核记录。")
            ws.apply(frozen, edits)
        return ws.read(main)["text"], dict(edits=edits, receipt=receipt, rules_digest=digest(rules))


def blocking_warnings(warnings):
    return list(dict.fromkeys(w for w in warnings if not w.lower().startswith("underfull")))


def compile_article(tex, bib):
    must("pdflatex" in builds.available_engines(), "请安装 pdfLaTeX 后 resume。")
    if bib:
        must(shutil.which("latexmk") and shutil.which("bibtex"), "有参考文献时需要 latexmk 和 BibTeX。")
    with TemporaryDirectory(prefix="polya-article-") as tmp:
        ws, main = stage_workspace(tmp, tex, bib)
        output = Path(tmp) / "builds"
        result = builds.compile_paper(ws, output, main, "research", "pdflatex")
        blocking = blocking_warnings(result["warnings"])
        ok = result["status"] == "success" and not result.get("stale") and not blocking
        pdf = (output / main / result["id"] / "output.pdf").read_bytes() if ok else None
        return pdf, {k: result[k] for k in ("status", "warnings", "log", "errors", "source_revision")}


def review_binding(state, audit):
    return digest([state["paper"]["digest"], state["brief"], state["claims"], audit])


def verify_delivery(store, state):
    """Recheck the exact delivered text. A preserved legacy copy is read-only."""
    historical = bool(state.get("legacy_delivery"))
    if historical:
        must(
            state["legacy_delivery"] == state["delivery"]["digest"]
            and "attributions" not in state["paper"].get("math", {}).get("audit", {})
            and not any(c.get("prior") for c in state["claims"].values()),
            "历史交付标记与当前记录不一致。",
            409,
        )
    tex, _ = read_draft(store, state)
    verify_paper(state, historical=historical, tex=tex)


def verify_paper(state, *, historical=False, tex=None):
    graph.verify_claims(state)
    paper = state["paper"]
    audit = paper.get("math", {})
    if historical:
        ids = graph.evidence_ids(state["claims"].values())
    else:
        plan = provenance.plan(state)
        ids = provenance.evidence_ids(plan)
    must(
        audit.get("digest") == paper["digest"]
        and audit.get("binding") == review_binding(state, audit.get("audit"))
        and graph.covers_model(state, audit["audit"])
        and graph.verify_review(audit["audit"], state["claims"], ids, state["brief"]["cases"], historical=historical),
        "缺少对应全文版本的独立数学审查。",
    )
    if not historical:
        attribution.verify(plan, audit["audit"], state=state, tex=tex)
    if paper.get("part") in {"body", "article"}:
        presentation = audit["audit"].get("presentation", {})
        must(
            presentation.get("issues") == []
            and all(presentation.get(k, "").strip() for k in ("headings", "notation", "statements", "proofs")),
            "缺少对应版本的正文结构审查或仍有未解决的写作问题。",
        )
    if paper["kind"] == "polished":
        p = paper["polishing"]
        must(
            paper["polish_binding"] == digest([paper["parent"], paper["digest"], p])
            and (bool(p["edits"]) == (paper["parent"] != paper["digest"]))
            and (not p["edits"] or polish_review.approved(p["receipt"], p["edits"])),
            "独立润色复核与稿件改动不匹配。",
        )
