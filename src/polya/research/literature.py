"""One bounded search, retrieval, reading or independent evidence check per step."""

import re
import time
from functools import cache

from polya.core.errors import Problem, must
from polya.core.schema import validate
from polya.core.storage import digest
from polya.research import contracts, graph, sources

LEGACY_MISSING_BIB = "未能从原文确认完整题名、作者和年份。"


def switch_to_exploration(state, config):
    """Leave obsolete bulk work behind without changing any historical verdict."""
    if (
        config["literature_mode"] != "on_demand"
        or state.get("pending_plan")
        or state["stage"] not in {"catalogue", "retrieve", "literature", "source_review"}
        or state["claims"]
        or state["paper"]
    ):
        return False
    sources.mark_models(state)
    state["stage"] = "explore"
    return True


def collect(job):
    state, config = job.state, job.config
    docs = state["sources"]
    sources.mark_models(state)
    for doc in docs.values():
        if doc["origin"] == "arxiv" and doc["files"]:
            doc["allow_api"] = config["tools"]["share_arxiv"] and not doc.get("private", False)
    required = [s for s in docs.values() if s["required"] and not sources.readable(s)]
    if required:
        raise Problem(403, "\n".join(sources.require_access(s) for s in required))
    if not public_search(job):
        return
    if config["literature_mode"] == "on_demand":
        state["stage"] = "explore"
    else:
        state["stage"] = (
            "catalogue"
            if any(not d["files"] and d["allow_api"] and d.get("purpose") != "model" for d in docs.values())
            else "literature"
        )


def search_plan(state, config):
    queries = config["public_queries"]
    enabled = [name for name in ("arxiv", "crossref") if config["tools"][name]]
    scope = digest([queries, enabled, config["results_per_query"], state.get("search_generation", 0)])
    return queries, enabled, scope


def public_search(job):
    """Use only explicitly configured queries, one request per checkpoint.

    Return True when all queries were already complete on entry. A late
    author-approved search must never send the proof as the query.
    """
    state, config = job.state, job.config
    queries, enabled, scope = search_plan(state, config)
    must(not queries or enabled, "有公开检索词，请在 config.json 授权 arxiv 或 crossref。", 403)
    state["scope"] = scope
    completed = {(r["provider"], r["query"]) for r in state["searches"] if r.get("scope") == scope and "error" not in r}
    for provider in enabled:
        for query in queries:
            if (provider, query) in completed:
                continue
            if provider == "arxiv":
                sources.throttle(state.get("last_arxiv"))
            job.check()
            try:
                log, results = sources.search(provider, query, config["results_per_query"])
            except Problem as exc:
                from polya.core.storage import now

                state["searches"].append(
                    dict(provider=provider, query=query, scope=scope, at=now(), error=str(exc), ids=[])
                )
                job.pause(str(exc))
            else:
                state["searches"].append(dict(log, scope=scope))
                for source in results:
                    state["sources"].setdefault(source["id"], source)
            if provider == "arxiv":
                state["last_arxiv"] = time.time()
            return False
    return True


def catalogue(job):
    state = job.state
    docs = state["sources"]
    options = {
        key: sources.metadata(s)
        for key, s in docs.items()
        if s["allow_api"] and not s["files"] and s.get("purpose") != "model"
    }
    result = job.ask("catalogue", "index", dict(problem=job.problem(), catalogue=options))
    selected = result["selected"]
    must(len(selected) == len(set(selected)) and set(selected) <= options.keys(), "返回了不在目录中的文献。")
    state["catalogue"] = result
    state["stage"] = "retrieve"


def retrieve(job, selected=None):
    state = job.state
    blocked = []
    for key in selected if selected is not None else state["catalogue"]["selected"]:
        doc = state["sources"][key]
        if doc["origin"] == "arxiv" and doc["files"] and not doc["allow_api"]:
            if doc.get("private"):
                blocked.append(sources.require_access(doc))
                continue
            if not job.config["tools"]["share_arxiv"]:
                blocked.append("已取得公开原文，授权发送文本须启用 tools.share_arxiv。" + doc["url"])
                continue
            doc["allow_api"] = True
        if sources.readable(doc):
            continue
        if doc["origin"] != "arxiv" or not job.config["tools"]["download_arxiv"]:
            blocked.append(sources.require_access(doc))
            continue
        sources.throttle(state.get("last_arxiv"))
        job.check()
        try:
            state["sources"][key] = dict(sources.download(job.store, doc), allow_api=job.config["tools"]["share_arxiv"])
        except Problem as exc:
            doc["access_error"] = str(exc)
            job.pause(str(exc) + "\n" + sources.require_access(doc))
        state["last_arxiv"] = time.time()
        return
    if blocked:
        raise Problem(403, "\n".join(blocked))
    if selected is None:
        state["stage"] = "literature"


def title_pages(pages):
    return "\n".join(list(pages.values())[:2])[:16000]


def propose_bibliography(doc, originals, bibliography, call):
    """Keep only missing fields witnessed on the title pages, pending independent review."""
    cover = " ".join(title_pages(originals).split())
    fields = {}
    for key, raw in bibliography.items():
        if doc[key]:
            continue
        values = [" ".join(text.split()) for text in (raw if key == "authors" else [raw])]
        if not values or not all(values):
            continue
        if any(
            not re.search(r"(?<!\w)" + re.escape(v) + r"(?!\w)", cover) or any(c in v for c in "\\{}^~\x00")
            for v in values
        ) or (key == "doi" and not sources.DOI.fullmatch(values[0])):
            return dict(reading_call=call, error=f"无法从原文前两页核实字段 {key}。")
        fields[key] = " and ".join(values)
    version_source = "author_metadata" if doc["version"] else "title_pages"
    if not doc["version"] and "version" not in fields:
        fields["version"] = "Local copy SHA-256 " + doc["files"][doc["original"]][:16]
        version_source = "local_digest"
    if fields.get("doi") and not doc["url"]:
        fields["url"] = "https://doi.org/" + fields["doi"]
    candidate = dict(doc, **fields)
    if sources.manuscript_header(candidate, title_pages(originals)) and candidate["version"] != "Crossref metadata":
        # This identifies the supplied copy only. A reviewer must still
        # establish its identity and check each proposed use independently.
        fields["kind"] = "local_manuscript"
        return dict(
            reading_call=call,
            fields=fields,
            version_source=version_source,
            original_sha256=doc["files"][doc["original"]],
        )
    if not sources.complete_metadata(candidate):
        missing = [label for k, label in (("title", "题名"), ("authors", "作者"), ("year", "年份")) if not candidate[k]]
        detail = "缺少" + "、".join(missing) if missing else "年份或版本无效"
        if sources.local_tex_copy(candidate):
            detail += "。无法将无年份手稿的题名和全部署名与 TeX 原文对应，请核对原稿信息"
        return dict(reading_call=call, error=f"书目待核对，{detail}。")
    return dict(reading_call=call, fields=fields, version_source=version_source)


def _verified_readings(store, doc, blocks, first_part):
    """Check each saved reading once, with a separate cache for each manuscript."""

    @cache
    def reading(call):
        saved = sources.saved_reading(store, doc, call)
        must(saved and saved[0] in blocks, "无法还原手稿的原始研读记录，保留原检查点。", 409)
        subject, result = saved
        schema = contracts.READ_WITH_BIBLIOGRAPHY if subject == first_part else contracts.SCHEMAS["literature"]
        try:
            validate(result, schema)
        except ValueError:
            raise Problem(409, "手稿研读记录格式不符，保留原检查点。") from None
        return subject, result

    return reading


def recover_manuscripts(store, state):
    """During an explicit upgrade, recover only pre-review failures from the old year gate."""
    if state["stage"] not in {"literature", "source_review", "explore"} or state["claims"] or state["paper"]:
        return []
    reopened = []
    for key, doc in state["sources"].items():
        if (
            sources.purpose(doc, state["brief"]) == "model"
            or not sources.local_tex_copy(doc)
            or not sources.readable(doc)
            or doc.get("metadata_receipt")
        ):
            continue
        entry = next((r for r in state["literature"] if r["part"] == key + ".1"), None)
        old = (entry or {}).get("bibliography", {})
        if old.get("error") != LEGACY_MISSING_BIB:
            continue
        pages = sources.pages_for(store, doc)
        blocks = {f"{key}.{n}": part for n, part in enumerate(sources.passages(pages), 1)}
        reading = _verified_readings(store, doc, blocks, entry["part"])
        call = old.get("reading_call")
        subject, result = reading(call)
        must(subject == entry["part"], "手稿书目与首次研读记录不符。", 409)
        proposal = propose_bibliography(doc, pages, result["bibliography"], call)
        if proposal.get("fields", {}).get("kind") != "local_manuscript":
            continue
        entry["bibliography"] = proposal
        for eid, e in state["evidence"].items():
            if (
                e["source"] != key
                or e["status"] != "disputed"
                or e.get("reason") != LEGACY_MISSING_BIB
                or e["relation"] not in {"direct", "bridge", "method"}
                or any(k in e for k in ("review", "review_call", "seal", "identity_checks"))
            ):
                continue
            subject, result = reading(e["reading_call"])
            finding = next((f for f in result["evidence"] if all(e.get(k) == v for k, v in f.items())), None)
            must(finding, f"{eid} 与当次研读记录不符，保留原检查点。", 409)
            try:
                located = sources.locate_reading(doc, blocks[subject], pages, finding)
            except Problem:
                continue  # A changed locator rule cannot waive the placement check.
            must(
                all(located[k] == e.get(k) for k in ("original_sha256", "start", "end")),
                f"{eid} 与原件版本或引文位置不符，保留原检查点。",
                409,
            )
            e["status"] = "unverified"
            del e["reason"]
            reopened.append(eid)
    if reopened and state["stage"] == "explore":
        state["stage"] = "source_review"
    return reopened


def literature(job):
    state, docs = job.state, job.state["sources"]
    done = {entry["part"] for entry in state["literature"]}
    blocks = None
    for key, doc in sorted(docs.items()):
        if not sources.readable(doc) or sources.purpose(doc, state["brief"]) == "model":
            continue
        originals = sources.pages_for(job.store, doc)
        for n, pages in enumerate(sources.passages(originals), 1):
            part = f"{key}.{n}"
            if part in done:
                continue
            blocks = (part, doc, pages, originals)
            break
        if blocks:
            break
    if not blocks and done:
        state["stage"] = "source_review" if state["evidence"] else "explore"
        return
    part, doc, pages, originals = blocks or ("local", None, {}, {})
    scope = [
        dict(provider=r["provider"], query=r["query"], ids=r["ids"])
        for r in state["searches"]
        if r.get("scope") == state["scope"] and "error" not in r
    ]
    packet = dict(problem=job.problem(), scope=scope, pages=pages, source=sources.metadata(doc) if doc else None)
    entry = dict(part=part, pages=list(pages))
    if doc and part.endswith(".1") and not sources.complete_metadata(doc):
        # Usually both title pages are already in the first reading block.
        if title_pages(pages) != title_pages(originals):
            packet["title_pages"] = title_pages(originals)
        result = job.ask(
            "literature", part, packet, contracts.BIBLIOGRAPHY_RULES, schema=contracts.READ_WITH_BIBLIOGRAPHY
        )
        entry["bibliography"] = propose_bibliography(
            doc, originals, result["bibliography"], job.gateway.completed["literature", part]
        )
    else:
        result = job.ask("literature", part, packet)
    record_findings(job, doc, originals, pages, entry, result)
    if not pages:
        state["stage"] = "explore"


def record_findings(job, doc, originals, pages, entry, result):
    state, part, ids = job.state, entry["part"], []
    must(doc or not result["evidence"], "未提供原文，不能登记依据。")
    for finding in result["evidence"]:
        try:
            item = sources.locate_reading(doc, pages, originals, finding)
        except Problem as exc:
            # Preserve the rejected claim for audit, never as a usable fact.
            item = dict(finding, source=doc["id"], status="rejected", reason=str(exc))
        if "windows" in entry and item["status"] == "unverified":
            if entry.get("cross_page"):
                item["comparison_windows"] = entry["windows"]
            # A different query does not entitle the same disputed use to another vote.
            fields = ("source", "original_sha256", "page", "start", "end", "quote", "mapping")
            existing = next(
                (
                    k
                    for k, old in state["evidence"].items()
                    if old["status"] != "rejected"
                    and old.get("proposed_relation", old["relation"]) == item["relation"]
                    and old.get("comparison_windows") == item.get("comparison_windows")
                    and all(old.get(f) == item[f] for f in fields)
                ),
                None,
            )
            if existing:
                if existing not in ids:
                    ids.append(existing)
                continue
        key = "E" + str(len(state["evidence"]) + 1)
        must(key not in state["evidence"], "证据 ID 已存在。", 409)
        state["evidence"][key] = dict(item, id=key, reading_call=job.gateway.completed["literature", part])
        ids.append(key)
    state["literature"].append(dict(entry, summary=result["summary"]))
    return ids


def bibliography(state, source):
    return next(
        (
            r["bibliography"]
            for r in reversed(state["literature"])
            if (r.get("source") == source or r["part"] == source + ".1") and "bibliography" in r
        ),
        {},
    )


def source_review(job, selected=None, *, comparison=None):
    state = job.state
    for key in selected if selected is not None else state["evidence"]:
        e = state["evidence"][key]
        if e["status"] != "unverified" or (
            e["relation"] not in {"direct", "bridge", "method"} and not (comparison and e["relation"] == "related")
        ):
            continue
        source = state["sources"][e["source"]]
        if sources.purpose(source, state["brief"]) == "model":
            continue
        pages = sources.pages_for(job.store, source)
        proposal = {}
        if not sources.complete_metadata(source):
            proposal = bibliography(state, source["id"])
            if not proposal.get("fields"):
                e.update(status="disputed", reason=proposal.get("error", "书目不完整，不能作为已核查依据。"))
                return
        candidate = dict(source, **proposal.get("fields", {}))
        e["identity_checks"] = checks = sources.identity_checks(candidate, pages)
        receipt = proposal or source.get("metadata_receipt")
        if receipt:
            checks["version_source"] = receipt["version_source"]
        if candidate.get("kind") == "local_manuscript" and (
            not receipt
            or receipt.get("original_sha256") != source["files"][source["original"]]
            or not sources.manuscript_header(candidate, title_pages(pages))
        ):
            e.update(status="disputed", reason="本地手稿的原件版本、题名或作者无法对应。")
            return
        if not checks["title"] or not checks["authors"] or checks["doi"] == "unconfirmed":
            e.update(status="disputed", reason="原文前两页与登记的标题、作者或 DOI 无法对应。")
            return
        item = sources.raw_evidence(job.store, state, e)
        item["source"] = sources.metadata(candidate)
        packet = dict(problem=job.problem(), evidence=item, title_pages=title_pages(pages))
        if comparison:
            candidate_proof = comparison["candidate"]
            packet["claim"] = dict(
                id=comparison["id"],
                statement=comparison["statement"],
                form=candidate_proof["outcome"],
                derivation=candidate_proof["derivation"],
            )
        result = job.ask(
            "source_review",
            key,
            packet,
            contracts.PRIOR_SOURCE_RULES if comparison else "",
            schema=contracts.PRIOR_SOURCE_REVIEW if comparison else None,
        )
        e["review"] = result
        e["review_call"] = job.gateway.completed["source_review", key]
        e["status"] = _verdict(e, comparison=bool(comparison))
        if proposal and e["status"] == "verified":
            source.update(proposal["fields"])
            source["metadata_receipt"] = dict(
                proposal, fields=sorted(proposal["fields"].keys() - {"kind"}), review_call=e["review_call"]
            )
        if e["status"] == "verified":
            e["seal"] = sources.evidence_digest(source, e)
        return
    if selected is None:
        state["stage"] = "explore"


def _verdict(item, *, comparison):
    """A confirmed definition may narrow a proposed use, never create a premise."""
    review = item["review"]
    if review["identity"] != "match" or review["relation"] == "unverified":
        return "disputed"
    if comparison:
        if review["definition"] == "uncertain":
            return "disputed"
        if review["definition"] == "continued" and not item.get("comparison_windows"):
            return "disputed"
        if review["definition"] in {"confirmed", "continued"}:
            if review["relation"] != "related" or item["relation"] not in {"direct", "bridge", "related"}:
                return "disputed"
            if item["relation"] != "related":
                item["proposed_relation"] = item["relation"]
                item["relation"] = "related"
    return "verified" if review["relation"] == item["relation"] else "disputed"


def verified(state, ids=None, *, comparison=False):
    ids = (
        ids
        if ids is not None
        else [
            k
            for k, e in state["evidence"].items()
            if e["status"] == "verified"
            and e["relation"] != "related"
            and sources.purpose(state["sources"][e["source"]], state["brief"]) != "model"
        ]
    )
    return [
        dict(
            id=k,
            relation=e["relation"],
            source=sources.metadata(state["sources"][e["source"]]),
            locator=e["locator"],
            page=e["page"],
            quote=e["quote"],
            **{f: e["review"][f] for f in ("hypotheses", "conclusion", "proof_steps", "mapping")},
        )
        for k in ids
        for e in [graph.usable(state, k, comparison=comparison)]
    ]


def raw(job, ids, *, comparison=False):
    return [
        sources.raw_evidence(job.store, job.state, graph.usable(job.state, key, comparison=comparison)) for key in ids
    ]
