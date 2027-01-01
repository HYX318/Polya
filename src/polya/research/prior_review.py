"""Independent prior-work review and bounded recovery of missing references."""

from polya.core.errors import Problem, must
from polya.research import (
    background,
    demand,
    graph,
    literature,
    lookup,
    prior_recovery,
    prior_search,
    provenance,
    sources,
)

MAX_LOOKUPS = 3


def _history(state, claim):
    return [
        r
        for r in state.get("prior_lookups", [])
        if not r.get("archived") and r["claim"] == claim["id"] and r["proof"] == claim["receipt"]["digest"]
    ]


def recover(store, revision, state):
    if not provenance.awaiting_source(state):
        return False
    claim = provenance.pending(state)
    history = _history(state, claim) if claim else []
    return len(history) == MAX_LOOKUPS and prior_recovery.recover(store, revision, state, history)


def _finish(job):
    s = job.state
    if provenance.pending(s):
        return
    provenance.plan(s)
    if s["goal_status"] == "refuted":
        outside = [r["id"] for r in s["open"] if r["cause"] == "outside_counterexample"]
        remainder = "反例未涉及 " + "、".join(outside) + "，这些情形仍待判定。" if outside else ""
        job.stop("refuted", "存在经独立复核的候选反例，仅限所核实的范围。" + remainder + "请核验假设和推导。")
    else:
        s["stage"] = "write"


def review(job):
    s = job.state
    if s["goal_status"] == "refuted":
        graph.verify_refutation(s)
    else:
        graph.verify_claims(s)
    for doc in s["sources"].values():
        if doc["required"] and not sources.readable(doc):
            job.stop("need_source", sources.require_access(doc))
            return
    if job.config["public_queries"]:
        previous = s.get("scope")
        ready = literature.public_search(job)
        if previous != s["scope"]:
            provenance.reopen(s)
        if not ready:
            return
    c = provenance.pending(s)
    if c is None:
        return _finish(job)
    key = c["id"]
    history = _history(s, c)
    remaining = max(0, MAX_LOOKUPS - len(history))
    extra = {} if remaining else prior_recovery.options(job.store, s, history)
    latest = {r["source"]: r["status"] for r in history}
    ids = set(graph.evidence_ids([c]))
    ids.update(
        k for r in history if r["status"] == "verified" for k in r["ids"] if s["evidence"][k]["status"] == "verified"
    )
    scope, leads = prior_search.collect(job.store, s, c, ids)
    context = background.collect(job.store, s)
    for r in scope["entries"]:
        r["background"] = [p for part in context if part["source"] == r["id"] for p in part["pages"]]
    comparison_ids = [r["id"] for r in scope["entries"]]
    # No earlier assessments, author strategy, reviewer notes or filenames travel to this reader.
    packet = dict(
        problem=job.problem(),
        claim=dict(
            id=key,
            statement=c["statement"],
            form=c["candidate"]["outcome"],
            derivation=c["candidate"]["derivation"],
            uses=c["uses"],
        ),
        dependencies={k: s["claims"][k]["statement"] for k in c["depends_on"]},
        notation=s["notation"],
        originals=literature.raw(job, sorted(ids), comparison=True),
        allowed_credits={k: provenance.credit_kinds(s["evidence"][k], c) for k in sorted(ids)},
        joint_definitions=provenance.joint_definitions(s, sorted(ids)),
        background_only=context,
        search=leads,
        public_searches=scope["public"],
        compare_ids=comparison_ids,
        lookups=[
            dict(source=r["source"], query=r["query"], status=r["status"], pages=list(r.get("windows", {})))
            for r in history
        ],
        lookups_left=remaining,
        continuation_pages={source: list(pages) for source, pages in extra.items() if source in comparison_ids},
    )
    audit = job.ask("prior_review", key, packet)
    record = dict(
        claim=key,
        revision=job.rev,
        call=job.gateway.completed["prior_review", key],
        audit=audit,
        scope=scope,
        evidence=sorted(ids),
        definition_check=True,
        unresolved=[k for k, status in latest.items() if status != "verified"],
    )
    s.setdefault("prior_reviews", []).append(record)
    if audit["decision"] == "lookup":
        return _request(job, c, record, history, extra)
    if audit["decision"] == "need_source":
        job.stop("need_source", f"{key} 的结果或证明思路需要补查。" + audit["reason"])
        return
    try:
        provenance.check(s, c, record)
    except Problem as exc:
        record["blocked"] = str(exc)
        job.stop("need_source", f"{key} 文献溯源未通过。{exc}")
        return
    c["prior"] = dict(call=record["call"], binding=provenance.binding(s, c, record))
    _finish(job)


def _request(job, claim, record, history, extra):
    s = job.state
    audit = record["audit"]
    key, query = audit["source"], audit["query"].strip()
    if key not in {r["id"] for r in record["scope"]["entries"]}:
        record["blocked"] = "所需原文不在本次获授权的参考资料中。"
        job.stop("need_source", record["blocked"] + audit["reason"])
        return
    must(query and query.isprintable() and len(query) <= lookup.MAX_QUERY, "请指定明确的原文定位词。")
    previous = extra.get(key, {}).get(query)
    if (len(history) >= MAX_LOOKUPS and not previous) or any(
        r["source"] == key and r["query"].casefold() == query.casefold() for r in history
    ):
        record["blocked"] = f"{claim['id']} 的补查重复或已达上限。请在独立审稿中核对已读页和证据用途。"
        job.stop("need_source", record["blocked"] + audit["reason"])
        return
    row = dict(
        claim=claim["id"],
        call=record["call"],
        proof=claim["receipt"]["digest"],
        source=key,
        query=query,
        reason=audit["reason"],
        status="pending",
        ids=[],
    )
    if previous:
        row.update(
            followup_of=previous["call"], windows=prior_recovery.windows(job.store, s["sources"][key], previous, query)
        )
    s.setdefault("prior_lookups", []).append(row)
    s["stage"] = "prior_lookup"


def _request_source(job):
    s = job.state
    c = provenance.pending(s)
    lookups = s.get("prior_lookups", [])
    must(
        c and lookups and lookups[-1]["claim"] == c["id"] and lookups[-1]["proof"] == c["receipt"]["digest"],
        "缺少本次证明的溯源查找记录。",
        409,
    )
    row = lookups[-1]
    doc = s["sources"].get(row["source"])
    must(
        doc and doc["allow_api"] and sources.purpose(doc, s["brief"]) == "reference",
        "原件缺少授权或仅可用于确认模型。",
        409,
    )
    return row, doc


def _reuse_pair(state, pages, row, block):
    """A second label for the same question must not turn the continuation into a new item."""
    for old in reversed(_history(state, state["claims"][row["claim"]])[:-1]):
        windows = old.get("windows", {})
        if (
            old["source"] != row["source"]
            or old["reason"] != row["reason"]
            or old["status"] not in {"verified", "unverified"}
            or len(windows) != 2
        ):
            continue
        previous = lookup.slices(pages, windows)
        if lookup.adjacent(pages, previous) and (block == previous or lookup.page_key(row["query"]) in previous):
            row.update(windows=windows, ids=old["ids"], status=old["status"], reused_from=old["call"])
            state["stage"] = "prior_review"
            return True
    return False


def locate(job):
    s = job.state
    row, doc = _request_source(job)
    must(row["status"] == "pending", "查找已处理。", 409)
    if "followup_of" in row:
        must(sources.readable(doc), "续读仅限已授权的本机原文。", 409)
    if not sources.readable(doc):
        tools = job.config["tools"]
        if doc["origin"] == "arxiv" and tools["download_arxiv"] and tools["share_arxiv"] and not doc["files"]:
            literature.retrieve(job, [doc["id"]])
            return
        row["status"] = "unavailable"
        job.stop("need_source", sources.require_access(doc))
        return
    pages = sources.pages_for(job.store, doc)
    if "followup_of" in row:
        block = lookup.slices(pages, row["windows"])
        must(lookup.adjacent(pages, block) and row["query"] in block, "续读原文已改变。", 409)
    else:
        block = lookup.comparison(pages, row["query"])
        if _reuse_pair(s, pages, row, block):
            return
    if not block:
        row["status"] = "missing"
        s["stage"] = "prior_review"
        return
    row["windows"] = demand.read_windows(pages, block)
    row["ids"] = demand.read_citation(job, doc, pages, block, row, comparison=True)
    queue = [
        k
        for k in row["ids"]
        if s["evidence"][k]["status"] == "unverified"
        and s["evidence"][k]["relation"] in {"direct", "bridge", "method", "related"}
    ]
    if queue:
        row["status"] = "checking"
        s.update(stage="prior_source_review", prior_queue=queue)
    else:
        _return_to_reader(s, row)


def _return_to_reader(state, row):
    items = [state["evidence"][k] for k in row["ids"]]
    verified = {item["page"] for item in items if item["status"] == "verified"}
    if row.get("definition_pages") or any(e.get("review", {}).get("definition") == "continued" for e in items):
        complete = len(row["windows"]) == 2 and set(provenance.definition_pages(state, row["ids"])) == set(
            row["windows"]
        )
    elif "followup_of" in row:
        complete = row["query"] in verified
    else:
        complete = bool(verified)
    row["status"] = "verified" if complete else "unverified"
    state.pop("prior_queue", None)
    state["stage"] = "prior_review"


def verify_source(job):
    s = job.state
    row, doc = _request_source(job)
    queue = s["prior_queue"]
    must(
        row["status"] == "checking"
        and queue
        and queue[0] in row["ids"]
        and s["evidence"][queue[0]]["source"] == doc["id"],
        "待核查引文与本次溯源不符。",
        409,
    )
    literature.source_review(job, [queue[0]], comparison=s["claims"][row["claim"]])
    queue.pop(0)
    if not queue:
        _return_to_reader(s, row)
