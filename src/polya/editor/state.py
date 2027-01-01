"""Shared task states and event history."""

from hashlib import sha256
from uuid import uuid4

from polya.core.storage import now

ACTIVE = {"queued", "running", "revising", "waiting_author"}


def uid():
    return uuid4().hex


def digest(text):
    return sha256(text.encode()).hexdigest()


def event(t, role, status, summary):
    t["events"].append(
        dict(
            task_id=t["id"], seq=len(t["events"]) + 1, role=role, phase=role, status=status, summary=summary, time=now()
        )
    )


def add_usage(totals, usage):
    if not usage:
        return totals
    totals = dict(totals or {})
    for key, count in usage.items():
        if type(count) is int and count >= 0:
            totals[key] = totals.get(key, 0) + count
    return totals


def queued_task(frozen, opts, prior_issues, prior_replies, prior_sources):
    """The persistent report never contains the full private prompt or the loaded writing skill."""
    return dict(
        id=uid(),
        wid=frozen["wid"],
        main_id=frozen["main_id"],
        mode=opts["mode"],
        edit_scope=frozen.get("edit_scope", "selected_ranges"),
        review_scope=frozen["review_scope"],
        revision=frozen["revision"],
        base_revision=frozen["revision"],
        provider=opts["provider"],
        version=1,
        web_search=opts["web_search"],
        max_revision_rounds=opts["max_revision_rounds"],
        instructions=opts["instructions"],
        status="queued",
        summary="任务已排队。",
        created=now(),
        events=[],
        issues=list(prior_issues),
        sources=list(prior_sources),
        records={},
        changes=[],
        feedback=list(prior_replies),
        verification_gate="closed" if opts["mode"] == "polish" else "open",
        targets=frozen["targets"],
        stale=False,
        usage=None,
        errors={},
        search={"status": "queued" if opts["web_search"] else "disabled", "queries": []},
    )
