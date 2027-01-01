"""One bounded, local continuation of a page already read for this proof."""

import re

from polya.core.errors import must
from polya.research import demand, graph, lookup, provenance, sources


def options(store, state, history):
    """Offer only new physical neighbours in the same authorised original."""
    if any("followup_of" in r for r in history):
        return {}
    seen = {(r["source"], page) for r in history for page in r.get("windows", {})}
    result = {}
    for row in reversed(history):
        key = row["source"]
        doc = state["sources"].get(key)
        windows = row.get("windows", {})
        if not (
            len(windows) == 1
            and row["status"] in {"verified", "unverified"}
            and doc
            and sources.readable(doc)
            and sources.purpose(doc, state["brief"]) == "reference"
        ):
            continue
        page = next(iter(windows))
        if not re.fullmatch(r"pdf:[1-9]\d{0,5}", page):
            continue
        if any(state["evidence"][k].get("review", {}).get("identity") == "uncertain" for k in row["ids"]):
            continue
        pages = sources.pages_for(store, doc)
        lookup.slices(pages, windows)
        n = int(page[4:])
        for other in (f"pdf:{n + 1}", f"pdf:{n - 1}"):
            if pages.get(other, "").strip() and (key, other) not in seen:
                result.setdefault(key, {}).setdefault(other, row)
    return result


def windows(store, doc, previous, page):
    """Pin the two page slices before dispatch. Never broaden the lookup on resume."""
    pages = sources.pages_for(store, doc)
    original = next(iter(previous["windows"]))
    pair = lookup.comparison(pages, previous["query"])
    if set(pair) != {original, page} or not lookup.adjacent(pages, pair):
        a, b = sorted((original, page), key=lambda k: int(k[4:]))
        left = min(len(pages[a]), max(lookup.MAX_CHARS // 2, lookup.MAX_CHARS - len(pages[b])))
        pair = {a: pages[a][-left:], b: pages[b][: lookup.MAX_CHARS - left]}
    must(lookup.adjacent(pages, pair), "续读只允许相邻两页原文。", 409)
    return demand.read_windows(pages, pair)


def recover(store, revision, state, history):
    """Migrate a legacy stop only if a genuinely new page resolves a missing reading window.

    Preserve every previous candidate, disagreement and call. Neither the old
    review nor the new context is an endorsement of any proposed citation.
    """
    if not history or not provenance.awaiting_source(state) or not state.get("prior_reviews"):
        return False
    row, stop = history[-1], state["prior_reviews"][-1]
    claim, key = row["claim"], row["source"]
    if (
        state["open"][-1]["stage"] != "prior_review"
        or state.get("delivery")
        or stop["revision"] != revision - 1
        or stop["claim"] != claim
        or stop["audit"]["decision"] != "need_source"
        or stop.get("blocked")
        or stop["unresolved"] != [key]
        or not state["open"][-1]["reason"].endswith(stop["audit"]["reason"])
        or row["status"] != "unverified"
        or not row["ids"]
    ):
        return False
    doc = state["sources"].get(key)
    if not doc or (doc["origin"] == "arxiv" and (doc.get("private") or not store.config()["tools"]["share_arxiv"])):
        return False
    candidates = options(store, state, history).get(key, {})
    if not candidates:
        return False
    pages = sources.pages_for(store, doc)
    original = next(iter(row["windows"]), "")
    heading = lookup.trailing_item(pages.get(original, ""))
    if not heading or not heading["definition"]:
        return False
    title = heading[0].strip()
    if not any(title in state["evidence"][eid]["quote"] for eid in row["ids"]):
        return False
    expanded = lookup.comparison(pages, row["query"])
    extra = set(expanded) - row["windows"].keys()
    if len(extra) != 1 or not lookup.adjacent(pages, expanded):
        return False
    page = extra.pop()
    if candidates.get(page) is not row or int(page[4:]) != int(original[4:]) + 1:
        return False
    request = next((r for r in state["prior_reviews"] if r["call"] == row["call"]), None)
    if (
        not request
        or request["claim"] != claim
        or any(request["audit"][k] != v for k, v in (("decision", "lookup"), ("source", key), ("query", row["query"])))
    ):
        return False
    for review in (request, stop):
        store.check_call(review["call"], "prior_review", claim, review["audit"])
    old = lookup.slices(pages, row["windows"])
    for eid in row["ids"]:
        item = state["evidence"][eid]
        review = item.get("review", {})
        if not (
            item["status"] == "disputed"
            and item["source"] == key
            and item["relation"] in {"direct", "bridge"}
            and review.get("identity") == "match"
            and review.get("relation") == "related"
            and "definition" not in review
            and item["quote"] in expanded.get(item["page"], "")
        ):
            return False
        store.check_call(item.get("review_call"), "source_review", eid, review)
        saved = sources.saved_reading(store, doc, item.get("reading_call"))
        if not saved:
            return False
        finding = next((f for f in saved[1]["evidence"] if all(item.get(k) == v for k, v in f.items())), None)
        if not finding:
            return False
        located = sources.locate_reading(doc, old, pages, finding)
        must(all(item[k] == located[k] for k in ("start", "end", "original_sha256")), "旧版引文位置已改变。", 409)
    if state["goal_status"] == "refuted":
        graph.verify_refutation(state)
    else:
        graph.verify_claims(state)
    state["prior_lookups"].append(
        dict(
            claim=claim,
            proof=row["proof"],
            source=key,
            query=page,
            call=stop["call"],
            followup_of=row["call"],
            windows=demand.read_windows(pages, expanded),
            status="pending",
            ids=[],
            definition_pages=True,
            reason=f"请核对 {title} 在 {original} 和 {page} 的完整条款及后续说明。分别摘录两页原句，核对承接关系和定义出处。",
        )
    )
    state["failures"].append(dict(state["open"].pop(), prior_call=stop["call"], revision=revision))
    state["stage"] = "prior_lookup"
    return True
