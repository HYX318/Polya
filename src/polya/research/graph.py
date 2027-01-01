"""The host, never an author agent, owns claim state and review transitions."""

import re

from polya.core.errors import must
from polya.core.storage import digest
from polya.manuscript.tex_index import CITE, REF, keys
from polya.research.contracts import CHECKS
from polya.research.settings import IDENTIFIER, require_model
from polya.research.sources import complete_metadata, evidence_digest, purpose, readable

CRITICAL = {"error", "gap", "citation", "scope"}


def indexed(rows, name):
    out = {}
    for row in rows:
        key = row["id"]
        must(IDENTIFIER.fullmatch(key) and key not in out, f"{name} ID 无效或重复。")
        out[key] = row
    return out


def exact(ids, required, name):
    must(len(ids) == len(set(ids)) and set(ids) == set(required), f"{name} 必须逐项覆盖且不能重复。")


def assumptions(spec):
    # Moving a definition to the hypotheses can change a theorem even if the
    # displayed string is identical. Bind the role as well as the text.
    return {
        key: (field, value)
        for field in ("assumptions", "definitions", "notation")
        for key, value in spec[field].items()
    }


def ancestors(claims, ids):
    seen = set()
    stack = list(ids)
    while stack:
        key = stack.pop()
        if key not in seen:
            seen.add(key)
            stack.extend(claims[key]["depends_on"])
    return seen


def order(claims):
    todo = set(claims)
    sequence = []
    while todo:
        ready = sorted(k for k in todo if not todo.intersection(claims[k]["depends_on"]))
        must(ready, "存在循环证明依赖。")
        todo.difference_update(ready)
        sequence.extend(ready)
    return sequence


def usable(state, key, *, comparison=False):
    e = state["evidence"].get(key)
    must(
        e
        and e["status"] == "verified"
        and (e["relation"] in {"direct", "bridge", "method"} or (comparison and e["relation"] == "related"))
        and e["source"] in state["sources"]
        and readable(state["sources"][e["source"]])
        and purpose(state["sources"][e["source"]], state["brief"]) != "model"
        and complete_metadata(state["sources"][e["source"]])
        and e.get("review", {}).get("identity") == "match"
        and e["review"]["relation"] == e["relation"]
        and e.get("seal") == evidence_digest(state["sources"][e["source"]], e)
        and e["original_sha256"]
        == state["sources"][e["source"]]["files"].get(state["sources"][e["source"]].get("original")),
        "引用缺乏相应原文或独立核查。",
    )
    return e


def check_plan(state, result, candidates=()):
    """Validate a proposed dependency graph without installing unreviewed claims."""
    valid_routes = {r["id"] for r in state["routes"] if r["status"] == "viable"}
    must(result["route"] in valid_routes, "请选择本轮可行的路线。")
    claims = indexed(result["claims"], "命题")
    names = indexed(result["notation"], "记号")
    spec = state["brief"]
    inputs = assumptions(spec).keys()
    reserved = inputs | spec["cases"].keys()
    must(
        not reserved & names.keys() and not claims.keys() & (reserved | names.keys()), "记号、命题和前提 ID 发生冲突。"
    )
    targets = [k for k, c in claims.items() if c["kind"] == "target"]
    must(len(targets) == 1, "需要一个明确的目标命题。")
    target = targets[0]
    require_model(spec, claims[target]["statement"])
    if spec["target_tex"]:
        must(
            claims[target]["statement"].strip() == spec["target_tex"].strip(),
            "目标陈述与作者锁定的 target_tex 不同，不得改写目标。",
        )
    exact(claims[target]["cases"], spec["cases"], "主命题的情形")
    for c in claims.values():
        for field, allowed in (
            ("depends_on", claims.keys()),
            ("inputs", inputs | names.keys()),
            ("cases", spec["cases"].keys()),
        ):
            ids = c[field]
            must(len(ids) == len(set(ids)) and set(ids) <= allowed, f"{field} 含未声明或重复的 ID。")
        for key, use in indexed(c["uses"], "证据").items():
            item = state["evidence"][key] if key in candidates else usable(state, key)
            must(use["mode"] == item["relation"], "引用用途必须与独立核查的适用范围一致。")
            if use["mode"] == "bridge":
                must(use["bridge"] in c["depends_on"], "桥接引用需要独立的依赖引理。")
            else:
                must(not use["bridge"], "请勿混用直接引用、方法借用和桥接论证。")
    order(claims)
    must(ancestors(claims, [target]) == claims.keys(), "存在没有用于主命题的引理。")
    return claims, target, names


def plan(state, result):
    claims, target, names = check_plan(state, result)
    for c in claims.values():
        c["status"] = "pending"
    state.update(
        claims=claims, target=target, notation=names, route=result["route"], goal_status="pending", stage="prove"
    )


def invalidate(state, roots, *, gap=False):
    """Invalidate only the affected subgraph. Published versions remain historical."""
    affected = set(roots)
    for key in order(state["claims"]):
        claim = state["claims"][key]
        if key in affected or affected.intersection(claim["depends_on"]):
            affected.add(key)
            claim["status"] = "gap" if gap and key in roots else "pending"
            for field in ("receipt", "candidate", "proposal_call", "prior"):
                claim.pop(field, None)
    state.pop("prior_queue", None)
    state.pop("legacy_delivery", None)
    state.update(paper=None, delivery=None, stage="prove", goal_status="gap" if gap else "pending")
    state.pop("paper_feedback", None)
    state.pop("build", None)
    return sorted(affected)


def bindings(state, c):
    spec = state["brief"]
    original = assumptions(spec)
    inputs = {**original, **state["notation"]}
    bound = set(c["inputs"]) | (original.keys() if c["kind"] == "target" else set())
    return digest(
        dict(
            brief={
                k: spec[k]
                for k in ("topic", "goal", "target_tex", "background", "cases", "constraints", "model_tex")
                if k in spec
            },
            inputs={key: inputs[key] for key in bound},
            claim={
                key: c[key]
                for key in (
                    "id",
                    "kind",
                    "statement",
                    "inputs",
                    "cases",
                    "candidate",
                    "proposal_call",
                    "depends_on",
                    "uses",
                )
            },
            dependencies={key: state["claims"][key]["receipt"] for key in c["depends_on"]},
            sources=[usable(state, u["id"]) for u in c["uses"]],
        )
    )


def covers_model(state, audit, *, lemma=False):
    if not state["brief"].get("model_tex"):
        return True
    check = audit.get("model_check", {})
    return bool(check.get("basis", "").strip()) and (
        check.get("result") == "matches" or (lemma and check.get("result") == "supporting_only")
    )


def verify_review(review, ids, evidence_ids, cases=(), *, counterexample=False, historical=False):
    exact([r["id"] for r in review["inspected"]], ids, "独立审稿的命题")
    exact([r["id"] for r in review["sources"]], evidence_ids, "独立审稿的引文")
    exact([r["id"] for r in review["cases"]], cases, "独立审稿的情形")
    must(set(review["checks"]) == set(CHECKS), "独立审稿检查项不完整。")
    must(historical or evidence_ids or review["checks"]["citations"] != "ok", "没有登记引文时不能把引用核查判为通过。")
    must(not evidence_ids or review["checks"]["citations"] != "none", "有登记引文，须逐项核查。")
    issues = {k for k, v in review["checks"].items() if v == "issue"}
    scope = {c["assessment"] for c in review["cases"]}
    allowed = {"covered", "outside_counterexample"} if counterexample else {"covered"}
    if review["added_hypotheses"] or scope - allowed or (scope and "covered" not in scope):
        must("scope" in issues, "有未经许可的假设或情形未覆盖，不能放行。")
    required = set()
    for row in review["findings"]:
        must(row["id"] in ids, "审稿意见指向了未知命题。")
        if row["kind"] in CRITICAL:
            required.add(row["check"])
    must(
        required == issues and (review["decision"] == "clear") == (not issues),
        "审稿结论、检查项和实质异议不一致，不能放行。",
    )
    return not issues


def evidence_ids(claims):
    return sorted({use["id"] for claim in claims for use in claim["uses"]})


def verify_claims(state, ids=None):
    claims = state["claims"]
    if state.get("target") in claims:
        require_model(state["brief"], claims[state["target"]]["statement"], historical=True)
    keys_to_check = ancestors(claims, ids) if ids is not None else set(claims)
    if ids is None:
        must(
            claims and state.get("target") in claims and state["goal_status"] == "reviewed",
            "目标命题尚未通过独立数学审稿。",
        )
    for key in order(claims):
        if key not in keys_to_check:
            continue
        c = claims[key]
        receipt = c.get("receipt", {})
        must(
            c["status"] == "reviewed"
            and c.get("candidate", {}).get("outcome") == "proof"
            and receipt.get("digest") == digest([bindings(state, c), receipt.get("audit")])
            and covers_model(state, receipt["audit"], lemma=c["kind"] == "lemma")
            # Stored mathematical receipts can predate the 'none' value. Their
            # authority stops at the mathematical gate, never at attribution.
            and verify_review(receipt["audit"], [key], evidence_ids([c]), c["cases"], historical=True),
            "证明、假设或依赖版本没有对应的独立核查。",
        )


def verify_refutation(state):
    c = state["claims"].get(state.get("target"), {})
    must(c.get("status") == "refuted" and c.get("candidate", {}).get("outcome") == "counterexample", "反例尚未核查。")
    verify_claims(state, c["depends_on"])
    receipt = c.get("receipt", {})
    must(
        receipt.get("digest") == digest([bindings(state, c), receipt.get("audit")])
        and covers_model(state, receipt["audit"])
        and verify_review(
            receipt["audit"], [c["id"]], evidence_ids([c]), c["cases"], counterexample=True, historical=True
        ),
        "当前反例和适用范围没有对应的独立核查。",
    )


def candidate(state, claim, result):
    must(
        result["outcome"] in {"proof", "counterexample"}
        and result["derivation"].strip()
        and not result["issue"].strip(),
        "候选推导不能为空或同时声明未决问题。",
    )
    verify_claims(state, claim["depends_on"])
    uses = {u["id"]: u for u in claim["uses"]}
    table = indexed(result["source_map"], "文献对应表")
    exact(list(table), uses, "文献对应表")
    for k, m in table.items():
        must(m["status"] != "unavailable", "不能依赖尚未核实的证明步骤。")
        if uses[k]["mode"] == "bridge":
            must(
                m["status"] == "requires a new lemma"
                and uses[k]["bridge"] in re.findall(r"[A-Za-z0-9_-]+", m["present"]),
                "桥接必须落实到已审查的具体引理。",
            )
        elif uses[k]["mode"] == "method":
            must(m["status"] == "method rederived", "只能借用方法，需在本文自行推导。")
        else:
            must(
                m["status"] in {"available verbatim", "available after notation translation"},
                "直接引用不能依赖未声明的桥接或方法借用。",
            )
    citations = {usable(state, key)["source"] for key in uses}
    text = claim["statement"] + "\n" + result["derivation"]
    must(set(keys(CITE, text)) == citations, "候选证明中的引文与已核查证据不符。")
    must(
        {k[3:] for k in keys(REF, text) if k.startswith("cl:")} == set(claim["depends_on"]),
        r"候选证明中的 \ref{cl:命题ID} 与已核查依赖不符。",
    )
    claim.update(status="candidate", candidate=result)
    if claim["kind"] == "target":
        state["goal_status"] = "candidate"


def decide(state, claim, review, call_id):
    must(claim["status"] == "candidate" and claim.get("candidate"), "不能核准无候选证明的命题。")
    verify_claims(state, claim["depends_on"])
    counterexample = claim["candidate"]["outcome"] == "counterexample"
    must(covers_model(state, review, lemma=claim["kind"] == "lemma"), "未核实作者指定的主模型。")
    must(
        verify_review(review, [claim["id"]], evidence_ids([claim]), claim["cases"], counterexample=counterexample),
        "存在未解决的实质异议。",
    )
    outcome = "refuted" if counterexample else "reviewed"
    claim.update(
        status=outcome, receipt=dict(digest=digest([bindings(state, claim), review]), call=call_id, audit=review)
    )
    if claim["kind"] == "target":
        state["goal_status"] = outcome
