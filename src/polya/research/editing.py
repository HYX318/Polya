"""Write only from reviewed claims. Bind reviews to the exact version to be compiled."""

import re
from collections import Counter

from polya.core.errors import Problem, must
from polya.core.storage import digest
from polya.manuscript.protection import check_polish
from polya.research import (
    attribution,
    contracts,
    fragments,
    graph,
    layout,
    literature,
    paper,
    provenance,
    science,
    structure,
)
from polya.review import polishing


def revise(job, reason, details):
    s = job.state
    if job.stage == "write" and "presentation" in s.get("paper_feedback", {}):
        # A local assembly error does not resolve the previous reader's objections.
        details = dict(details, presentation=s["paper_feedback"]["presentation"])
    s["failures"].append(dict(stage=job.stage, reason=reason, details=details))
    s["paper_feedback"] = details
    if job.stage == "compile":
        s.setdefault("failed_builds", {})[s["paper"]["digest"]] = details
    job.retry("manuscript", "write", reason)


def _revision(feedback, packet):
    """Translate generic errors from earlier engines using the current manuscript rules."""
    previous = feedback.get("previous", {}).get("claims", [])
    if not previous or "claim_references" not in packet:
        return feedback
    problem = feedback.get("problem")
    if problem == "各命题的引用须与已核查文献一致。":
        message = attribution.citation_feedback(previous, packet["citation_targets"])
    elif problem == structure.REFERENCE_MISMATCH:
        message = structure.reference_feedback(previous, packet["claim_references"]) or (
            "旧稿的命题引用符合当前规则。请保留有助于核对推导的间接引用。"
        )
    else:
        return feedback
    return dict(feedback, problem=message) if message else feedback


def write(job):
    s = job.state
    graph.verify_claims(s)
    plan = provenance.plan(s)
    ids = provenance.evidence_ids(plan)
    rules = job.rules()
    draft = s["paper"] or {}
    front = draft.get("part") == "body" and "math" in draft
    part = "front" if front else "body" if contracts.body_first(s) else "compact"
    packet = dict(
        part=part,
        problem=job.problem(),
        notation=s["notation"],
        commands=sorted(fragments.COMMANDS),
        environments=sorted(fragments.ENVIRONMENTS),
        evidence=literature.verified(s, ids, comparison=True),
        attribution_plan=plan,
        preferences=rules["preferences"],
    )
    if front:
        paper.verify_paper(s)
        must(digest(rules) == draft["rules_digest"], "正文写作规则已变化。请使用 sync --rewrite。", 409)
        tex, bib = paper.read_draft(job.store, s)
        packet["manuscript"] = tex
        instructions, schema = contracts.FRONT_RULES, contracts.FRONT
    else:
        packet["claims"] = [science.candidate(s["claims"][k]) for k in graph.order(s["claims"])]
        packet["claim_references"] = structure.claim_references(s["claims"])
        packet["citation_targets"] = attribution.citation_targets(s["claims"], plan)
        instructions = rules["skill"] + "\n" + contracts.CREDIT_RULES
        schema = None
        if part == "body":
            instructions += "\n" + contracts.BODY_RULES
            schema = contracts.BODY
    if s.get("paper_feedback"):
        packet["revision"] = _revision(s["paper_feedback"], packet)
        if s["paper"] and not front:
            packet["current_tex"] = paper.read_draft(job.store, s)[0]
    subject = "front" if front else "article"
    result = job.ask("write", subject, packet, instructions, schema=schema)
    try:
        if front:
            tex = paper.complete(s, tex, result)
        else:
            tex, bib = paper.assemble(s, result)
    except Problem as exc:
        revise(job, str(exc), dict(problem=str(exc), previous=result))
        return
    fingerprint = digest([tex, bib])
    if fingerprint in s.get("failed_builds", {}):
        revise(job, "未修正上次编译或排版问题。", s["failed_builds"][fingerprint])
        return
    if fingerprint in s.get("rejected_layouts", []):
        revise(
            job,
            "写作审查退回的问题尚未修正。",
            s.get("paper_feedback") or dict(problem="修订数学正文的组织与陈述，不要原样重交。"),
        )
        return
    s["paper"] = paper.save_draft(job.store, job.rev, tex, bib, "draft")
    s["paper"].update(part="article" if front else part, sections=paper.headings(tex))
    if front:
        s["paper"].update(
            author_call=draft["author_call"],
            body_digest=draft["digest"],
            body_review_call=draft["math"]["call"],
            front_call=job.gateway.completed["write", "front"],
            front_digest=digest(result),
        )
    else:
        s["paper"]["author_call"] = job.gateway.completed["write", "article"]
    s["paper"]["rules_digest"] = digest(rules)
    s.pop("paper_feedback", None)
    s.pop("build", None)
    s["stage"] = "paper_review"


def paper_review(job):
    s = job.state
    graph.verify_claims(s)
    if s["paper"]["digest"] in s.get("failed_builds", {}):
        revise(job, "退回后仍是编译检查失败的同一稿件。", s["failed_builds"][s["paper"]["digest"]])
        return
    if s["paper"]["digest"] in s.get("rejected_papers", []):
        revise(
            job,
            "稿件与实质异议未解决的旧版相同。",
            s.get("paper_feedback") or dict(problem="请按已修订的证明调整相应正文，不能原样重交。"),
        )
        return
    tex, bib = paper.read_draft(job.store, s)
    plan = provenance.plan(s)
    ids = provenance.evidence_ids(plan)
    packet = dict(
        problem=job.problem(),
        notation=s["notation"],
        manuscript=tex,
        bibliography=bib,
        originals=literature.raw(job, ids, comparison=True),
        attribution_plan=[{k: v for k, v in row.items() if k not in {"step", "distinction"}} for row in plan],
        source_ids=ids,
        inspect_ids=sorted(s["claims"]),
        case_ids=sorted(s["brief"]["cases"]),
        required_claims=[science.statement(s["claims"][k]) for k in graph.order(s["claims"])],
        claim_references=structure.claim_references(s["claims"]),
    )
    part = s["paper"].get("part", "compact")
    packet["part"] = part
    structured = part in {"body", "article"}
    audit = job.ask(
        "paper_review",
        "article",
        packet,
        contracts.ATTRIBUTION_RULES + ("\n" + contracts.PRESENTATION_RULES if structured else ""),
        schema=contracts.article_review(s),
    )
    reviewed = dict(
        revision=job.rev,
        role="paper_review",
        digest=s["paper"]["digest"],
        audit=audit,
        part=part,
        call=job.gateway.completed["paper_review", "article"],
        binding=paper.review_binding(s, audit),
    )
    if attribution.wording_only(s, plan, audit):
        reviewed["blocked"] = "稿件对已核实出处的署引说明需要修订。"
        s["reviews"].append(reviewed)
        s.setdefault("rejected_layouts", []).append(reviewed["digest"])
        revise(job, reviewed["blocked"], dict(findings=audit["findings"], attributions=audit["attributions"]))
        return
    if not science.check_audit(job, reviewed, s["claims"], ids, s["brief"]["cases"]):
        return
    try:
        attribution.verify(plan, audit, state=s, tex=tex)
    except Problem as exc:
        reviewed["blocked"] = str(exc)
        if any(r["assessment"] != "accurate" for r in audit["attributions"]):
            s.setdefault("rejected_layouts", []).append(reviewed["digest"])
        revise(job, str(exc), dict(problem=str(exc), attributions=audit["attributions"]))
        return
    if structured and audit["presentation"]["issues"]:
        reviewed["blocked"] = "论文结构或数学表述需要修改，保留已复核命题。"
        s.setdefault("rejected_layouts", []).append(s["paper"]["digest"])
        revise(job, reviewed["blocked"], dict(presentation=audit["presentation"]["issues"]))
        return
    s["paper"]["math"] = reviewed
    s["stage"] = "write" if part == "body" else "polish" if s["paper"]["kind"] == "draft" else "compile"


def polish(job):
    s = job.state
    must(s["paper"].get("part") != "body", "请先补写摘要和引言。")
    paper.verify_paper(s)
    tex, bib = paper.read_draft(job.store, s)
    counts = Counter()

    def invoke(role, packet, prompt, schema):
        counts[role] += 1
        return job.gateway.call(job.rev, role, f"article.{counts[role]}", prompt, schema)

    try:
        updated, polishing_record = paper.polish(
            tex, bib, job.rules(), invoke, job.config["max_revisions"], locked=paper.locked_block(s)
        )
        check_polish(tex, updated)
        must("^^" not in updated and "\x00" not in updated, "润色不能引入 TeX 转义序列。")
        paper.check_document(s, updated)
    except Problem as exc:
        if exc.status != 422:
            raise
        job.stop("open", "润色校验或局部返修失败，未采纳改动。" + str(exc))
        return
    draft = s["paper"]
    candidate = paper.derived_draft(job.store, job.rev, updated, bib, "polished", draft)
    polishing_record["calls"] = list(job.gateway.completed.values())
    candidate.update(polishing=polishing_record, parent=draft["digest"])
    candidate["polish_binding"] = digest([candidate["parent"], candidate["digest"], polishing_record])
    s["paper"] = candidate
    if updated == tex:
        candidate["math"] = draft["math"]
        s["stage"] = "compile"
    else:
        # Even edits which preserve all TeX tokens may reverse an implication.
        s["stage"] = "paper_review"


def compile_paper(job):
    s = job.state
    must(job.config["tools"]["compile"], "编译尚未获授权。请检查候选稿并启用 tools.compile 后 resume。", 403)
    must(s["paper"]["kind"] == "polished" and s["paper"].get("part") != "body", "当前版本未完成润色。")
    tex, bib = paper.read_draft(job.store, s)
    paper.verify_paper(s, tex=tex)
    paper.check_document(s, tex)
    try:
        polishing._check_wording(tex, tex)
    except ValueError as exc:
        revise(job, str(exc), dict(problem=str(exc)))
        return
    pdf, result = paper.compile_article(tex, bib)
    s["build"] = result
    if not pdf:
        missing = re.search(
            r"File [^\n]*?([A-Za-z0-9_.-]+\.(?:cls|sty|bst|fd))['\x60 ]+not found"
            r"|I couldn't open style file",
            result["log"],
            re.I,
        )
        if missing:
            item = f"（{missing[1]}）" if missing[1] else ""
            job.pause(f"缺少本机 TeX 宏包或文献样式{item}。请检查 build.log 或阶段记录，安装依赖后 resume。")
            return
        issues = result["errors"] or paper.blocking_warnings(result["warnings"])
        revise(job, "编译或版面检查未通过。", dict(issues=issues))
        return
    job.check()

    def preview(n, png):
        name = s["paper"]["base"] + f"/pages/{n:03d}-{digest(png)[:12]}.png"
        job.store.artifact(name, png)
        return name

    try:
        result["pages"] = layout.check_pages(pdf, preview)
    except Problem as exc:
        if exc.status == 503:
            job.pause(str(exc))
            return
        if exc.status != 422:
            raise
        revise(job, str(exc), dict(problem=str(exc)))
        return
    job.check()
    base = f"paper/{job.rev:06d}-" + digest([digest(pdf), result])[:12]
    files = {
        base + "/" + name: job.store.artifact(base + "/" + name, data)
        for name, data in (
            ("main.tex", tex.encode()),
            ("references.bib", bib.encode()),
            ("main.pdf", pdf),
            ("build.log", result["log"].encode()),
        )
    }
    s.update(delivery=dict(base=base, files=files, digest=s["paper"]["digest"]), stage="awaiting_acceptance")
