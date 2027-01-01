"""A dependency scheduler for mathematical candidates and fresh referee requests."""

from concurrent.futures import ThreadPoolExecutor

from polya.core.errors import Problem, must
from polya.core.storage import digest
from polya.research import contracts, demand, graph, literature, sources
from polya.research.settings import require_model


def check_request(result):
    if result["decision"] != "lookup":
        must(
            result["intent"] == "none"
            and not result["query"].strip()
            and (result["decision"] == "need_source" or not result["requests"]),
            "请区分查找请求与研究决策。",
        )


def need_source(job, result):
    docs, ids = job.state["sources"], result["requests"]
    if demand.focused(job) and (not ids or not set(ids) <= docs.keys()):
        job.stop("need_source", result["reason"] + "\n请核对所需资料是否已登记且获得授权。")
        return
    must(ids and set(ids) <= docs.keys(), "所需来源未登记。")
    missing = [sources.require_access(docs[k]) for k in ids if not sources.readable(docs[k])]
    must(missing or not demand.focused(job), "原件已获授权，指定具体定位词用 lookup 查找。")
    job.stop("need_source", "\n".join([result["reason"], *missing]))


def explore(job):
    s = job.state
    if demand.focused(job):
        result = job.ask(
            "explore",
            "problem",
            demand.exploration_packet(job),
            contracts.FOCUS_RULES,
            schema=contracts.FOCUSED_EXPLORATION,
        )
        check_request(result)
        if result["decision"] in {"plan", "lookup"}:
            require_model(s["brief"], result["question"])
    else:
        result = job.ask(
            "explore",
            "problem",
            dict(
                problem=job.problem(),
                verified_evidence=literature.verified(s),
                catalogue=[
                    sources.metadata(doc)
                    for doc in s["sources"].values()
                    if doc["allow_api"] and doc.get("purpose") != "model"
                ],
                search_limits=[r["summary"] for r in s["literature"]],
                previous_failures=s["failures"][-12:],
            ),
        )
    graph.indexed(result["routes"], "路线")
    s["exploration"] = result
    s["routes"] = result["routes"]
    for route in s["routes"]:
        if route["status"] == "failed":
            s["failures"].append(dict(stage="explore", reason=route["obstacle"], route=route["approach"]))
    if result["decision"] == "lookup":
        blocked = demand.request(job, result)
        if blocked:
            job.stop(*blocked)
    elif result["decision"] == "need_source":
        need_source(job, result)
    elif result["decision"] != "plan":
        job.stop(result["decision"], result["reason"])
    elif not any(r["status"] == "viable" for r in s["routes"]):
        job.stop("open", result["reason"])
    else:
        s["stage"] = "plan"


def reconsider(job, result, reason):
    """Return a planning obstacle to exploration without retrying the identical dead end."""
    state = job.state
    key = digest([result["route"], " ".join(reason.casefold().split()), len(state.get("inquiries", []))])
    if any(row.get("planning_gap") == key for row in state["failures"]):
        job.stop("open", "规划重复遇到相同障碍，已保留未决问题。\n" + reason)
        return
    state["failures"].append(
        dict(
            stage="plan",
            route=result["route"],
            reason=reason,
            planning_gap=key,
            plan_call=job.gateway.completed["plan", "graph"],
        )
    )
    job.retry("plan.rethink", "explore", reason)


def plan(job):
    s = job.state
    focused = demand.focused(job)
    packet = dict(problem=job.problem(), exploration=s["exploration"])
    if focused:
        packet.update(demand.navigation(s))
        packet["evidence"], packet["leads"] = demand.selection(s)
        result = job.ask("plan", "graph", packet, contracts.PLAN_RULES, schema=contracts.FOCUSED_PLAN)
        check_request(result)
        decision = result["decision"]
        if decision != "prove":
            must(not result["claims"] and not result["notation"], "只有进入证明的计划可以提交命题和记号。")
        if decision == "lookup":
            blocked = demand.request(job, result)
            if blocked:
                reconsider(job, result, blocked[1])
            return
        if decision == "need_source":
            need_source(job, result)
            return
        if decision in {"open", "rethink"} and any(r["status"] == "viable" for r in s["routes"]):
            reconsider(job, result, result["reason"])
            return
    else:
        packet["evidence"] = literature.verified(s)
        packet["previous_failures"] = s["failures"][-8:]
        result = job.ask("plan", "graph", packet)
    if result["decision"] != "prove":
        job.stop(result["decision"], result["reason"])
        return
    if focused and demand.nominate(job, result, packet["evidence"], packet["leads"]):
        return
    install(job, result)


def source_review(job):
    s = job.state
    if "pending_plan" not in s:
        must(not demand.focused(job), "按需核查缺少证明计划，已暂停。", 409)
        return literature.source_review(job)
    plan = s["pending_plan"]
    job.store.check_call(plan["call"], "plan", "graph", plan["result"])
    queue = s["review_queue"]
    verified, leads = demand.selection(s)
    nominated = {u["id"] for c in plan["result"]["claims"] for u in c["uses"]}
    must(
        queue and set(queue) == nominated - {e["id"] for e in verified} and set(queue) <= {e["id"] for e in leads},
        "待核查依据与原计划不一致。",
        409,
    )
    key = queue[0]
    literature.source_review(job, [key])
    entry = s["evidence"][key]
    if entry["status"] != "verified":
        reason = entry.get("reason") or entry.get("review", {}).get("reason", "没有独立核查通过的依据。")
        message = f"{key} 未获核查通过，不能用于证明。{reason}"
        s["failures"].append(dict(stage=job.stage, reason=message, plan_call=plan["call"]))
        del s["pending_plan"], s["review_queue"]
        job.retry("citation", "explore", message)
        return
    queue.pop(0)
    if not queue:
        del s["pending_plan"], s["review_queue"]
        install(job, plan["result"])


def install(job, result):
    s = job.state
    graph.plan(s, result)
    selected = next(r["approach"] for r in s["routes"] if r["id"] == s["route"])
    route_key = digest(
        [" ".join(selected.casefold().split()), sorted(" ".join(c["statement"].split()) for c in s["claims"].values())]
    )
    if route_key in s.get("abandoned", []):
        job.stop("open", "相同的证明路线和命题已失败，停止重复尝试。")
    s["route_key"] = route_key


def statement(c):
    return {key: c[key] for key in ("id", "kind", "statement", "inputs", "cases", "depends_on", "uses")}


def candidate(c):
    return dict(
        statement(c),
        derivation=c["candidate"]["derivation"],
        source_map=c["candidate"]["source_map"],
        form=c["candidate"]["outcome"],
    )


def proof_key(s, c):
    """A new vote on a rejected argument is not a repair."""
    rows = [*dependencies(s, c), candidate(c)]
    problem = {k: v for k, v in s["brief"].items() if k not in {"preferences", "applied"}}
    originals = sorted(
        (s["evidence"][key]["original_sha256"], s["evidence"][key]["quote"]) for key in graph.evidence_ids(rows)
    )
    return digest(
        [problem, originals, [[row["id"], row["statement"], " ".join(row["derivation"].split())] for row in rows]]
    )


def dependencies(s, c):
    ancestors = graph.ancestors(s["claims"], c["depends_on"])
    return [candidate(s["claims"][k]) for k in graph.order(s["claims"]) if k in ancestors]


def premises(job, c):
    s = job.state
    ids = graph.ancestors(s["claims"], [c["id"]])
    inputs = {name for k in ids for name in s["claims"][k]["inputs"]}
    if c["kind"] == "target":
        # In particular, a candidate counterexample has to satisfy every
        # original hypothesis, including one the planner omitted by mistake.
        inputs.update(graph.assumptions(s["brief"]))
    return job.problem(inputs), {k: v for k, v in s["notation"].items() if k in inputs}


def feedback(s, ids):
    return [entry for entry in s["failures"] if any(k in entry.get("affected", []) for k in ids)][-4:]


def prove(job):
    s, claims = job.state, job.state["claims"]
    if any(c["status"] == "candidate" for c in claims.values()):
        s["stage"] = "referee"
        return
    if all(c["status"] == "reviewed" for c in claims.values()):
        graph.verify_claims(s)
        s["stage"] = "prior_review"
        return
    ready = [
        c
        for k, c in sorted(claims.items())
        if c["status"] in {"pending", "gap"} and all(claims[d]["status"] == "reviewed" for d in c["depends_on"])
    ]
    must(ready, "没有可执行的证明任务，存在未决依赖。")
    # When concurrency is reduced after an interrupted batch, consume every
    # already returned sibling before moving to a different checkpoint.
    completed = {
        r[0]
        for r in job.store.db.execute(
            "SELECT subject FROM calls WHERE revision=? AND role='prove' AND status='ok'", (job.rev,)
        )
    }
    workers = job.config["concurrency"]
    batch = [c for c in ready if c["id"] in completed]
    batch += [c for c in ready if c["id"] not in completed][: max(0, workers - len(batch))]

    def construct(c):
        graph.verify_claims(s, c["depends_on"])
        ids = graph.evidence_ids([c])
        route = next(r for r in s["routes"] if r["id"] == s["route"])
        problem, notation = premises(job, c)
        return job.ask(
            "prove",
            c["id"],
            dict(
                problem=problem,
                notation=notation,
                claim=statement(c),
                dependencies=dependencies(s, c),
                route=route,
                evidence=literature.verified(s, ids),
                originals=literature.raw(job, ids),
                revisions=feedback(s, [c["id"]]),
            ),
        )

    # Each successful answer is journalled before joining the batch. The same
    # revision can replay it after a network error without a second charge.
    if len(batch) == 1:
        results = [construct(batch[0])]
    else:
        with ThreadPoolExecutor(max_workers=min(workers, len(batch))) as pool:
            results = list(pool.map(construct, batch))
    for c, result in zip(batch, results):
        outcome = result["outcome"]
        if outcome in {"proof", "counterexample"}:
            try:
                graph.candidate(s, c, result)
            except Problem as exc:
                if exc.status not in {400, 422}:
                    raise
                # A malformed sibling does not discard already paid-for
                # independent candidates. Return this feedback only to its author.
                fail(job, [c["id"]], dict(issue=str(exc), proposal=result), "gap")
                if s["stage"] != "prove":
                    return
                continue
            c["proposal_call"] = job.gateway.completed["prove", c["id"]]
            fingerprint = proof_key(s, c)
            if fingerprint in s.get("rejected_proofs", []):
                fail(job, [c["id"]], dict(issue="重复了被退回的推导，须更换路线。"), "rethink")
                return
            continue
        must(result["issue"].strip(), "缺口或目标调整须说明具体原因。")
        fail(job, [c["id"]], result, outcome)
        if s["stage"] != "prove":
            return
    if any(c["status"] == "candidate" for c in batch):
        s["stage"] = "referee"


def fail(job, roots, details, action):
    s = job.state
    previous = {k: candidate(s["claims"][k]) for k in roots if "candidate" in s["claims"][k]}
    rejected = {k: proof_key(s, s["claims"][k]) for k in previous} if job.stage == "referee" else {}
    if rejected:
        s.setdefault("rejected_proofs", []).extend(rejected.values())
    manuscript = s.get("paper")
    affected = graph.invalidate(s, roots, gap=True)
    issues = [row["reason"] for row in details.get("findings", []) if row["kind"] in graph.CRITICAL]
    reason = details.get("issue") or "；".join(issues) or "需重新核查。"
    s["failures"].append(
        dict(
            stage=job.stage,
            affected=affected,
            reason=reason,
            route=s.get("route"),
            details=details,
            previous=previous,
            rejected=rejected,
        )
    )
    if manuscript:
        s.setdefault("rejected_papers", []).append(manuscript["digest"])
        s["paper_feedback"] = dict(findings=details["findings"], problem=reason)
    if action == "need_source" and demand.focused(job):
        job.retry("explore", "explore", reason)
    elif action in {"need_source", "change_goal"}:
        job.stop(action, reason)
    elif action == "rethink":
        s.setdefault("abandoned", []).append(s["route_key"])
        job.retry("explore", "explore", reason)
    else:
        for key in roots:
            if not job.retry("proof." + key, "prove", reason):
                return


def check_audit(job, record, ids, evidence_ids, cases, *, counterexample=False):
    """Inconsistent verdicts with substantive objections require a repair, never another vote."""
    s, audit = job.state, record["audit"]
    s["reviews"].append(record)
    roots = {r["id"] for r in audit["findings"] if r["kind"] in graph.CRITICAL and r["id"] in ids}
    action = audit["decision"]
    lemma = job.stage == "referee" and s["claims"][record["id"]]["kind"] == "lemma"
    if not graph.covers_model(s, audit, lemma=lemma):
        reason = "独立审稿未确认作者指定的主模型和适用范围。" + audit.get("model_check", {}).get("basis", "")
        record["blocked"] = reason
        roots.add(record["id"] if job.stage == "referee" else s["target"])
        fail(job, sorted(roots), dict(audit, issue=reason), "revise" if action == "clear" else action)
        return False
    try:
        if graph.verify_review(audit, ids, evidence_ids, cases, counterexample=counterexample):
            return True
        details = audit
    except Problem as exc:
        disputed = (
            action != "clear"
            or "issue" in audit["checks"].values()
            or audit["added_hypotheses"]
            or any(r["kind"] in graph.CRITICAL for r in audit["findings"])
            or any(row["assessment"] != "covered" for row in audit["cases"])
        )
        if not disputed:
            raise
        record["blocked"] = str(exc)
        details = dict(audit, issue=str(exc))
        if action == "clear":
            action = "revise"
    if not roots:
        roots = {s["target"]} if job.stage == "paper_review" else set(ids)
    fail(job, sorted(roots), details, action)
    return False


def referee(job):
    s = job.state
    c = next(c for k, c in sorted(s["claims"].items()) if c["status"] == "candidate")
    # Construct from an allowlist, not a copy with a few fields removed.
    # In particular, neither verdicts nor the author's issue/strategy are present.
    ids = graph.evidence_ids([c])
    upstream = dependencies(s, c)
    current = candidate(c)
    for row in [current, *upstream]:
        row["source_map"] = [{k: v for k, v in m.items() if k != "status"} for m in row["source_map"]]
    problem, notation = premises(job, c)
    packet = dict(
        problem=problem,
        notation=notation,
        candidate=current,
        dependencies=upstream,
        originals=literature.raw(job, graph.evidence_ids([c, *upstream])),
        inspect_ids=[c["id"]],
        source_ids=ids,
        case_ids=c["cases"],
    )
    review = job.ask("referee", c["id"], packet)
    record = dict(
        revision=job.rev,
        role="referee",
        id=c["id"],
        digest=digest(packet),
        audit=review,
        call=job.gateway.completed["referee", c["id"]],
    )
    if not check_audit(job, record, [c["id"]], ids, c["cases"], counterexample=current["form"] == "counterexample"):
        return
    graph.decide(s, c, review, record["call"])
    if c["status"] == "refuted":
        evidence = c["candidate"]["derivation"]
        if c["kind"] == "target":
            graph.verify_refutation(s)
            for case in review["cases"]:
                if case["assessment"] == "outside_counterexample":
                    s["open"].append(
                        dict(
                            cause="outside_counterexample",
                            stage=job.stage,
                            id=case["id"],
                            reason=case["id"] + " 仍待判定。" + case["reason"],
                        )
                    )
            s["stage"] = "prior_review"
        else:
            s.setdefault("counterexamples", []).append(candidate(c))
            fail(job, [c["id"]], dict(issue="引理存在反例。", derivation=evidence), "rethink")
    elif not any(c["status"] == "candidate" for c in s["claims"].values()):
        s["stage"] = "prior_review" if s["goal_status"] == "reviewed" else "prove"
