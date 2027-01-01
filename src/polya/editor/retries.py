"""Translate a retry into a fresh selection and carry only still-authorized discussions."""

from dataclasses import dataclass
from typing import Optional

from polya.core.errors import Problem
from polya.core.storage import now
from polya.editor.state import ACTIVE
from polya.providers.config import configured_provider


@dataclass(frozen=True)
class Retry:
    request: dict
    task_id: Optional[str]
    issue_id: Optional[str] = None


def retry_mode(task, body, action):
    mode = body.get("mode", task["mode"])
    if action == "retry" and task["mode"] != "polish" and body.keys() <= {"consent"}:
        mode = "language_flow"
    convert = mode in ("language_flow", "polish") and task["mode"] != mode
    if convert and task["status"] in ACTIVE:
        raise Problem(409, "请先结束当前审查，再按语言与逻辑重审。")
    # An explicitly requested change of review scope can start with the currently
    # configured service. Clients that did not identify the new mode keep their provider.
    provider = (
        configured_provider()
        if convert and body.get("mode") == mode and task["provider"] != "demo"
        else task["provider"]
    )
    return mode, provider, convert


def prepare_retry(ws, task, old, action, body):
    """Keep the original scope on retry. A change of mode starts a fresh review."""
    mode, provider, convert = retry_mode(task, body, action)
    request = dict(
        mode=mode,
        provider=provider,
        revision=old["revision"],
        instructions="" if convert else task.get("instructions", ""),
        reference_ids=old.get("reference_ids", list(old.get("extra_revisions", {}))),
    )
    expected = dict(old, extra_revisions={}) if convert else old
    parent = None if convert else task["id"]
    if action == "retry" and "issue_id" in body:
        issue, selections, web = _issue_selection(ws, task, old, expected, body, mode)
        request.update(
            targets=selections,
            review_scope="selected",
            edit_scope="none",
            web_search=web,
            consent=body.get("consent") is True,
        )
        return Retry(request, parent, issue["id"] if parent else None)

    if ws.stale(expected) and not body.get("targets"):
        raise Problem(409, "稿件已变，请在当前版本重新选择范围后启动审查。")
    selections = old["selections"]
    pid = body.get("patch_id") or (body.get("id") if action == "feedback" else None)
    if pid and not body.get("targets"):
        wanted = next((p["target_id"] for p in task["patches"] if p["id"] == pid), None)
        if wanted is None:
            raise Problem(404, "未找到需要重新审阅的建议。")
        selections = [sel for sel, t in zip(selections, old["targets"]) if t["id"] == wanted]
    request.update(
        targets=selections,
        edit_scope=old.get("edit_scope", "selected_ranges"),
        web_search=task.get("web_search", False),
    )
    if not pid and "targets" not in body and "review_scope" in old:
        request["review_scope"] = old["review_scope"]
    request.update(body)
    if action == "feedback":
        comment = body.get("text", "")
        if comment:
            request["instructions"] = request["instructions"] + "\n" + comment
        request["patch_id"] = body.get("id") or body.get("patch_id")
    if convert and task["edit_scope"] == "none":
        request["edit_scope"] = "none"
    return Retry(request, parent)


def _issue_selection(ws, task, old, expected, body, mode):
    if any(key not in ("issue_id", "consent", "web_search", "mode") for key in body) or mode not in (
        task["mode"],
        "language_flow",
    ):
        raise Problem(422, "单项复核沿用原问题的范围和参考材料。")
    web = body.get("web_search", False)
    if type(web) is not bool or (web and (task["provider"] == "demo" or mode in ("polish", "language_flow"))):
        raise Problem(422, "公开文献检索仅适用于真实模型的数学或文献审查。")
    issue = next((i for i in task["issues"] if i["id"] == body["issue_id"]), None)
    if issue is None:
        raise Problem(404, "这项任务中找不到所选问题。")
    if ws.stale(expected):
        raise Problem(409, "稿件已变，请在当前版本重新选择原文审查。")
    selections = [s for s, t in zip(old["selections"], old["targets"]) if t["id"] == issue["target_id"]]
    if len(selections) != 1:
        raise Problem(422, "这条旧意见缺少可核对的选区，请重新选中原文。")
    return issue, selections, web


def previous_suggestions(previous, targets, patch_id):
    """A patch retry stays within the original files and number of targets."""
    prior = [p for p in previous["patches"] if p["id"] == patch_id] if patch_id else []
    if patch_id and not prior:
        raise Problem(404, "未找到需要重新核查的建议。")
    if prior:
        ids = [p["target_id"] for p in prior]
        old = [t for t in previous["targets"] if t["id"] in ids]
        if len(targets) != len(old) or any(t["file_id"] not in {r["file_id"] for r in old} for t in targets):
            raise Problem(409, "请重新选择并预览该建议所在的范围。")

    return prior


def carry_discussion(previous, targets, issue_id):
    """Match frozen ranges by both location and text before remapping the ephemeral IDs."""

    def location(target):
        return (target["file_id"], target["start"], target["end"], target["text"])

    new_targets = {location(t): t["id"] for t in targets}
    remap = {t["id"]: new_targets[location(t)] for t in previous["targets"] if location(t) in new_targets}
    prior_issues, prior_replies, prior_sources = [], [], []
    for issue in previous["issues"]:
        if issue_id is not None and issue["id"] != issue_id:
            continue
        replies = [f for f in previous["feedback"] if f.get("action") == "reply" and f["issue_id"] == issue["id"]]
        if issue_id is None and (not replies or issue["target_id"] not in remap):
            continue
        if issue["target_id"] not in remap or (issue_id is not None and len(new_targets) != 1):
            raise Problem(409, "待复核的问题与此次授权选段不一致。")
        carried_id = issue["id"] if issue_id is not None else f"prior-{len(prior_issues) + 1}"
        prior_issues.append(
            dict(
                issue,
                id=carried_id,
                target_id=remap[issue["target_id"]],
                previous_verdict=issue["verdict"],
                previous_resolution=issue["resolution"],
                kind="question",
                verdict="open",
                resolution="待独立复核",
            )
        )
        if issue.get("kind") in ("note", "optional") and issue.get("headline"):
            prior_issues[-1]["headline"] = "复核这条意见：" + issue["headline"]
        prior_replies.extend(
            dict(f, issue_id=carried_id, included_by=[], source_task_id=previous["id"]) for f in replies
        )
        if issue_id is not None:
            prior_sources = [
                dict(s, target_id=remap[issue["target_id"]])
                for s in previous["sources"]
                if s["target_id"] == issue["target_id"] and s["id"] in issue["evidence_ids"]
            ]
    return prior_issues, prior_replies, prior_sources


def author_feedback(previous, patch_id, issue_id, options):
    feedback = [
        f
        for f in previous["feedback"]
        if f.get("action") != "reply" and issue_id is None and (not patch_id or f.get("patch_id") in (None, patch_id))
    ]
    if options and options.get("text"):
        text = options["text"]
        if not isinstance(text, str) or len(text) > 30000:
            raise Problem(400, "请输入不超过 30000 个字符的重审意见。")
        feedback.append(dict(time=now(), action="regenerate", patch_id=patch_id, text=text))
    return feedback


def citation_focus(issue, replies, sources):
    """Match the named papers against local references before a public lookup."""
    focus = [issue[field] for field in ("reason", "suggestion", "impact", "previous_resolution")]
    focus.extend(f["text"] for f in replies)
    focus.extend(s["title"] for s in sources)
    return "\n".join(focus)
