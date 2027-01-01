"""Proof-bound attribution requirements, independent of mathematical correctness."""

from polya.core.errors import must
from polya.core.storage import digest
from polya.research import graph, sources

STAGES = {"prior_review", "prior_lookup", "prior_source_review"}


def awaiting_source(state):
    last = state["open"][-1] if state.get("open") else {}
    return state["stage"] == "needs_input" and last.get("stage") in STAGES and last.get("cause") == "need_source"


def reopen(state):
    """Recheck every mathematical result against an expanded reference set."""
    if state["goal_status"] == "refuted":
        graph.verify_refutation(state)
    else:
        graph.verify_claims(state)
    if awaiting_source(state):
        state["open"].pop()
    for c in state["claims"].values():
        c.pop("prior", None)
    for lookup in state.get("prior_lookups", []):
        lookup["archived"] = True
    state.pop("prior_queue", None)
    state["stage"] = "prior_review"


def supplement(state, previous, doc):
    """Preserve proofs when an author supplies a missing reference for this review.

    Never extend this shortcut to replacements of previously readable originals,
    permission withdrawals, model materials or changes to mathematical premises.
    """
    if not awaiting_source(state) and state["stage"] not in STAGES:
        return False
    if (previous and (sources.readable(previous) or sources.purpose(previous, state["brief"]) != "reference")) or (
        sources.purpose(doc, state["brief"]) != "reference"
    ):
        return False
    if previous.get("allow_api") and not doc["allow_api"] and not doc["files"]:
        return False
    if not doc["allow_api"] and not previous.get("allow_api"):
        return True  # A locally staged upload adds nothing to the authorised corpus yet.
    reopen(state)
    if doc["allow_api"] and doc["id"] not in state.setdefault("prior_supplied", []):
        state["prior_supplied"].append(doc["id"])
    return True


def pending(state):
    return next((state["claims"][k] for k in graph.order(state["claims"]) if not state["claims"][k].get("prior")), None)


def credit_kinds(item, claim, *, legacy=False):
    """Expose only permitted uses, without disclosing the independent reader's reasoning."""
    if item["review"].get("definition") in {"confirmed", "continued"}:
        return ["definition"]
    if item["relation"] == "method":
        return ["method"]
    kinds = ["same", "stronger", "extension"]
    if legacy and "definition" not in item["review"]:
        # Compatibility with sealed reviews from before the separate definition check.
        kinds.append("definition")
    if any(u["id"] == item["id"] and u["mode"] in {"direct", "bridge"} for u in claim["uses"]):
        kinds.append("application")
    return kinds


def definition_pages(state, ids):
    """Collect confirmed definition fragments per page of a single reading."""
    pages = {}
    for k in ids:
        item = state["evidence"][k]
        if item["status"] == "verified" and item["review"].get("definition") in {"confirmed", "continued"}:
            pages.setdefault(item["page"], []).append(k)
    return pages


def joint_definitions(state, ids):
    """Keep partial re-reads together, but never join two self-contained definitions."""
    required = {
        k
        for row in state.get("prior_lookups", [])
        if row.get("definition_pages") and row["status"] == "verified"
        for k in row["ids"]
    }
    groups = {}
    for k in ids:
        item = state["evidence"][k]
        if item.get("comparison_windows"):
            groups.setdefault((item["source"], digest(item["comparison_windows"])), []).append(k)
            if item.get("review", {}).get("definition") == "continued":
                required.add(k)
    return [
        pages
        for keys in groups.values()
        if required.intersection(keys) and len(pages := definition_pages(state, keys)) == 2
    ]


def check(state, claim, record):
    """A successful review must account for both strands and all selected originals."""
    audit = record["audit"]
    must(audit["decision"] == "clear" and not audit["source"] and not audit["query"], "仍有待查的来源。")
    must(not record["unresolved"], "补查未能定位或核实原文，请核对 " + "、".join(record["unresolved"]) + "。")
    must("uncertain" not in (audit["result"], audit["method"]), "已有结果或证明思路的来源尚未查清。")
    scope = record["scope"]
    compared = graph.indexed(audit["comparisons"], "比对文献")
    graph.exact(list(compared), [r["id"] for r in scope["entries"]], "溯源比对的文献")
    must(all(r["assessment"] != "uncertain" for r in compared.values()), "仍有来源需要核对原文。")
    if "unmatched" in (audit["result"], audit["method"]):
        must(
            record["evidence"] or any(r["matches"] or r["background"] for r in scope["entries"]),
            "没有实际比对的参考原文，不能判为检索范围内未见对应。请补充原文或检索词。",
        )

    uses = {u["id"]: u["mode"] for u in claim["uses"]}
    credited, kinds = set(), {}
    for row in audit["credits"]:
        key, kind = row["id"], row["kind"]
        must(key in record["evidence"], f"{key} 未经本次溯源核查。")
        item = graph.usable(state, key, comparison=True)
        must(kind not in kinds.setdefault(key, set()), f"{key} 重复登记同一署引用途。")
        kinds[key].add(kind)
        credited.add(item["source"])
        allowed = credit_kinds(item, claim, legacy=not record.get("definition_check"))
        must(kind in allowed, f"{key} 未核实该署引用途 {kind}。允许的用途为 " + "、".join(allowed) + "。")
    for group in joint_definitions(state, record["evidence"]):
        covered = [any("definition" in kinds.get(k, ()) for k in keys) for keys in group.values()]
        must(not any(covered) or all(covered), "跨页定义须逐页核实并列出署引依据。")
    must(
        credited == {k for k, r in compared.items() if r["assessment"] == "credit"},
        "需要署引的资料与已核实的出处不一致。",
    )
    for key, mode in uses.items():
        allowed = {"method"} if mode == "method" else {"application", "same", "stronger", "extension"}
        must(kinds.get(key, set()) & allowed, f"遗漏或误述了已用的文献依据 {key}。")
    all_kinds = {row["kind"] for row in audit["credits"]}
    must(
        (audit["result"] == "known") == bool(all_kinds & {"same", "stronger"})
        and (audit["result"] == "known" or (audit["result"] == "extension") == ("extension" in all_kinds))
        and (audit["method"] == "adapted") == ("method" in all_kinds),
        "已有结论、推广或借鉴的判定与证据用途不一致。",
    )


def binding(state, claim, record):
    receipt = claim["receipt"]
    must(
        receipt["digest"] == digest([graph.bindings(state, claim), receipt["audit"]]),
        "文献溯源所依据的命题、推导或依赖已改变。",
        409,
    )
    # Document identity and permission are part of the receipt. A later title-page
    # extraction may complete metadata but cannot change the underlying original.
    originals = {}
    for row in record["scope"]["entries"]:
        key = row["id"]
        doc = state["sources"].get(key)
        must(
            doc and doc["allow_api"] and sources.purpose(doc, state["brief"]) == "reference",
            "文献溯源所用资料的用途或授权已改变。",
            409,
        )
        # Downloading a versioned arXiv item during a *later* lookup does not
        # retroactively turn an earlier title-only comparison into a full read.
        originals[key] = doc["files"] if row["available"] else sources.metadata(doc)
    evidence = [graph.usable(state, k, comparison=True)["seal"] for k in record["evidence"]]
    return digest([receipt["digest"], record, originals, evidence])


def current(state, claim):
    ref = claim.get("prior")
    must(ref, f"{claim['id']} 缺少独立文献溯源。", 409)
    record = next(
        (r for r in reversed(state.get("prior_reviews", [])) if r["call"] == ref["call"] and r["claim"] == claim["id"]),
        None,
    )
    must(
        record and not record.get("blocked") and binding(state, claim, record) == ref["binding"],
        "文献溯源与当前证明或原文不一致。",
        409,
    )
    check(state, claim, record)
    return record


def plan(state):
    """No history, votes, private filenames or unverified leads in an attribution plan."""
    result = []
    for key in graph.order(state["claims"]):
        claim = state["claims"][key]
        record = current(state, claim)
        for row in record["audit"]["credits"]:
            item = graph.usable(state, row["id"], comparison=True)
            result.append(
                dict(row, claim=claim["id"], source=item["source"], locator=item["locator"], page=item["page"])
            )
    return result


def evidence_ids(plan):
    return sorted({r["id"] for r in plan})
