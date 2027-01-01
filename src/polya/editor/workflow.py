"""Public lookups, independent review roles, synthesis and verification."""

import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from typing import Callable

from polya.core.errors import Cancelled
from polya.core.storage import now
from polya.editor.decisions import apply_verdicts, candidate_patches, role_issues
from polya.editor.prompts import COMMON, FIRST, ROLE_NAMES, SEARCH
from polya.editor.state import digest
from polya.editor.store import TaskStore
from polya.providers.codex import capabilities
from polya.review.context import (
    prose_targets,
)
from polya.review.evidence import clean_sources, unverified_citations
from polya.review.schemas import SCHEMAS


@dataclass
class ReviewRun:
    """A single review of a frozen request, with an isolated model call and event sink."""

    task: dict
    options: dict
    store: TaskStore
    invoke: Callable
    update: Callable
    concurrency: int
    custom_provider: bool

    def prepare(self, context, groups, style, rules):
        task, opts = self.task, self.options
        wid, mode, targets = task["wid"], task["mode"], task["targets"]
        preferences = context.get("preferences")
        terms = context.pop("public_terms", [])
        citations = context.pop("public_citations", [])
        # Preferences supplied by the app include the author's editable style. CLI defaults
        # are used when the caller does not supply a preference set.
        packet = dict(
            groups=groups,
            mode=mode,
            review_scope=task["review_scope"],
            edit_scope=task["edit_scope"],
            targets=prose_targets(targets) if mode == "language_flow" else targets,
            instructions=opts["instructions"],
            context=context,
            preferences=style if preferences is None else preferences,
        )
        usage_search = {"status": "disabled", "queries": []}
        errors = {}
        if opts["web_search"]:
            public_request = {"public_terms": terms}
            if citations:
                public_request["public_citations"] = citations
                usage_search["citations"] = citations
            if task["provider"] == "demo":
                usage_search.update(status="unavailable", reason="离线演示未调用在线检索。")
            elif not terms and not citations:
                usage_search.update(status="unavailable", reason="所选原文及对应证明中未提取到公开书目或通用检索词。")
            elif not (self.custom_provider or capabilities(task["provider"])["search"]):
                usage_search.update(status="unavailable", reason="当前模型服务未提供公开检索工具。")
            else:
                try:
                    scope = [(t["path"], t["start"], t["end"], digest(t["text"])) for t in targets]
                    rule_hash = digest(
                        SEARCH
                        + COMMON
                        + style
                        + str(preferences)
                        + json.dumps(rules, sort_keys=True)
                        + json.dumps(SCHEMAS["search"], sort_keys=True)
                    )
                    cache_key = digest(
                        json.dumps(
                            [
                                task["base_revision"],
                                scope,
                                public_request,
                                mode,
                                rule_hash,
                                opts,
                                capabilities(task["provider"])["version"],
                                now()[:10],
                            ],
                            sort_keys=True,
                        )
                    )

                    lookup = self.store.lookup(wid, cache_key)
                    if lookup is not None:
                        self.update("search", "reused", "复用相同版本、规则与范围的本日公开检索。")
                    else:
                        lookup = self.invoke("search", public_request)
                        if (
                            lookup["search"] == "searched"
                            and lookup["queries"]
                            and not unverified_citations(citations, lookup["sources"])
                        ):
                            self.store.cache_lookup(wid, cache_key, lookup)
                    usage_search.update(status=lookup["search"], queries=lookup["queries"], summary=lookup["summary"])
                    if usage_search["status"] == "searched" and not lookup["queries"]:
                        usage_search["status"] = "partial"
                    packet["public_sources"] = clean_sources(lookup, queries=lookup["queries"], from_search=True)
                except Cancelled:
                    raise
                except Exception as exc:
                    errors["search"] = str(exc)
                    usage_search.update(status="unavailable", reason=str(exc))
            if citations:
                missing = unverified_citations(citations, packet.get("public_sources", []))
                if missing:
                    usage_search["unverified"] = missing
                    if usage_search["status"] == "searched":
                        usage_search["status"] = "partial"
        packet["search"] = usage_search

        return packet, errors

    def collect(self, packet, errors):
        task = self.task
        targets, context, mode = task["targets"], packet["context"], task["mode"]
        focused = bool(task.get("review_of"))
        records, issues, sources, dependencies = {}, list(task["issues"]), list(task["sources"]), []
        with ThreadPoolExecutor(max_workers=self.concurrency) as pool:
            futures = {pool.submit(self.invoke, role, packet): role for role in (() if focused else FIRST[mode])}
            for future in as_completed(futures):
                role = futures[future]
                try:
                    result = future.result()
                except Cancelled:
                    raise
                except Exception as exc:
                    errors[role] = str(exc)
                    continue
                records[role] = result
                issues.extend(role_issues(role, result))
                sources.extend(result.get("sources", []))
                if role == "architect":
                    target_ids = {t["id"] for t in targets}
                    claim_ids = {c["id"] for c in context.get("outline", {}).get("claims", [])}
                    dependencies = [
                        dict(dep, origin="agent", role=role)
                        for dep in result["dependencies"]
                        if dep["target_id"] in target_ids and dep["claim_id"] in claim_ids
                    ]
                self.update(
                    role, "recorded", "已保存角色意见。", issues=issues, sources=sources, dependencies=dependencies
                )
        if not records and not focused:
            raise RuntimeError("；".join(f"{ROLE_NAMES[k]}：{v}" for k, v in errors.items()))

        return records, issues, sources

    def finish(self, packet, errors):
        task, opts = self.task, self.options
        mode, targets = task["mode"], task["targets"]
        focused = bool(task.get("review_of"))
        records, issues, sources = self.collect(packet, errors)
        # Even when one independent reviewer failed, preserve the remaining evidence and
        # allow a read-only synthesis. Partial results cannot authorize any write.
        last = records.get("writing", {})
        check = {}
        candidates = []
        for round_no in range(1 + (opts["max_revision_rounds"] if mode == "joint" and not focused else 0)):
            if mode == "joint" and not focused:
                editor_packet = dict(
                    packet,
                    independent_reports=records,
                    objections=issues,
                    previous_verification=check,
                    previous_candidates=candidates,
                    previous_draft=last if check else {},
                    missing_roles=list(errors),
                )
                last = self.invoke("editor", editor_packet)
                new_issues = role_issues(f"editor-{round_no + 1}", last)
                if new_issues:
                    issues.extend(new_issues)
                    self.update("editor", "recorded", "已保存统稿提出的问题。", issues=issues)
            candidates = (
                candidate_patches(last, targets, task)
                if mode in ("language_flow", "joint") and task["edit_scope"] != "none"
                else []
            )
            check = self.invoke(
                "verifier",
                dict(
                    packet,
                    independent_reports=records,
                    synthesis=last,
                    objections=issues,
                    candidates=candidates,
                    missing_roles=list(errors),
                ),
            )
            if check["decision"] != "revise" or round_no == opts["max_revision_rounds"] or mode != "joint" or focused:
                break

            self.update(
                "editor",
                "revising",
                "独立复核要求修订，开始最后一次修订。",
                status="revising",
                verification_gate="open",
            )
        decision = apply_verdicts(
            check, issues, candidates, mode=mode, targets=targets, sources=sources, errors=errors, focused=focused
        )
        summary = last.get("summary") or records.get("literature", {}).get("summary") or check["summary"]
        if errors:
            summary += " 缺少核查：" + "、".join(ROLE_NAMES[k] for k in errors) + "。"

        status = "partial" if errors else "completed"
        self.update(
            "orchestrator",
            status,
            summary,
            status=status,
            verification_gate="closed",
            summary=summary,
            patches=candidates,
            sources=sources,
            issues=issues,
            errors=errors,
            decision=decision,
        )
