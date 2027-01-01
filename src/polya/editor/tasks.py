"""Start, cancel, resume and apply persistent workspace-scoped editor tasks."""

import os
import threading
from copy import deepcopy
from functools import partial

from polya.core.errors import Cancelled, Problem
from polya.core.storage import now
from polya.editor.decisions import (
    has_open_questions,
    presentation_kind,
    validate_report,
)
from polya.editor.feedback import add_reply, record_patch_feedback, set_verification_gate
from polya.editor.prompts import ROLE_NAMES, review_rules, role_prompt
from polya.editor.requests import prepare_review, scoped_options
from polya.editor.retries import author_feedback, carry_discussion, citation_focus, previous_suggestions
from polya.editor.state import ACTIVE, add_usage, event
from polya.editor.store import TaskStore
from polya.editor.workflow import ReviewRun
from polya.providers import openai_api
from polya.providers.codex import capabilities, executable_call
from polya.providers.config import api_settings, configured_provider, review_settings
from polya.review import polish_review, polishing
from polya.review.context import (
    review_groups,
    selected_claims,
)
from polya.review.demo import demo_call
from polya.review.schemas import SCHEMAS


class TaskManager:
    def __init__(self, data, *, invoke=None, concurrency=None):
        self.store = TaskStore(data)
        self.lock = self.store.lock
        self.verification_changed = threading.Condition(self.lock)
        self.tokens = {}
        self.concurrency = min(8, max(1, int(concurrency or os.environ.get("POLYA_CONCURRENCY", "4"))))
        self.limit = threading.BoundedSemaphore(self.concurrency)
        self.invoke = invoke

    def get(self, wid, tid):
        return self.store.get(wid, tid)

    def list(self, wid):
        return self.store.list(wid)

    def get_frozen(self, wid, tid):
        return self.store.get_frozen(wid, tid)

    def get_options(self, wid, tid):
        return self.store.get_options(wid, tid)

    def reconcile(self, wid, tid, ws):
        """Recover a source commit completed just before the process lost its SQLite update."""
        with self.lock:
            task = self.get(wid, tid)
            if not task["patches"] or task["status"] != "completed":
                return task
            frozen_id = self.get_frozen(wid, tid)["id"]
            recorded = {c["id"] for c in task["changes"]}
            changed = False
            for entry in ws.changes():
                if entry["task"] != frozen_id or entry["status"] != "committed" or entry["id"] in recorded:
                    continue
                for p in task["patches"]:
                    if p["id"] in entry["patches"]:
                        p.update(status="accepted", change_id=entry["id"])
                task["changes"].append(dict(id=entry["id"], patch_ids=entry["patches"]))
                changed = True
            if changed:
                self.store.save(task)
            return task

    def _update(self, wid, tid, role, event_status, event_summary, **fields):
        with self.lock:
            task = self.get(wid, tid)
            if task["status"] == "cancelled":
                raise Cancelled()
            task.update(fields)
            event(task, role, event_status, event_summary)
            self.store.save(task)

    def start(
        self, wid, frozen, context, options, *, prior_issues=(), prior_replies=(), prior_sources=(), review_of=None
    ):
        opts = scoped_options(options)
        if frozen.get("wid") != wid:
            raise Problem(403, "选区来自其他工作空间。")
        if frozen["mode"] != opts["mode"] or not frozen["targets"]:
            raise Problem(400, "任务授权和模式不一致，或未选择范围。")
        automatic = opts["mode"] == "polish"
        if automatic and (prior_issues or review_of):
            raise Problem(422, "润色只接收原文，不接收审稿问题。")
        if opts["provider"] != "demo" and self.invoke is None:
            if opts["provider"] != configured_provider():
                raise Problem(409, "该审查服务与 POLYA_PROVIDER 设置不一致。")
            cap = capabilities(opts["provider"])
            if not cap["available"]:
                raise Problem(503, cap["reason"])
        if opts["provider"] == "openai":
            opts["model"], opts["reasoning_effort"] = api_settings()
            if automatic:
                opts["review_model"], opts["review_reasoning_effort"] = review_settings()
        skill = polishing.load_skill() if automatic and opts["provider"] != "demo" else ""
        prepared = prepare_review(
            frozen,
            context,
            opts,
            skill,
            prior_issues=prior_issues,
            prior_replies=prior_replies,
            prior_sources=prior_sources,
            review_of=review_of,
        )
        tid = prepared.task["id"]
        with self.lock:
            self.store.create(prepared.task, prepared.frozen, opts)
            signal = threading.Event()
            self.tokens[tid] = signal
        threading.Thread(
            target=self._run, args=(wid, tid, prepared.context, signal, prepared.range_claims), daemon=True
        ).start()
        return dict(prepared.task, patches=[])

    def cancel(self, wid, tid):
        with self.lock:
            task = self.get(wid, tid)
            if task["status"] in ACTIVE:
                self.tokens[tid].set()
                task.update(status="cancelled", verification_gate="closed", summary="作者已取消任务。")
                event(task, "orchestrator", "cancelled", task["summary"])
                self.store.save(task)
                self.verification_changed.notify_all()
            return task

    def _await_verification(self, wid, tid):
        with self.verification_changed:
            while True:
                current = self.get(wid, tid)
                if current["status"] == "cancelled":
                    raise Cancelled()
                if current.get("verification_gate") not in ("held", "waiting"):
                    return
                if not has_open_questions(current["issues"]):
                    return
                if current["verification_gate"] == "held":
                    current.update(
                        verification_gate="waiting",
                        status="waiting_author",
                        summary="已到独立复核环节，等待作者回复并继续。",
                    )
                    event(current, "verifier", "waiting_author", current["summary"])
                    self.store.save(current)
                self.verification_changed.wait()

    def _role(self, task, role, packet, signal, rules):
        wid, tid = task["wid"], task["id"]
        while not signal.is_set():
            if role == "verifier":
                self._await_verification(wid, tid)
            if not self.limit.acquire(timeout=0.1):
                continue
            try:
                # The author can request a hold while this role is queued for a slot.
                with self.lock:
                    current = self.get(wid, tid)
                    if (
                        role == "verifier"
                        and current.get("verification_gate") in ("held", "waiting")
                        and has_open_questions(current["issues"])
                    ):
                        continue
                    if role in ("editor", "verifier"):
                        items = packet["objections"]
                        available = {issue["id"] for issue in items}
                        replies = [
                            {k: item[k] for k in ("id", "issue_id", "text")}
                            for item in current["feedback"]
                            if item.get("action") == "reply" and item["issue_id"] in available
                        ]
                        discussed = {reply["issue_id"] for reply in replies}
                        objections = [i for i in items if presentation_kind(i) == "question" or i["id"] in discussed]
                        packet = dict(packet, author_replies=replies, objections=objections)
                    fields = {"verification_gate": "dispatched"} if role == "verifier" else {}
                    self._update(wid, tid, role, "running", ROLE_NAMES[role] + "进行中。", **fields)
                return self._invoke_role(task, role, packet, signal, rules)
            finally:
                self.limit.release()
        raise Cancelled()

    def _record_api_usage(self, wid, tid, role, record):
        # A response can incur usage even when the role output fails validation.
        with self.lock:
            current = self.get(wid, tid)
            current["usage_calls"].append(dict(record, role=role, time=now()))
            current["usage"] = add_usage(current["usage"], record["usage"])
            self.store.save(current)

    def _request(self, task, role, packet, signal, prompt, schema=None):
        if self.invoke:
            return self.invoke(role, deepcopy(packet), signal)
        if task["provider"] == "demo":
            return demo_call(role, packet, signal)
        if task["provider"] == "openai":
            prefix = "review_" if role == polish_review.ROLE else ""
            result, _ = openai_api.responses_call(
                role,
                prompt,
                schema if schema is not None else SCHEMAS[role],
                signal,
                model=task[prefix + "model"],
                reasoning_effort=task[prefix + "reasoning_effort"],
                web_search=role == "search",
                on_usage=lambda record: self._record_api_usage(task["wid"], task["id"], role, record),
            )
            return result, None  # Recorded as soon as the API returned it.
        spec = schema if schema is not None else SCHEMAS[role]
        return executable_call(role, prompt, signal, output_schema=spec)

    def _invoke_role(self, task, role, packet, signal, rules):
        wid, tid = task["wid"], task["id"]
        try:
            prompt = role_prompt(task, role, packet, rules)
            result, usage = self._request(task, role, packet, signal, prompt)
            validate_report(task, role, packet, result)
            with self.lock:
                current = self.get(wid, tid)
                records = current["records"]
                records.setdefault(role, []).append(result)
                totals = add_usage(current["usage"], usage)
                reply_ids = {f["id"] for f in packet.get("author_replies", [])}
                adjudicated = [v["id"] for v in result.get("resolutions", [])]
                for item in current["feedback"]:
                    if item.get("id") not in reply_ids:
                        continue
                    if role == "verifier" and adjudicated.count(item["issue_id"]) != 1:
                        continue
                    if role not in item["included_by"]:
                        item["included_by"].append(role)
                self._update(
                    wid,
                    tid,
                    role,
                    "completed",
                    result["summary"],
                    records=records,
                    usage=totals,
                    feedback=current["feedback"],
                )
            return result
        except Cancelled:
            raise
        except Exception as exc:
            with self.lock:
                current = self.get(wid, tid)
                errors = {**current["errors"], role: str(exc)}
                self._update(wid, tid, role, "failed", f"{ROLE_NAMES[role]}未完成。{exc}", errors=errors)
            raise

    def _run(self, wid, tid, context, signal, range_claims):
        try:
            self._execute(wid, tid, context, signal, range_claims)
        except Cancelled:
            pass
        except Exception as exc:
            with self.lock:
                task = self.get(wid, tid)
                if task["status"] != "cancelled":
                    status = "partial" if task["records"] else "failed"
                    task.update(summary=f"任务中断。{exc}", status=status, verification_gate="closed")
                    if task["mode"] == "polish":
                        role = task["events"][-1]["role"]
                        task["errors"][role if role == polish_review.ROLE else "polish"] = str(exc)
                    for patch in task["patches"]:
                        patch["status"] = "blocked"
                    event(task, "orchestrator", status, task["summary"])
                    self.store.save(task)
        finally:
            with self.lock:
                self.tokens.pop(tid, None)

    def _polish(self, task, context, signal):
        wid, tid = task["wid"], task["id"]
        skill = context.pop("_skill", "")

        def request(role, packet, prompt, schema):
            while not signal.is_set():
                if not self.limit.acquire(timeout=0.1):
                    continue
                try:
                    stage = "revising" if "repair" in packet or "retry" in packet else "running"
                    summary = (
                        "正在独立复核改文。"
                        if role == polish_review.ROLE
                        else ("正在修订改文。" if stage == "revising" else "正在润色原文。")
                    )
                    self._update(wid, tid, role, stage, summary, status=stage)
                    result, usage = self._request(task, role, packet, signal, prompt, schema)
                    if usage:
                        with self.lock:
                            current = self.get(wid, tid)
                            current["usage"] = add_usage(current["usage"], usage)
                            self.store.save(current)
                    if signal.is_set():
                        raise Cancelled()
                    return result
                finally:
                    self.limit.release()
            raise Cancelled()

        edits, receipt = polish_review.run(
            task["targets"],
            context,
            task["instructions"],
            skill,
            request,
            retries=task["max_revision_rounds"],
            demo=task["provider"] == "demo",
        )
        patches = [
            dict(
                edit,
                base_revision=task["base_revision"],
                status="ready",
                reason="",
                impact="",
                verification="",
                strength="preserved",
                group="polish" if len(edits) > 1 else None,
                issue_ids=[],
                evidence_ids=[],
            )
            for edit in edits
        ]
        summary = "润色完成。" if edits else "原文没有改动。"
        with self.lock:
            current = self.get(wid, tid)
            if signal.is_set() or current["status"] == "cancelled":
                raise Cancelled()
            current.update(
                status="completed", summary=summary, patches=patches, records={"polish": [{"summary": summary}]}
            )
            if receipt:
                current["polish_review"] = receipt
                current["records"][polish_review.ROLE] = [dict(summary="润色稿通过独立复核。")]
                event(current, polish_review.ROLE, "completed", "润色稿通过独立复核。")
            event(current, "polish", "completed", summary)
            self.store.save(current)

    def _execute(self, wid, tid, context, signal, range_claims):
        opts = self.get_options(wid, tid)
        with self.lock:
            task = self.get(wid, tid)
            mode, targets = task["mode"], task["targets"]
            task["status"] = "running"
            if signal.is_set():
                raise Cancelled()
            event(task, "context", "completed", f"已冻结 {len(targets)} 个独立范围。")
            self.store.save(task)
        if mode == "polish":
            return self._polish(task, context, signal)
        claims = selected_claims(context.get("outline", {}).get("claims", []), targets)
        groups = review_groups(claims)

        style, rules = review_rules(task, context)
        run = ReviewRun(
            task=task,
            options=opts,
            store=self.store,
            invoke=partial(self._role, task, signal=signal, rules=rules),
            update=partial(self._update, wid, tid),
            concurrency=self.concurrency,
            custom_provider=self.invoke is not None,
        )
        packet, errors = run.prepare(context, groups, style, rules)
        usage_search = packet["search"]
        focused = bool(task.get("review_of"))
        upstream = [] if focused or mode == "language_flow" else self._upstream(wid, task, context, range_claims)
        if upstream:
            packet["upstream"] = upstream
        if focused and mode != "language_flow":
            packet["issue_sources"] = task["sources"]
        # A task may select two independent claims. Associate future upstream
        # notices with the target that actually received the objection.
        owners = {
            t["id"]: [
                c["id"]
                for c in claims
                if any(
                    r["file_id"] == t["file_id"] and r["start"] <= t["start"] and t["end"] <= r["end"]
                    for r in c["statement"] + c["proofs"]
                )
            ]
            for t in targets
        }
        search_report = (
            dict(usage_search, sources=packet["public_sources"]) if "public_sources" in packet else usage_search
        )
        self._update(
            wid,
            tid,
            "context",
            "completed",
            "已准备上下文和检索状态。",
            search=search_report,
            upstream=upstream,
            groups=groups,
            claim_ids=[c["id"] for c in claims],
            target_claims=owners,
        )

        run.finish(packet, errors)

    def _upstream(self, wid, task, context, range_claims):
        outline = context.get("outline", {}).get("claims", [])
        refs = {r for claim in selected_claims(outline, task["targets"]) for r in claim.get("refs", [])}
        result = []
        if refs:
            for previous in self.list(wid):
                if (
                    previous["id"] == task["id"]
                    or previous["main_id"] != task["main_id"]
                    or previous["mode"] == "language_flow"
                ):
                    continue
                if refs.intersection(previous.get("claim_ids", [])):
                    owners = previous.get("target_claims")
                    if owners is None:
                        # Older reports can still supply a notice when the same
                        # indexed range or its frozen proof assignment identifies it.
                        owners = {t["id"]: [range_claims.get(t.get("range_id"))] for t in previous["targets"]}
                        if len(previous["claim_ids"]) == 1:
                            for statement in previous.get("reading_claims", []):
                                owners.update({tid: previous["claim_ids"] for tid in statement["target_ids"]})
                    for i in previous["issues"]:
                        if (
                            refs.intersection(owners.get(i["target_id"], []))
                            and presentation_kind(i) == "question"
                            and i["severity"] in ("P0", "P1", "P2")
                        ):
                            result.append(
                                dict(
                                    task_id=previous["id"],
                                    id=i["id"],
                                    reason=i["reason"],
                                    revision=previous["base_revision"],
                                )
                            )
        return result

    def feedback(self, wid, tid, body):
        with self.lock:
            task = self.get(wid, tid)
            action = body.get("action")
            if action == "reply":
                if add_reply(task, body):
                    self.store.save(task)
            elif action in ("hold_verification", "resume_verification"):
                if set_verification_gate(task, action):
                    self.store.save(task)
                    self.verification_changed.notify_all()
            else:
                record_patch_feedback(task, body)
                self.store.save(task)
            return task

    def apply(self, wid, tid, body, ws):
        with self.lock:
            task = self.reconcile(wid, tid, ws)
            if (
                task["status"] != "completed"
                or task["mode"] not in ("joint", "polish", "language_flow")
                or task["edit_scope"] == "none"
            ):
                raise Problem(409, "该任务尚无可接受的复核结果。")
            version = body.get("version")
            if type(version) is not int or version != task["version"]:
                raise Problem(409, "建议版本已改变。请刷新并重新预览。")
            ids = body.get("patch_ids", body.get("ids"))
            if (
                not isinstance(ids, list)
                or not ids
                or not all(isinstance(i, str) for i in ids)
                or len(set(ids)) != len(ids)
            ):
                raise Problem(400, "请指定互不重复的建议。")
            patches = [p for p in task["patches"] if p["id"] in ids]
            if len(patches) != len(ids):
                raise Problem(400, "建议不属于该任务。")
            if (
                task["mode"] == "polish"
                and task["provider"] != "demo"
                and not polish_review.approved(task.get("polish_review"), patches)
            ):
                raise Problem(409, "这版改文没有对应的完整复核记录，请重新润色。")
            for p in patches:
                decision = p["status"] == "decision" and body.get("confirm_strength") is True and len(patches) == 1
                if not decision and p["status"] != "ready":
                    raise Problem(409, "该建议需要单独确认、重新复核或已经处理。")
                if p["group"] and any(q["group"] == p["group"] and q["id"] not in ids for q in task["patches"]):
                    raise Problem(409, "此组建议须一并接受。")
            frozen = self.get_frozen(wid, tid)
            change = ws.apply(frozen, patches)
            for p in patches:
                p.update(status="accepted", change_id=change["id"])
            task["changes"].append(change)
            self.store.save(task)
            return dict(id=change["id"], task=task, change=change)

    def retry(self, wid, tid, frozen, context, options=None, patch_id=None, issue_id=None):
        # Snapshot replies and register the child together so duplicate clicks
        # cannot dispatch two concurrent calls for the same conversation.
        with self.lock:
            return self._retry(wid, tid, frozen, context, options, patch_id, issue_id)

    def _retry(self, wid, tid, frozen, context, options, patch_id, issue_id):
        previous = self.get(wid, tid)
        if previous["status"] in ACTIVE:
            raise Problem(409, "请先取消正在执行的任务。")
        settings = self.get_options(wid, tid)
        settings.update(options or {})
        if issue_id is not None and patch_id is not None:
            raise Problem(400, "请选择一项问题或一项建议。")
        if issue_id is not None and not any(i["id"] == issue_id for i in previous["issues"]):
            raise Problem(404, "此任务中找不到要复核的问题。")
        if previous["edit_scope"] == "none":
            frozen = dict(frozen, edit_scope="none")
        prior = previous_suggestions(previous, frozen["targets"], patch_id)
        prior_issues, prior_replies, prior_sources = carry_discussion(previous, frozen["targets"], issue_id)
        review_of = None
        if issue_id is not None:
            review_of = dict(task_id=tid, issue_id=issue_id)
            reply_ids = [f["id"] for f in prior_replies]
            web = (options or {}).get("web_search", False)
            for child_id in self.tokens:
                child = self.store.report(wid, child_id)
                if child is None:
                    continue
                if (
                    child["status"] in ACTIVE
                    and child.get("review_of") == review_of
                    and child["web_search"] == web
                    and [f["id"] for f in child["feedback"] if f.get("source_task_id") == tid] == reply_ids
                ):
                    return self.get(wid, child_id)
            frozen = dict(frozen, edit_scope="none", review_scope="selected")
            settings.update(mode=frozen["mode"], web_search=web, max_revision_rounds=0)
        feedback = author_feedback(previous, patch_id, issue_id, options)
        context = dict(context, previous_suggestions=prior, author_feedback=feedback)
        if issue_id is not None and web:
            context["citation_focus"] = citation_focus(prior_issues[0], prior_replies, prior_sources)
        return self.start(
            wid,
            frozen,
            context,
            settings,
            prior_issues=prior_issues,
            prior_replies=prior_replies,
            prior_sources=prior_sources,
            review_of=review_of,
        )
