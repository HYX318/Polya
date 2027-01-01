"""Validate author decisions and mutate one in-memory task before it is saved."""

import re

from polya.core.errors import Problem
from polya.core.storage import now
from polya.editor.state import ACTIVE, event, uid


def add_reply(task, body):
    """Use the client ID to treat a retried submission as the same reply."""
    issue_id = body.get("issue_id")
    if not any(i["id"] == issue_id for i in task["issues"]):
        raise Problem(404, "此任务中找不到要回复的问题。")
    text = body.get("text")
    if not isinstance(text, str) or not text.strip() or len(text) > 50000:
        raise Problem(400, "请输入不超过 50000 个字符的回复。")
    reply_id = body.get("client_id", uid())
    if not isinstance(reply_id, str) or not re.fullmatch(r"[a-zA-Z0-9._-]{1,128}", reply_id):
        raise Problem(400, "回复编号无效，请重新提交。")
    previous = next((f for f in task["feedback"] if f.get("id") == reply_id), None)
    if previous:
        if (previous.get("issue_id"), previous["text"]) != (issue_id, text):
            raise Problem(409, "该回复编号已经用于另一条回复，请刷新。")
        return False
    task["feedback"].append(
        dict(
            id=reply_id,
            issue_id=issue_id,
            action="reply",
            patch_id=None,
            time=now(),
            text=text,
            included_by=[],
        )
    )
    event(task, "author", "recorded", f"作者已回复问题 {issue_id}。")
    return True


def set_verification_gate(task, action):
    state = task.get("verification_gate")
    if task["status"] not in ACTIVE or state not in ("open", "held", "waiting"):
        raise Problem(409, "此轮复核已经开始或结束。回复仍可保存，完成后可单独重审。")
    if action == "hold_verification":
        if state in ("held", "waiting"):
            return False
        task["verification_gate"] = "held"
        summary = "如有待回复的问题，独立复核将等待作者继续。"
    else:
        if state == "open":
            return False
        task["verification_gate"] = "open"
        summary = "作者已允许继续独立复核。"
        if state == "waiting":
            task.update(status="revising" if task["records"].get("verifier") else "running", summary=summary)
    event(task, "author", action, summary)
    return True


def record_patch_feedback(task, body):
    action = body.get("action")
    if "version" in body and body["version"] != task["version"]:
        raise Problem(409, "建议版本已改变。请刷新后再提交反馈。")
    pid = body.get("patch_id", body.get("id"))
    patch = next((p for p in task["patches"] if p["id"] == pid), None)
    text = body.get("text", "")
    if not isinstance(text, str) or len(text) > 50000 or action not in ("edit", "reject", "comment"):
        raise Problem(400, "反馈格式无效。")
    if not patch and (pid or action in ("edit", "reject")):
        raise Problem(404, "未找到该建议。")
    if action == "comment" and not text.strip():
        raise Problem(400, "请输入文字。")
    if action in ("edit", "reject") and patch["status"] == "accepted":
        raise Problem(409, "已接受的修改请通过撤销变更处理。")
    if action == "edit":
        patch.update(after=text, status="edited", verification="人工改文待重新复核。")
    elif action == "reject":
        patch["status"] = "rejected"
    task["feedback"].append(dict(time=now(), action=action, patch_id=pid, text=text))
