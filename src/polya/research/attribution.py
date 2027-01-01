"""Check the place and wording of each credit against the exact assembled article."""

import re

from polya.core.errors import Problem, must
from polya.manuscript.analysis import masked
from polya.manuscript.tex_index import CITE, keys
from polya.research import graph

_LEMMA = re.compile(r"\\begin\{lemma\}\s*\\label\{cl:([^{}]+)\}")
_PROOF = re.compile(r"\\begin\{proof\}(.*?)\\end\{proof\}", re.S)
_POINTER = set(
    "also and as by details example for further in lemma more of on proof reader refer see the theorem to we".split()
)


def _parts(state, tex):
    # Host assembly always places lemma proofs next to their statements and
    # the proof of the main result last, even when the article has no lemmas.
    text = masked(tex)
    labels = [*_LEMMA.findall(text), state["target"]]
    proofs = _PROOF.findall(text)
    graph.exact(labels, state["claims"], "证明位置")
    must(len(labels) == len(proofs), "证明与命题的数量不符。")
    opening = re.split(r"\\section\{(?:The model|Notation) and main results\}", text, maxsplit=1)
    definitions = opening[1].partition(r"\begin{theorem}")[0] if len(opening) == 2 else ""
    return dict(zip(labels, proofs)), definitions


def citation_targets(claims, plan):
    """Use source keys, not evidence IDs; one source may have both roles."""
    definitions = set()
    proofs = {key: set() for key in claims}
    for row in plan:
        if row["kind"] == "definition":
            definitions.add(row["source"])
        else:
            proofs[row["claim"]].add(row["source"])
    return {"definition_sources": sorted(definitions), "proof_sources": {k: sorted(v) for k, v in proofs.items()}}


def citation_feedback(items, targets):
    """Explain all mismatches together, including on retries from older checkpoints."""
    issues = []
    for item in items:
        key = item["id"]
        if key not in targets["proof_sources"]:
            continue
        expected = set(targets["proof_sources"][key])
        used = set(keys(CITE, item["statement"])) | set(keys(CITE, item["proof"]))
        missing = expected - set(keys(CITE, item["proof"]))
        extra = used - expected
        if extra or missing:
            issues.append(f"{key}: 陈述或证明多引 {sorted(extra)}，证明缺引 {sorted(missing)}")
    if not issues:
        return ""
    return "引用位置有误。定义来源在主定理前注明，证明只引用对应 proof_sources。 " + "；".join(issues)


def check_positions(state, tex, plan):
    proofs, definitions = _parts(state, tex)
    required = {k: set() for k in proofs}
    for row in plan:
        if row["kind"] == "definition":
            must(row["source"] in keys(CITE, definitions), f"请在定义或模型说明旁注明 {row['source']} 及采用的约定。")
        else:
            required[row["claim"]].add(row["source"])
    for key, text in proofs.items():
        must(
            set(keys(CITE, text)) == required[key], f"{key} 的证明必须在借用处逐项署引，不能仅在陈述或引言中列出文献。"
        )


def _identity(row):
    return row["claim"], row["id"], row["kind"]


def wording_only(state, plan, audit):
    """Limit a writing repair to objections about an existing verified credit."""
    if audit["decision"] != "revise" or not graph.covers_model(state, audit):
        return False
    bad = {r["claim"] for r in audit["attributions"] if r["assessment"] != "accurate"}
    issues = [r for r in audit["findings"] if r["kind"] in graph.CRITICAL]
    if (
        not bad
        or bad != {r["id"] for r in issues}
        or any(r["kind"] != "citation" or r["check"] != "citations" for r in issues)
    ):
        return False
    try:
        graph.exact([_identity(r) for r in audit["attributions"]], [_identity(r) for r in plan], "署引修订")
        graph.verify_review(audit, state["claims"], {r["id"] for r in plan}, state["brief"]["cases"])
    except Problem:
        return False  # Preserve the normal response to inconsistent or substantive objections.
    return True


def verify(plan, audit, *, state=None, tex=None):
    """A citation key or an unrelated quotation alone never establishes attribution."""
    expected = {_identity(r): r for r in plan}
    rows = audit.get("attributions")
    must(isinstance(rows, list), "缺少全文逐项署引审查。")
    graph.exact([_identity(r) for r in rows], expected, "全文逐项署引审查")
    must(audit["checks"]["citations"] == ("ok" if plan else "none"), "全文引用结论与署引任务不一致。")
    if tex is not None:
        proofs, definitions = _parts(state, tex)
    for row in rows:
        ref = expected[_identity(row)]
        hint = f"{row['claim']} 的 {row['id']}"
        must(row["assessment"] == "accurate", hint + " 署引缺失或表述不准确。" + row["reason"])
        passage = " ".join(row["passage"].split())
        must(ref["source"] in keys(CITE, passage), hint + " 缺少对应的文内引用。")
        explanation = re.sub(r"\\[A-Za-z]+", " ", CITE.sub("", passage))
        words = re.findall(r"\b[a-z]{2,}\b", explanation.lower())
        must(len(words) >= 3 and set(words) - _POINTER, hint + " 缺少借用内容或差异说明。")
        if tex is not None:
            region = definitions if row["kind"] == "definition" else proofs[row["claim"]]
            must(passage in " ".join(region.split()), hint + " 的署引说明未在本版对应位置找到。")
