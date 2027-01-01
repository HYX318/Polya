"""Explicit author actions. None of these operations starts research or rewinds billing."""

import json
import os
import subprocess
import sys

from polya.core.errors import Problem, must
from polya.core.paths import ROOT
from polya.core.schema import validate
from polya.core.storage import digest, store_json
from polya.research import background, contracts, graph, literature, paper, prior_review, provenance, sources
from polya.research.settings import checked_brief, checked_settings, require_model
from polya.research.store import TERMINAL, initial, version


def refresh(state, brief):
    clean = initial(brief, state["engine"])
    for name in (
        "refs",
        "sources",
        "searches",
        "last_arxiv",
        "search_generation",
        "rejected_proofs",
        "rejected_papers",
    ):
        if name in state:
            clean[name] = state[name]
    return clean


def _expanded_search(state, config):
    if state["stage"] not in provenance.STAGES and not provenance.awaiting_source(state):
        return False
    queries, providers, scope = literature.search_plan(state, config)
    if not queries or not providers or scope == state.get("scope"):
        return False
    # Revoking access to downloaded originals also invalidates mathematical uses.
    return config["tools"]["share_arxiv"] or not any(
        doc["origin"] == "arxiv" and doc["files"] and doc["allow_api"] for doc in state["sources"].values()
    )


def sync(store, *, accept_goal=False, rewrite=False, rescan=False, proposed=None):
    with store.exclusive():
        _, s = store.load()
        before, disk = s["brief"], store.brief()
        submitted = disk if proposed is None else proposed
        unchanged_lock = isinstance(submitted, dict) and submitted.get("model_tex") == before.get("model_tex")
        after = checked_brief(submitted, legacy=unchanged_lock)
        must(s["engine"] == version(), "请先检查工程版本并运行 upgrade。")
        changed = {k for k in before.keys() | after.keys() if before.get(k) != after.get(k)}
        if not changed and disk != after and not (rewrite or rescan):
            # The author explicitly discarded an unsynced disk edit. No
            # theorem, review, checkpoint or acceptance has changed.
            store.check_expected()
            store_json(store.path("brief.json"), after, indent=2)
            return store.load()[0]
        must(
            accept_goal
            or not changed.intersection({"goal", "topic", "target_tex", "model_tex", "constraints", "cases"}),
            "目标或范围已改变，确认后用 sync --accept-goal-change。",
        )
        must(changed or rewrite or rescan, "没有改变。用 --rewrite 重写或 --rescan 重新分析来源。")
        affected = []
        previous, current = graph.assumptions(before), graph.assumptions(after)
        delta = {k for k in previous.keys() | current.keys() if previous.get(k) != current.get(k)}
        if rescan and not changed and _expanded_search(s, store.config()):
            # Only the provenance review is open. No existing premise or
            # authorisation has changed. Preserve the sealed mathematics.
            provenance.reopen(s)
            s["search_generation"] = s.get("search_generation", 0) + 1
        elif (
            rescan
            or changed - {"assumptions", "definitions", "notation", "preferences", "applied"}
            or (delta and (not s["claims"] or previous.keys() != current.keys() or s["evidence"]))
        ):
            # A source's applicability may also have changed. Re-evaluate it.
            affected = sorted(s["claims"])
            s = refresh(s, after)
            if rescan:
                s["search_generation"] = s.get("search_generation", 0) + 1
            if not store.config()["tools"]["share_arxiv"]:
                for source in s["sources"].values():
                    if source["origin"] == "arxiv" and source["files"]:
                        source["allow_api"] = False
        else:
            s.update(brief=after)
            if delta:
                s.update(open=[], retries={})
                s.pop("repair", None)
                roots = [k for k, c in s["claims"].items() if delta.intersection(c["inputs"])]
                # A change to the hypotheses always needs a new target check,
                # even if an earlier plan omitted its dependency.
                affected = graph.invalidate(s, set(roots) | {s["target"]})
            elif rewrite or (s["paper"] and s["stage"] not in {"needs_input", "refuted", "partial"}):
                graph.verify_claims(s)
                stage = s["stage"]
                if stage not in provenance.STAGES:
                    stage = "prior_review" if provenance.pending(s) else "write"
                s.update(stage=stage, paper=None, delivery=None, open=[], retries={})
                s.pop("legacy_delivery", None)
                s.pop("build", None)
                s.pop("repair", None)
        # Keep the same externally editable file used by the CLI. An interrupted
        # write between rename and checkpoint is detected as an unsynced brief.
        if disk != after:
            store.check_expected()
            store_json(store.path("brief.json"), after, indent=2)
        try:
            store.verify(s)
            return store.checkpoint(
                s, "sync " + ", ".join(sorted(changed)) + " | recheck " + ", ".join(affected), status="ready"
            )
        except Exception:
            if disk != after and store.brief() == after:
                store_json(store.path("brief.json"), disk, indent=2)
            raise


def configure(store, config):
    with store.exclusive():
        must(
            isinstance(config, dict) and ("provider" in config or store.config()["provider"] == "openai"),
            "请明确选择执行方式，不能隐式切回 API。",
        )
        store_json(store.path("config.json"), checked_settings(config), indent=2)


def accept(store, revision):
    """Author acknowledgement, scoped to the current immutable delivery only."""
    with store.exclusive():
        rev, state = store.load()
        must(
            rev == revision
            and state["stage"] == "awaiting_acceptance"
            and state["delivery"]
            and store.control()["status"] == "awaiting_acceptance",
            "只能验收当前待验收的完整交付稿。",
            409,
        )
        store.verify(state)
        must(not state.get("legacy_delivery"), "旧稿缺少文献溯源，请先用 sync --rewrite 补查后重新组稿。", 409)
        paper.verify_delivery(store, state)
        store.status("accepted", f"作者已验收检查点 {rev} 的交付稿 {state['delivery']['digest']}。")


def add_source(
    store,
    key,
    *,
    title=None,
    authors=None,
    year=None,
    version_name=None,
    url=None,
    doi=None,
    filename=None,
    required=False,
    allow_api=False,
    replace=False,
    upload=None,
    keep_file=False,
    update_required=False,
    return_id=False,
    purpose=None,
):
    with store.exclusive():
        must(purpose in (None, "", "model", "reference"), "请选择模型背景或参考文献。")
        revision, s = store.load()
        must(s["engine"] == version() and s["brief"] == store.brief(), "请先同步输入和工程版本。")
        incoming = bool(filename or upload)
        if not key and incoming and not replace:
            key = sources.local_id(s["sources"])
        previous = s["sources"].get(key, {})
        must(not replace or previous, "请指定要更新的已有文献 ID。")
        must(not previous.get("files") or replace, "已登记原文。替换或改变授权时请明确指定 --replace。")
        if replace and previous.get("files") and not incoming:
            keep_file = True
        fields = dict(title=title, authors=authors, year=year, version=version_name, url=url, doi=doi)
        for field, value in fields.items():
            if value is None:
                fields[field] = previous.get(field, "")
        receipt = previous.get("metadata_receipt")
        if incoming:
            # Never carry a reading of another file over to a replacement, even
            # if the editing form sent back the old fields unchanged.
            for field in (receipt or {}).get("fields", ()):
                if fields.get(field) == previous.get(field):
                    fields[field] = ""
            if fields["version"] == "Crossref metadata":
                fields["version"] = ""
        doc = sources.record(
            key,
            **fields,
            local_file=incoming or keep_file,
            required=required or (not update_required and previous.get("required", False)),
            allow_api=allow_api,
        )
        must(filename or upload or doc["url"] or keep_file, "缺少原文时请提供可核对的链接或 DOI。")
        if keep_file:
            must(replace and previous.get("files") and not filename and not upload, "没有可保留的原文。")
            doc.update(
                {
                    k: previous[k]
                    for k in ("original", "pages", "files", "access", "origin", "fetched", "filename")
                    if k in previous
                }
            )
            manuscript = previous.get("kind") == "local_manuscript"
            if receipt and all(doc[k] == previous[k] for k in (fields if manuscript else receipt["fields"])):
                doc["metadata_receipt"] = receipt
                if manuscript:
                    doc["kind"] = previous["kind"]
            if doc["origin"] == "arxiv":
                must(
                    not allow_api or store.config()["tools"]["share_arxiv"],
                    "请先在工具权限中允许 API 阅读下载的 arXiv 原文。",
                )
                doc["private"] = not allow_api
        elif upload:
            doc = sources.attach(store, doc, *upload)
        elif filename:
            doc = sources.local(store, doc, filename)
        use = previous.get("purpose") if purpose is None else purpose
        if use or sources.purpose(doc, s["brief"]) == "model":
            doc["purpose"] = use or "model"
        # An access request predates any reading. Keep the whole selection
        # when the author supplies one of several requested originals.
        filling = (
            s["stage"] == "retrieve"
            and key in s["catalogue"]["selected"]
            and not previous.get("files")
            and (filename or upload)
        )
        unchanged = keep_file and all(
            doc.get(k) == previous.get(k) for k in previous.keys() | doc.keys() if k not in {"added", "purpose"}
        )
        if unchanged and previous.get("purpose") == doc.get("purpose"):
            store.verify(s)
            return key if return_id else revision
        if unchanged and not s["claims"] and not s["paper"] and not s["brief"]["missing"]:
            for field in (
                "inquiries",
                "context_recalls",
                "review_queue",
                "pending_plan",
                "exploration",
                "repair",
                "catalogue",
            ):
                s.pop(field, None)
            s.update(stage="collect", open=[], retries={}, routes=[])
        elif not filling and not provenance.supplement(s, previous, doc):
            s = refresh(s, s["brief"])
        s["sources"][key] = doc
        if incoming:
            for ref in s.get("refs", []):
                if ref["sha256"] == doc["files"][doc["original"]]:
                    ref.pop("error", None)
        store.verify(s)
        revision = store.checkpoint(s, f"add-source {key}", status="ready")
        return key if return_id else revision


def remove_source(store, key):
    """Withdraw the active copy. Old revisions and their evidence remain readable."""
    with store.exclusive():
        _, s = store.load()
        must(key in s["sources"], "没有该文献。", 404)
        s = refresh(s, s["brief"])
        del s["sources"][key]
        store.verify(s)
        return store.checkpoint(s, f"remove-source {key}", status="ready")


def restore(store, revision):
    from polya.research.science import proof_key

    with store.exclusive():
        _, state = store.load(revision)
        store.verify(state)
        _, live = store.load()
        active = live["sources"]
        for key, source in state["sources"].items():
            current = active.get(key, {})
            must(
                sources.purpose(current, live["brief"]) != "model"
                or sources.purpose(source, state["brief"]) == "model",
                "当前资料仅作模型背景，不能通过恢复扩大用途。",
            )
            protected = source["origin"] == "local" or source["files"]
            must(
                not source["allow_api"]
                or not protected
                or (
                    current.get("allow_api")
                    and current.get("files") == source["files"]
                    and sources.metadata(current) == sources.metadata(source)
                ),
                "旧检查点含当前未授权的原文，不能通过恢复重新授予权限。",
            )
        # Keep negative results across branches without copying text from
        # documents that may no longer be authorised in this older version.
        for field in ("rejected_proofs", "rejected_papers", "rejected_layouts"):
            if live.get(field):
                state[field] = sorted(set(state.get(field, [])) | set(live[field]))
        rejected = {
            k
            for k, c in state["claims"].items()
            if "candidate" in c and proof_key(state, c) in state.get("rejected_proofs", [])
        }
        if state["paper"] and state["paper"]["digest"] in state.get("rejected_papers", []):
            rejected.add(state["target"])
        note = f"restore {revision}"
        if rejected:
            affected = graph.invalidate(state, rejected, gap=True)
            state["open"] = []
            state.pop("repair", None)
            state["failures"].append(
                dict(stage="restore", affected=affected, reason="相同版本已被独立审稿退回。请核对历史并修改证明。")
            )
            note += " | recheck " + ", ".join(affected)
        elif state["paper"] and state["paper"]["digest"] in state.get("rejected_layouts", []):
            state.update(stage="write", paper=None, delivery=None, open=[])
            state.pop("build", None)
            state.pop("repair", None)
            note += " | revise manuscript structure"
        return store.checkpoint(state, note, status="ready")


def amend(store, revision, claim_id, statement):
    """Change an explicit statement, never its verdict or the research goal."""
    with store.exclusive():
        rev, state = store.load()
        must(rev == revision, "检查点已改变，请先比较最新版本。", 409)
        store.verify(state)
        claim = state["claims"].get(claim_id)
        must(
            claim and statement.strip() and statement.strip() != claim["statement"].strip(),
            "请选择一条已有命题并提供不同的非空陈述。",
        )
        must(
            claim_id != state["target"] or not state["brief"]["target_tex"],
            "作者已锁定 target_tex。请修改课题并执行 sync --accept-goal-change。",
        )
        if claim_id == state["target"]:
            require_model(state["brief"], statement)
        claim["statement"] = statement.strip()
        affected = graph.invalidate(state, {claim_id})
        for key in affected:
            state["retries"].pop("proof." + key, None)
        state["open"] = []
        state.pop("repair", None)
        return store.checkpoint(state, f"amend {claim_id} | recheck " + ", ".join(affected), status="ready")


def _legacy_plan_call(store, revision, state, config):
    """Recognise only a legacy planner stop that omitted retrieved background."""
    if (
        revision < 2
        or config["literature_mode"] != "on_demand"
        or state["stage"] != "partial"
        or not state["open"]
        or state["claims"]
        or state["paper"]
        or state["delivery"]
        or state["goal_status"] != "conjecture"
        or state["brief"]["missing"]
        or any(state.get(k) for k in ("repair", "pending_plan", "review_queue", "target", "build"))
    ):
        return
    issue, exploration = state["open"][-1], state.get("exploration", {})
    if (
        issue.get("stage") != "plan"
        or issue.get("cause") != "open"
        or not exploration.get("question")
        or exploration.get("decision") != "plan"
        or exploration.get("routes") != state["routes"]
        or not any(r["status"] == "viable" for r in state["routes"])
    ):
        return
    for inquiry in state.get("inquiries", []):
        if inquiry["intent"] == "context" and inquiry["status"] == "found":
            doc = state["sources"].get(inquiry["source"])
            if (
                not doc
                or not sources.readable(doc)
                or sources.purpose(doc, state["brief"]) != inquiry["purpose"]
                or (doc["origin"] == "arxiv" and (doc.get("private") or not config["tools"]["share_arxiv"]))
            ):
                return
    # A restore, manual edit or subsequent upgrade is never a new planning failure.
    call = store.db.execute(
        """
        SELECT a.id, a.result FROM checkpoints c
        JOIN checkpoints p ON p.revision=c.revision-1 AND p.engine=c.engine
        JOIN calls a ON a.revision=p.revision
        WHERE c.revision=? AND c.engine=? AND c.event='plan → partial' AND c.stage='partial'
          AND p.stage='plan' AND a.role='plan' AND a.subject='graph'
          AND a.status='ok' AND a.cost_nano IS NOT NULL
        ORDER BY a.id DESC LIMIT 1""",
        (revision, state["engine"]),
    ).fetchone()
    if not call:
        return
    _, previous = store.load(revision - 1)
    if previous != dict(state, stage="plan", open=state["open"][:-1]):
        return
    try:
        plan = json.loads(call["result"])
    except (TypeError, ValueError):
        raise Problem(409, "无法还原规划调用，保留原检查点。") from None
    store.check_call(call["id"], "plan", "graph", plan)
    try:
        validate(plan, contracts.SCHEMAS["plan"])  # The new on-demand schema has extra required fields.
    except ValueError:
        return
    if plan["decision"] != "open" or plan["claims"] or plan["reason"] != issue["reason"]:
        return
    if background.collect(store, state):
        return call["id"]


def _refresh_template(store, revision, state):
    """Retain the exact article fragments and review the new file as a draft."""
    old = state["paper"]
    if not old or old.get("part") not in {"body", "article", "compact"}:
        return False
    if state["stage"] not in {"paper_review", "polish", "compile"}:
        # A rejected manuscript still owes a revision. A reviewed body
        # awaiting its introduction gets the new template at composition.
        return False
    if (
        state.get("paper_feedback")
        or old["digest"] in state.get("failed_builds", {})
        or old["digest"] in state.get("rejected_papers", [])
        or old["digest"] in state.get("rejected_layouts", [])
    ):
        return False
    tex, bib = paper.read_draft(store, state)
    updated = paper.current_template(tex)
    if updated == tex:
        return False
    graph.verify_claims(state)
    paper.check_document(state, updated)
    draft = paper.derived_draft(store, revision, updated, bib, "draft", old)
    draft["template_parent"] = old["digest"]
    state.update(paper=draft, stage="paper_review", delivery=None)
    state.pop("build", None)
    store.verify(state)
    return True


def upgrade(store):
    """Test the local checkout, never load Python from a research workspace."""
    with store.exclusive():
        revision, state = store.load()
        engine = version()
        must(state["engine"] != engine, "已经使用当前工程版本。")
        env = {k: os.environ[k] for k in ("PATH", "HOME", "TMPDIR", "LANG") if k in os.environ}
        env.update(OPENAI_API_KEY="", PYTHONDONTWRITEBYTECODE="1")
        result = subprocess.run(
            [sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests", "-t", "."], cwd=ROOT, env=env
        )
        must(not result.returncode and engine == version(), "测试未通过或测试期间源码改变，保留旧版本。")
        config = store.config()
        old_engine = state["engine"]
        state["engine"] = store.archive_engine()
        # Earlier snapshots identified previews by a hash prefix in the name.
        # Check that prefix before adopting the complete checksum.
        for page in state.get("build", {}).get("pages", []):
            if "sha256" not in page:
                checksum = digest(store.path(page["preview"]).read_bytes())
                must(page["preview"].endswith("-" + checksum[:12] + ".png"), "旧版页面预览已改变。", 409)
                page["sha256"] = checksum
        store.verify(state)
        if state.get("delivery") and state["stage"] == "awaiting_acceptance":
            # An engine upgrade never edits, accepts, or reopens an existing delivery.
            control = store.control()
            if provenance.pending(state) and "attributions" not in state["paper"]["math"]["audit"]:
                paper.verify_paper(state, historical=True)
                state["legacy_delivery"] = state["delivery"]["digest"]
            new_revision = store.checkpoint(state, "tested upgrade | preserved delivery")
            if control["status"] == "accepted":
                store.status("accepted", control["reason"])
            return new_revision
        plan_call = _legacy_plan_call(store, revision, dict(state, engine=old_engine), config)
        sources.mark_models(state)
        if plan_call is not None:
            state["failures"].append(dict(state["open"].pop(), legacy_plan_call=plan_call, legacy_revision=revision))
            state["stage"] = "plan"
            return store.checkpoint(
                state,
                "tested upgrade | restored background → plan",
                status="paused",
                reason="旧规划未收到已查到的背景片段。已保留原记录，恢复研究后会带上片段重新规划。",
            )
        if literature.switch_to_exploration(state, config):
            return store.checkpoint(
                state,
                "tested upgrade | on_demand → explore",
                status="paused",
                reason="已保留文献和调用记录。恢复后先探索课题，只按明确需要查找资料。",
            )
        reopened = literature.recover_manuscripts(store, state)
        if reopened:
            return store.checkpoint(
                state,
                "tested upgrade | source_review " + ", ".join(reopened),
                status="paused",
                reason=f"已恢复 {len(reopened)} 条无年份手稿候选，待独立核对。",
            )
        old_paper, old_stage = state["paper"], state["stage"]
        if prior_review.recover(store, revision, state):
            row = state["prior_lookups"][-1]
            return store.checkpoint(
                state,
                "tested upgrade | local continuation → prior_lookup",
                status="paused",
                reason=f"已定位 {row['source']} 跨页原文。恢复后将续读 {'、'.join(row['windows'])}，独立核对定义出处。已保留证明、旧稿及原核查记录。",
            )
        if (
            state["goal_status"] == "reviewed"
            and old_stage in {"write", "paper_review", "polish", "compile"}
            and provenance.pending(state)
        ):
            graph.verify_claims(state)
            # Old candidate bytes and the ledger stay accessible through version history.
            # A successful old mathematical review cannot certify new attribution checks.
            state.update(stage="prior_review", delivery=None)
            if old_paper and old_paper.get("part"):
                old_paper.pop("math", None)
            else:
                state["paper"] = None
                state.pop("paper_feedback", None)
            state.pop("build", None)
            state["retries"].pop("manuscript", None)
            return store.checkpoint(
                state,
                "tested upgrade | prior_review",
                status="paused",
                reason="已保留已审查的推导和旧稿。恢复后逐条核查已有结果和证明思路，再按核实的署引要求组稿。",
            )
        if (
            old_paper
            and not old_paper.get("part")
            and state["goal_status"] == "reviewed"
            and state["stage"] in {"write", "paper_review", "polish", "compile"}
        ):
            # Rebuild presentation, never edit old bytes or reissue proof receipts.
            graph.verify_claims(state)
            state.update(stage="write", paper=None, delivery=None)
            state.pop("build", None)
            state.pop("paper_feedback", None)
            state["retries"].pop("manuscript", None)
            return store.checkpoint(
                state,
                "tested upgrade | recompose mathematical body",
                status="paused",
                reason="已保留复核过的命题、旧稿及账本。恢复后从数学正文重新组稿并独立审查。",
            )
        if old_stage in provenance.STAGES:
            return store.checkpoint(
                state,
                "tested upgrade | preserve attribution review",
                status="paused",
                reason="已保留文献溯源进度。请核对模型与预算后恢复。",
            )
        if _refresh_template(store, revision, state):
            return store.checkpoint(
                state,
                "tested upgrade | refresh article template",
                status="paused",
                reason="仅更新了论文排版模板，保留旧稿、正文、参考文献与命题记录。恢复后独立审查新版。",
            )
        if state["paper"] and state["stage"] not in {"partial", "refuted", "needs_input", "write"}:
            state.update(stage="paper_review", delivery=None, open=[])
            state["paper"].pop("math", None)
            state.pop("build", None)
        control = store.control()
        if control["status"] in {"paused", "interrupted"} and state["stage"] not in TERMINAL:
            reason = control["reason"] or "已保留暂停检查点，请核对后恢复。"
            if state["stage"] == "write":
                reason = "已保留写作检查点和修改意见。请核对执行方式、模型与预算后恢复。"
            elif state["stage"] != old_stage:
                reason = "升级后需要重新独立审查当前稿件。请核对后恢复。"
            return store.checkpoint(state, "tested upgrade", status="paused", reason=reason)
        return store.checkpoint(state, "tested upgrade", status="ready")
