"""Question-led source access. No document fan-out and no review before selection."""

import re

from polya.core.errors import must
from polya.core.storage import digest
from polya.research import contracts, graph, literature, lookup, sources

MAX_REQUESTS = 6
MAX_CANDIDATES = 3
APPLICABLE = {"direct", "bridge", "method"}


def focused(job):
    # Finish a lookup already requested even if the mode changed between steps.
    return job.config["literature_mode"] == "on_demand" or bool(job.state.get("inquiries"))


def catalogue(state):
    brief = state["brief"]
    author_text = "\n".join(brief[k] for k in ("topic", "goal", "background"))
    result = {}
    for key, doc in state["sources"].items():
        if not doc["allow_api"]:
            continue
        use = sources.purpose(doc, brief)
        row = dict(purpose=use, available=sources.readable(doc))
        # A private local path or filename isn't part of the API authorisation.
        # Only repeat an alias the author already used in the problem.
        name = doc.get("filename", "")
        if name and name in author_text:
            row["mentioned_as"] = name
        elif name:
            stem = name.rsplit(".", 1)[0]
            alias = re.fullmatch(r"([A-Za-z]+)[ _-]?(\d{4})", stem)
            if alias:
                match = re.search(alias[1] + r"[ _-]?" + alias[2], author_text, re.I)
                if match:
                    row["mentioned_as"] = match[0]
        if use == "reference" and doc["title"]:
            row.update(title=doc["title"][:180], year=doc["year"])
        result[key] = row
    return result


def selection(state):
    """Only explicitly requested, located, potentially applicable passages."""
    verified, leads, seen = [], [], set()
    for request in reversed(state.get("inquiries", [])):
        if request["intent"] != "citation" or request["status"] != "found":
            continue
        for key in request["ids"]:
            e = state["evidence"].get(key)
            if not e or key in seen or e["source"] != request["source"] or e["relation"] not in APPLICABLE:
                continue
            seen.add(key)
            doc = state["sources"][e["source"]]
            if not sources.readable(doc) or sources.purpose(doc, state["brief"]) != "reference":
                continue
            if e["status"] == "verified":
                verified.append(key)
            elif e["status"] == "unverified" and e.get("original_sha256") == doc["files"][doc["original"]]:
                leads.append({k: e[k] for k in ("id", "source", "relation", "page", "locator", "quote")})
    return literature.verified(state, verified), leads


slices = lookup.slices


def model_context(job):
    """No route, lookup reason, prior verdict or author assessment travels to a referee."""
    for item in reversed(job.state.get("inquiries", [])):
        if item["purpose"] == "model" and item["intent"] == "context" and item["status"] == "found":
            doc = job.state["sources"][item["source"]]
            must(sources.purpose(doc, job.state["brief"]) == "model", "资料用途已改变，请重新核对。", 409)
            pages = sources.pages_for(job.store, doc)
            return dict(source=doc["id"], pages=slices(pages, item["windows"]))
    return None


def navigation(state):
    """Both planners and explorers can see what has already been tried."""
    inquiries = state.get("inquiries", [])
    history = [
        dict(
            source=r["source"],
            intent=r["intent"],
            query=r["query"],
            status=r["status"],
            ids=r["ids"],
            pages=list(r.get("windows", {})),
        )
        for r in inquiries
    ]
    failures = [x for x in state["failures"] if "legacy_plan_call" not in x]
    packet = dict(
        catalogue=catalogue(state),
        inquiries=history,
        lookups_left=max(0, MAX_REQUESTS - len(inquiries)),
        previous_failures=[x["reason"][:700] for x in failures[-6:]],
    )
    if inquiries:
        last = inquiries[-1]
        if last.get("hints"):
            packet["heading_hints"] = last["hints"]
        if last.get("return_to") == "plan":
            packet["lookup_need"] = last["reason"][:700]
    return packet


def exploration_packet(job):
    state = job.state
    verified, leads = selection(state)
    packet = dict(navigation(state), problem=job.problem(), verified_evidence=verified, leads=leads)
    if packet["inquiries"]:
        previous = state.get("exploration", {})
        packet["previous_focus"] = {k: previous[k] for k in ("question", "obstacle") if k in previous}
    return packet


def recall(job, index):
    """Bring a displaced reference back once, without rerunning a search or a review."""
    state = job.state
    row = state["inquiries"][index]
    if (row["purpose"], row["intent"], row["status"]) != ("reference", "context", "found"):
        return False
    if any(x["index"] == index for x in state.get("context_recalls", [])):
        return False
    pages = sources.pages_for(job.store, state["sources"][row["source"]])
    original = slices(pages, row["windows"])
    visible = [r["pages"] for r in job.problem().get("background_only", []) if r["source"] == row["source"]]
    if all(any(text in part.get(page, "") for part in visible) for page, text in original.items()):
        return False
    state.setdefault("context_recalls", []).append(
        dict(index=index, at_count=len(state["inquiries"]), stage=job.stage, revision=job.rev)
    )
    return True


def request(job, result):
    state = job.state
    ids, query, intent = result["requests"], result["query"].strip(), result["intent"]
    must(len(ids) == 1 and ids[0] in catalogue(state), "按需查找每次只能选择一份已授权的目录资料。")
    key = ids[0]
    use = sources.purpose(state["sources"][key], state["brief"])
    must(
        intent == "context" or (use == "reference" and intent == "citation"), "模型资料只能查背景和定义，不能提取引用。"
    )
    must(query and query.isprintable() and len(query) <= lookup.MAX_QUERY, "请给出短而具体的定位词。")
    history = state.setdefault("inquiries", [])
    identity = " ".join(query.casefold().split())
    for i, row in enumerate(history):
        if row["source"] == key and row["intent"] == intent and " ".join(row["query"].casefold().split()) == identity:
            if recall(job, i):
                return
            return "open", "重复请求同一资料及定位词，已停止重复研读。未决点为 " + result.get(
                "obstacle", result["reason"]
            )
    if len(history) >= MAX_REQUESTS:
        return "limit", "已达到按需查找上限，保留数学障碍与已查片段。"
    history.append(
        dict(
            source=key,
            purpose=use,
            query=query,
            reason=result["reason"],
            intent=intent,
            status="pending",
            chars=0,
            ids=[],
            return_to=job.stage,
        )
    )
    state["stage"] = "lookup"


def read_citation(job, doc, pages, block, request, *, comparison=False):
    state = job.state
    cross_page = comparison and lookup.adjacent(pages, block)
    # Past results are not a review queue. Reuse only exact local matches.
    query = lookup.phrase_pattern(request["query"])
    hits = [
        key
        for key, e in state["evidence"].items()
        if e["source"] == doc["id"]
        and e["status"] in {"unverified", "verified"}
        and (not comparison or e["status"] == "unverified" or "definition" in e["review"])
        and (e["relation"] in APPLICABLE or (comparison and e["relation"] == "related"))
        and e.get("original_sha256") == doc["files"][doc["original"]]
        and e["quote"] in block.get(e["page"], "")
        and (query.search(e["locator"]) or query.search(e["quote"]))
    ]
    if hits and not cross_page:
        hits.sort(key=lambda k: state["evidence"][k]["status"] != "verified")
        return hits[:MAX_CANDIDATES]
    part = (
        f"{doc['id']}.prior{len(state['prior_lookups'])}"
        if comparison
        else f"{doc['id']}.lookup{len(state['inquiries'])}"
    )
    entry = dict(part=part, source=doc["id"], pages=list(block), windows=request["windows"])
    if cross_page:
        entry["cross_page"] = True
    packet = dict(
        problem=job.problem(), source=sources.metadata(doc), pages=block, query=request["query"], need=request["reason"]
    )
    rules = contracts.LOOKUP_RULES
    if comparison:
        rules += "\n" + contracts.PRIOR_READING
        packet["claim"] = state["claims"][request["claim"]]["statement"]
    schema = None
    if not sources.complete_metadata(doc) and not literature.bibliography(state, doc["id"]).get("fields"):
        if literature.title_pages(block) != literature.title_pages(pages):
            packet["title_pages"] = literature.title_pages(pages)
        rules += "\n" + contracts.BIBLIOGRAPHY_RULES
        schema = contracts.READ_WITH_BIBLIOGRAPHY
    result = job.ask("literature", part, packet, rules, schema=schema)
    must(len(result["evidence"]) <= MAX_CANDIDATES, "本次提取超过三项，请只保留直接有关的线索。")
    if schema:
        entry["bibliography"] = literature.propose_bibliography(
            doc, pages, result["bibliography"], job.gateway.completed["literature", part]
        )
    return literature.record_findings(job, doc, pages, block, entry, result)


def read_windows(pages, block):
    windows = {}
    first = min(block, key=lambda k: int(k[4:])) if lookup.adjacent(pages, block) else None
    for page, text in block.items():
        start = len(pages[page]) - len(text) if page == first else pages[page].index(text)
        windows[page] = dict(start=start, end=start + len(text), digest=digest(text))
    return windows


def resolve(job):
    state = job.state
    inquiry = state["inquiries"][-1]
    destination = inquiry.get("return_to", "explore")
    must(
        destination == "explore" or (destination == "plan" and state.get("exploration", {}).get("decision") == "plan"),
        "查找请求缺少有效的返回阶段。",
        409,
    )
    key = inquiry["source"]
    doc = state["sources"][key]
    must(
        inquiry["status"] == "pending" and sources.purpose(doc, state["brief"]) == inquiry["purpose"],
        "查找请求与资料用途不符。",
        409,
    )
    if not sources.readable(doc):
        if doc["origin"] == "arxiv" and job.config["tools"]["download_arxiv"] and not doc["files"]:
            literature.retrieve(job, [key])
            return
        inquiry["status"] = "unavailable"
        job.stop("need_source", sources.require_access(doc))
        return
    pages = sources.pages_for(job.store, doc)
    block = lookup.find(pages, inquiry["query"])
    if not block:
        inquiry["status"] = "missing"
        if doc.get("original", "").endswith(".tex") and re.search(r"\d", inquiry["query"]):
            inquiry["hints"] = lookup.heading_hints(pages)
    else:
        inquiry.update(status="found", chars=sum(map(len, block.values())), windows=read_windows(pages, block))
        if inquiry["intent"] == "citation":
            must(inquiry["purpose"] == "reference", "模型背景不能成为引用。", 409)
            inquiry["ids"] = read_citation(job, doc, pages, block, inquiry)
    state["stage"] = destination


def nominate(job, result, verified, leads):
    """Do not install even a pending theorem until all its premises are admitted."""
    pending = {row["id"] for row in leads}
    selected = list(dict.fromkeys(u["id"] for claim in result["claims"] for u in claim["uses"]))
    must(set(selected) <= pending | {e["id"] for e in verified}, "引用必须来自本题按需查找的候选或已核查依据。")
    queue = [key for key in selected if key in pending]
    if not queue:
        return False
    must(len(queue) <= MAX_CANDIDATES, "一次计划最多提名三项待核查引用。")
    graph.check_plan(job.state, result, pending)
    job.state.update(
        pending_plan=dict(result=result, call=job.gateway.completed["plan", "graph"]),
        review_queue=queue,
        stage="source_review",
    )
    return True
