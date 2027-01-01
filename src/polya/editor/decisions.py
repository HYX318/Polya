"""Scope checks and verifier decisions on issues and candidate edits."""

import re

from polya.core.errors import Problem
from polya.core.schema import validate
from polya.editor.state import digest
from polya.manuscript.protection import (
    check_polish,
    check_prose_range,
)
from polya.review.evidence import clean_sources
from polya.review.schemas import SCHEMAS


def presentation_kind(issue):
    """The saved verdict remains authoritative for a resolved historical objection."""
    if issue.get("verdict") == "resolved":
        return "resolved"
    if issue.get("kind") in ("note", "optional"):
        return issue["kind"]
    return "question"


def has_open_questions(issues):
    return any(presentation_kind(issue) == "question" for issue in issues)


def changed_strength(before, after):
    """Catch common explicit strength changes even when a model rubber-stamps the wording."""

    def features(s):
        s = s.lower()
        return (
            bool(re.search(r"uniqu\w*\s+(?:travell?ing\s+)?wave\b|(?:wave|profile)\s+is\s+unique", s)),
            bool(
                re.search(r"unique\s+(?:wave\s+)?speed|speed\s+is\s+unique|uniqueness of (?:the )?(?:wave )?speed", s)
            ),
            bool(re.search(r"strictly|(?<!\\)<(?![=>])|(?<![=\\])>(?!=)|\\(?:ll|gg)\b", s)),
            bool(re.search(r"\\(?:leq?|geq?|leqslant|geqslant)\b|<=|>=|≤|≥", s)),
        )

    old, new = features(before), features(after)
    return (new[0] and not old[0]) or (old[1] and not new[1] and new[0]) or (new[2] and old[3] and not new[3])


def role_issues(role, result):
    issues = []
    for n, item in enumerate(result.get("issues", []), 1):
        issue = dict(item, id=f"{role}-{n}", role=role)
        if issue["severity"] in ("P0", "P1", "P2") and issue["kind"] != "question":
            # Preserve a serious objection when a reviewer gave it inconsistent labels.
            issue.update(
                kind="question",
                headline="待核实：" + item["headline"],
                suggestion="独立复核需确认这项严重性标注的依据，并指出是否需要改文。",
            )
        question = issue["kind"] == "question"
        issue.update(verdict="open" if question else "noted", resolution="待复核" if question else "")
        issues.append(issue)
    return issues


def candidate_patches(report, targets, task):
    by_id = {t["id"]: t for t in targets}
    patches = []
    for n, item in enumerate(report.get("candidates", []), 1):
        target = by_id.get(item["target_id"])
        if not target or target["text"].count(item["before"]) != 1:
            raise ValueError("候选修改的原文不在授权范围内，或定位不唯一。请缩小选区重试。")
        if item["before"] == item["after"]:
            continue
        p = dict(
            item,
            id=f"p{n}",
            base_revision=task["base_revision"],
            before_hash=digest(item["before"]),
            status="blocked",
            verification="待独立复核",
        )
        if p["group"].lower() in ("none", "null", "无"):
            p["group"] = None
        if changed_strength(p["before"], p["after"]):
            p["strength"] = "changed"
        patches.append(p)
    return patches


def validate_report(task, role, packet, result):
    """Bind each reported item to the scope and evidence actually sent."""
    validate(result, SCHEMAS[role])
    for i, issue in enumerate(result.get("issues", [])):
        if issue["kind"] == "question" and not issue["suggestion"].strip():
            raise ValueError(f"issues[{i}].suggestion 需具体说明如何处理这个问题。")
    if role == "verifier":
        requested = {i["id"] for i in packet["objections"]}
        result["resolutions"] = [r for r in result["resolutions"] if r["id"] in requested]
    if task["edit_scope"] == "none" and "candidates" in result:
        result["candidates"] = []
    if role != "search":
        targets = {t["id"]: t for t in task["targets"]}
        for field in ("issues", "candidates", "sources", "dependencies"):
            if any(item["target_id"] not in targets for item in result.get(field, [])):
                raise ValueError("角色返回的意见超出所选审查范围，请重试。")
        supplied_ids = {c["id"] for c in packet["context"]["outline"].get("claims", [])}
        if any(dep["claim_id"] not in supplied_ids for dep in result.get("dependencies", [])):
            raise ValueError("依赖指向本次上下文以外的命题，请重试。")
        for item in result.get("candidates", []):
            if targets[item["target_id"]]["text"].count(item["before"]) != 1:
                raise ValueError("候选修改的原文不在所选范围内，或定位不唯一。")
    if role == "literature":
        # Persist the same evidence classification that the editor and verifier will see.
        result["sources"] = clean_sources(
            result,
            files=packet["context"].get("files", {}),
            reference_paths=packet["context"].get("reference_paths", ()),
            public=packet.get("public_sources", []),
            queries=packet.get("search", {}).get("queries", []),
        )


def apply_verdicts(check, issues, candidates, *, mode, targets, sources, errors, focused):
    """Apply the verifier's verdicts in place. Incomplete review blocks writeback."""
    for issue in issues:
        votes = [v for v in check["resolutions"] if v["id"] == issue["id"]]
        if len(votes) == 1:
            issue.update(verdict=votes[0]["verdict"], resolution=votes[0]["reason"])
            if issue.get("kind") in ("note", "optional") and issue["verdict"] != "resolved":
                # A reply to an otherwise informational item can reveal a genuine gap.
                first_sentence = re.split(r"(?<=[。！？])|(?<=[.!?])\s+|\n", issue["resolution"].strip(), maxsplit=1)[0]
                issue.update(kind="question", headline=first_sentence)
        elif presentation_kind(issue) == "question":
            issue.update(verdict="open", resolution="缺少唯一的复核裁决。")
    if not focused:
        issues.extend(role_issues("verifier", check))
    for p in candidates:
        decisions = [v for v in check["patches"] if v["id"] == p["id"]]
        if len(decisions) == 1:
            vote = decisions[0]
            p["verification"] = vote["reason"]
            p["status"] = {"verified": "ready", "blocked": "blocked", "decision": "decision"}[vote["verdict"]]
        else:
            p["verification"] = "独立复核没有给出唯一的逐条裁决。"
        if p["strength"] != "preserved" and p["status"] == "ready":
            p["status"] = "decision" if mode == "joint" else "blocked"
        if mode == "language_flow":
            if p["status"] == "decision":
                p["status"] = "blocked"
            target = next(t for t in targets if t["id"] == p["target_id"])
            try:
                check_prose_range(target, p["before"])
                check_polish(target["text"], target["text"].replace(p["before"], p["after"], 1))
            except Problem as exc:
                p.update(status="blocked", verification=str(exc))
        if (
            errors
            or check["decision"] == "revise"
            or any(
                i["severity"] in ("P0", "P1", "P2")
                and presentation_kind(i) == "question"
                and i["target_id"] == p["target_id"]
                for i in issues
            )
        ):
            p["status"] = "blocked"
        known_issues = {i["id"] for i in issues}
        known_sources = {s["id"]: s for s in sources}
        if any(i not in known_issues for i in p["issue_ids"]) or any(
            sid not in known_sources or known_sources[sid]["relation"] not in ("direct", "adapt")
            for sid in p["evidence_ids"]
        ):
            p.update(status="blocked", verification="建议引用的证据或异议无法核对。")
    decision = check["decision"]
    if decision == "clear" and (errors or has_open_questions(issues)):
        decision = "open"
    elif decision == "open" and not errors and not has_open_questions(issues):
        decision = "no_open_questions"

    return decision
