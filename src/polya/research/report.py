"""Inspectable exports. SQLite remains the single source of truth."""

import difflib
import json
from datetime import datetime

from polya.core.errors import Problem
from polya.core.storage import digest
from polya.research import charges, graph, meter, paper, sources
from polya.research.settings import model_lock, usd


def status(store):
    rev, state = store.load()
    control = store.control()
    if control["status"] == "running" and not store.active():
        control.update(status="interrupted", reason="进程已退出，保留预留和已完成调用。请核对后 resume。")
    try:
        store.verify(state)
        if state["delivery"]:
            paper.verify_delivery(store, state)
        elif state["goal_status"] == "refuted":
            graph.verify_refutation(state)
        elif state["goal_status"] == "reviewed":
            graph.verify_claims(state)
    except Problem as exc:
        control.update(status="conflict", reason=str(exc))
    try:
        config = store.config()
        budget, provider = config["budget"], config["provider"]
    except Problem:
        budget = provider = None  # Reporting and recovery still work with an invalid config.
    return dict(
        control,
        revision=rev,
        stage=state["stage"],
        engine=state["engine"],
        topic=state["brief"]["topic"],
        goal_status=state["goal_status"],
        missing=state["brief"]["missing"],
        repair=state.get("repair"),
        claims={k: c["status"] for k, c in state["claims"].items()},
        refs=len(state.get("refs", [])),
        sources=len(state["sources"]),
        evidence=len(state["evidence"]),
        budget=budget,
        provider=provider,
        usage=meter.summary(store),
        candidate=state["paper"]["base"] if state["paper"] else None,
        delivery=state["delivery"]["base"] if state["delivery"] and control["status"] != "conflict" else None,
    )


def call_details(row):
    """A read-only view also used by CLI and exported reports."""
    item = dict(row)
    item.pop("result", None)
    for key in ("rates", "usage"):
        try:
            value = json.loads(item[key]) if item[key] else None
            item[key] = value if isinstance(value, dict) else None
        except (ValueError, TypeError):
            item[key] = None
    rates = item["rates"] or {}
    quote = rates.pop("_quote", {})
    item["provider"] = meter.provider_of(quote)
    if item["provider"] == "codex":
        timeout = quote.get("timeout_seconds")
        if type(timeout) is int and 1 <= timeout <= 86400:
            item["timeout_seconds"] = timeout
        # Old receipts contain the timestamps but not the limit. An elapsed
        # duration includes setup time and cannot establish the configured cap.
        try:
            elapsed = datetime.fromisoformat(item["finished"]) - datetime.fromisoformat(item["started"])
            if elapsed.total_seconds() >= 0:
                item["elapsed_seconds"] = int(elapsed.total_seconds())
        except (KeyError, TypeError, ValueError, OverflowError):
            pass
        if item.get("status") == "failed" and str(item.get("error", "")).startswith("Codex CLI 超时"):
            item["timed_out"] = True
        item.update(
            rates=None,
            price_source="subscription",
            reserved_usd=None,
            price_tier=None,
            reserved_price_tier=None,
            price_snapshot_version=None,
            price_url=None,
            price_checked_on=None,
            cost_breakdown=None,
        )
        return item
    # An explicitly broken quote is not a pre-versioned quote.
    if not rates or not isinstance(quote, dict):
        quote = dict(version="invalid")
    version = quote.get("version")
    item["price_snapshot_version"] = version if type(version) is int else None
    if "version" in quote and type(version) is not int:
        version = "invalid"
    item["price_source"] = quote.get("price_source")
    item["price_url"] = quote.get("price_url")
    item["price_checked_on"] = quote.get("price_checked_on")
    item["reserved_usd"] = usd(item["reserved_nano"]) if item["reserved_nano"] is not None else None
    item["price_tier"] = None
    item["reserved_price_tier"] = quote.get("reserved_price_tier")
    item["rates"], item["cost_breakdown"] = charges.audit(
        rates, version, item["usage"], item["cost_nano"], item["model"]
    )
    try:
        if item["usage"] and rates:
            item["price_tier"] = charges.price_tier(rates, item["usage"]["input_tokens"])
        if not item["reserved_price_tier"] and rates and item["cost_breakdown"]["basis"] != "unknown":
            # Before quotes recorded the reserved tier, a cross-threshold
            # estimate could reserve either tier. Don't rerun today's policy.
            inputs = item["reserved_tokens"] - item["max_output_tokens"]
            tier = charges.price_tier(rates, inputs)
            if inputs >= 0 and tier != "long":
                item["reserved_price_tier"] = tier
    except (KeyError, TypeError, ValueError, Problem):
        pass  # A partial historical record must not hide the recorded amount.
    return item


def calls(store):
    return [call_details(row) for row in store.db.execute("SELECT * FROM calls ORDER BY id")]


def dot(state):
    lines = ["digraph research {", "  rankdir=LR;"]
    for key, c in state["claims"].items():
        lines.append(f'  "claim:{key}" [label="{key} ({c["status"]})"];')
        for name in c["inputs"]:
            lines.append(f'  "input:{name}" -> "claim:{key}";')
        for name in c["depends_on"]:
            lines.append(f'  "claim:{name}" -> "claim:{key}";')
        for ref in c["uses"]:
            lines.append(f'  "evidence:{ref["id"]}" -> "claim:{key}" [label="{ref["mode"]}"];')
    return "\n".join([*lines, "}", ""])


def _evidence_order(key):
    """Match the evidence view. Stable sort preserves ties and legacy names."""
    digits = key[1:]
    if key.startswith("E") and digits.isascii() and digits.isdigit():
        digits = digits.lstrip("0")
        return 0, len(digits), digits
    return 1, 0, ""


def _provenance(s):
    """Keep a negative search result distinct from a priority claim."""
    if not s["claims"] and not s.get("prior_reviews"):
        return []
    active = {k: c["prior"]["call"] for k, c in s["claims"].items() if c.get("prior")}
    labels = {
        "elementary": "初等推导",
        "unmatched": "所查原文未见对应",
        "uncertain": "待核实",
        "known": "已有相同或更强结论",
        "extension": "实质推广",
        "adapted": "借鉴方法",
        "same": "相同结论",
        "stronger": "已有更强结果",
        "application": "使用已有结果",
        "method": "借鉴证明思路",
        "definition": "沿用定义",
        "credit": "须署引",
        "distinct": "无需署引",
    }
    lines = [
        "",
        "## 文献溯源",
        "",
        f"当前命题已核查 {len(active)} / {len(s['claims'])}。检索范围有限，未找到对应工作不能证明首创。",
    ]
    if s.get("legacy_delivery"):
        lines.append("旧版交付稿缺少逐条溯源，保留历史记录。")
    pending = [k for k in s["claims"] if k not in active]
    if pending:
        lines.append("尚未完成溯源的命题　" + "、".join(pending))
    lookups = {r["call"]: r for r in s.get("prior_lookups", [])}
    for row in s.get("prior_reviews", []):
        audit, scope = row["audit"], row["scope"]
        lookup = lookups.get(row["call"])
        current = active.get(row["claim"]) == row["call"]
        status = (
            "当前已核查"
            if current
            else "未通过"
            if row.get("blocked")
            else "本机跨页续读"
            if lookup and lookup.get("followup_of")
            else {
                "lookup": "请求补查",
                "need_source": "待补原文",
                "clear": "历史记录",
            }[audit["decision"]]
        )
        lines += [
            "",
            f"### {row['claim']}　{status}　R{row['revision']}　#{row['call']}",
            "",
            f"- 已有结果　{labels[audit['result']]}　{audit['result_basis']}",
            f"- 证明思路　{labels[audit['method']]}　{audit['method_basis']}",
            f"- 核查范围　授权参考资料 {scope['references']} 份，可读原文 {scope['originals']} 份",
        ]
        for item in scope["public"]:
            lines.append(f"  - {item['provider']}　{item['query']}　{item['count']} 条")
        comparisons = {r["id"]: r for r in audit["comparisons"]}
        for item in scope["entries"]:
            source = item["id"]
            pages = list(dict.fromkeys([*item["background"], *(m["page"] for m in item["matches"])]))
            matches = "、".join(pages) or ("未命中片段" if item["available"] else "仅有书目")
            if item.get("header"):
                matches += "　首页书目信息 " + "、".join(item["header"])
            reason = comparisons.get(source)
            detail = labels[reason["assessment"]] + "　" + reason["reason"] if reason else "待比对"
            lines.append(f"  - {source}　{matches}　{detail}")
        for credit in audit["credits"]:
            item = s["evidence"].get(credit["id"]) if current else None
            origin = f"　{item['source']}　{item['page']}　{item['locator']}" if item else ""
            lines.append(
                f"- {labels[credit['kind']]}　{credit['id']}{origin}　{credit['step']}　{credit['distinction']}"
            )
        lines.append("- 判定说明　" + audit["reason"])
        if row.get("blocked"):
            lines.append("- 未放行　" + row["blocked"])
        if lookup:
            pages = "、".join(lookup.get("windows", {}))
            if lookup.get("reused_from"):
                lines.append(f"- 同一问题复用补查 #{lookup['reused_from']} 的跨页记录。")
            label = f"本机续读（接 #{lookup['followup_of']}）" if lookup.get("followup_of") else "补查"
            lines.append(
                f"- {label}　{lookup['source']}　{lookup['query']}　{lookup['status']}　" + "、".join(lookup["ids"])
            )
            if pages:
                lines.append("- 实际研读页　" + pages)
    return lines


def markdown(s, info):
    b, u = s["brief"], info["usage"]
    progress = f"检查点 {info['revision']} · {info['status']}"
    if info["status"] != s["stage"]:
        progress += " · " + s["stage"]
    lines = ["# " + b["topic"], "", b["goal"], "", progress + " · 目标 " + s["goal_status"]]
    if info["reason"]:
        lines += ["", info["reason"]]
    if info.get("repair"):
        repair = info["repair"]
        lines += [
            "",
            f"已达到返修上限。若决定继续 {repair['tag']}，将 max_revisions 调至至少 "
            f"{repair['minimum']}，核对总预算后使用 resume。",
        ]
    codex_calls = u.get("codex_calls", 0)
    lines += [
        "",
        "独立审稿记录本轮核查结果。数学结论和版面均待作者验收。",
        "",
        f"API 调用 {u['calls'] - codex_calls} 次，估算 {u['estimated_usd']} USD，预留 {u['reserved_usd']} USD。",
    ]
    if codex_calls or info.get("provider") == "codex":
        lines += [f"Codex 订阅调用 {codex_calls} 次，已返回 {u.get('codex_tokens', 0)} tokens，不折算 API 美元。"]
    lines += [f"合计 {u['calls']} 次，已返回 {u['total_tokens']} tokens，另有 {u['unknown_calls']} 次用量未确认。"]
    if info.get("budget"):
        budget = info["budget"]
        lines += [
            f"累计上限为 {budget['max_calls']} 次、{budget['max_tokens']} tokens，API 上限为 {budget['max_usd']} USD。"
        ]
    if info["status"] == "conflict":
        lines += ["", "**当前工作区与检查点不一致。下列内容仅供历史对照。**"]
    else:
        delivered = "作者已验收" if info["status"] == "accepted" else "待验收"
        for key, label, names in (
            ("candidate", "候选稿", ["main.tex", "references.bib"]),
            ("delivery", delivered, ["main.tex", "references.bib", "main.pdf", "build.log"]),
        ):
            if info[key]:
                links = "　".join(f"[{name}](../../{info[key]}/{name})" for name in names)
                lines += ["", label + "　" + links]
    lines += [
        "",
        "[文献证据](literature.json)　[推导和复核](proofs.json)　[依赖图](dependencies.dot)　"
        "[调用账本](calls.json)　[版本历史](history.json)　[事件日志](events.json)",
    ]
    draft = s.get("paper") or {}
    if draft.get("sections"):
        title = "数学正文候选稿" if draft.get("part") == "body" else "论文目录"
        lines += ["", "## " + title, "", *[f"{n}. {name}" for n, name in enumerate(draft["sections"], 1)]]
        if draft.get("front_call"):
            lines += ["", f"正文审查 #{draft['body_review_call']}　摘要与引言 #{draft['front_call']}"]
    todo = b["missing"] + [x["reason"] for x in s["open"] if x["reason"] != info["reason"]]
    if todo:
        lines += ["", "## 待解决与待补资料", "", *["- " + a for a in todo]]
    if b["background"] or b["constraints"]:
        lines += ["", "## 背景和约束", "", b["background"], "", *["- " + a for a in b["constraints"]]]
    if b.get("model_tex"):
        lines += ["", "## 作者指定的主模型", ""]
        try:
            formula = model_lock(b)
        except Problem as exc:
            lines += [b["model_tex"], "", str(exc)]
        else:
            if formula != b["model_tex"]:
                lines += ["作者原始条件　" + b["model_tex"], ""]
            lines += ["$" + formula + "$"]
    if b["target_tex"]:
        lines += ["", "## 作者锁定的目标陈述", "", b["target_tex"]]
    for key, label in (
        ("assumptions", "假设"),
        ("definitions", "定义"),
        ("notation", "记号"),
        ("cases", "须核查的情形"),
    ):
        if b[key]:
            lines += ["", "## " + label, "", *[f"- {k}　{v}" for k, v in b[key].items()]]
    if s.get("notation"):
        lines += ["", "## 本文引入的记号", ""]
        for k, row in s["notation"].items():
            lines.append(f"- {k}　{row['meaning']}")
    focus = s.get("exploration", {})
    if focus.get("question"):
        lines += ["", "## 当前研究问题", "", focus["question"], "", "当前障碍　" + focus["obstacle"]]
    if s.get("inquiries"):
        lines += ["", "## 按需查找记录", ""]
        for query in s["inquiries"]:
            intent = "背景" if query["intent"] == "context" else "拟引用"
            phase = "规划时查找" if query.get("return_to") == "plan" else "探索时查找"
            lines += [
                f"- {phase}　{query['source']}　{intent}　{query['query']}　{query['status']}　{query['chars']} 字符　"
                + "、".join(query["ids"]),
                "  " + query["reason"],
            ]
        for recall in s.get("context_recalls", []):
            item = s["inquiries"][recall["index"]]
            lines.append(f"- R{recall['revision']}　调回历史片段　{item['source']}　{item['query']}")
    if s.get("review_queue"):
        lines += ["", "计划中待核查的引用　" + "、".join(s["review_queue"])]
    lines += ["", "## 文献与原文依据", ""]
    if s.get("refs"):
        lines.append(
            f"创建时已存入 `ref/` 的本机文件共 {len(s['refs'])} 份。"
            "文件名和校验值见 `state.json`。存入文件不会授予模型阅读权限，也不会生成引用依据。"
        )
    if not s["searches"]:
        lines.append("未执行公开检索。不能据此判断新颖性。")
    for entry in s["searches"]:
        result = entry.get("error") or "、".join(entry["ids"]) or "未返回可登记的书目"
        lines.append(f"- {entry['at']}　{entry['provider']}　{entry['query']}　{result}")
    manuscript_parts = set()
    for entry in s["literature"]:
        if entry["pages"]:
            lines.append(f"- 已读取 {entry['part']}　" + "、".join(entry["pages"]))
        proposal = entry.get("bibliography", {})
        if proposal.get("error"):
            lines.append("  " + proposal["error"])
        elif proposal.get("fields", {}).get("kind") == "local_manuscript":
            manuscript_parts.add(entry["part"])
    selected = set(s.get("catalogue", {}).get("selected", []))
    for k, src in s["sources"].items():
        needed = "必需" if src["required"] else "已选" if k in selected else "目录"
        name = src["title"] or src.get("filename", "本地原文")
        fields = [src[f] for f in ("authors", "year", "version", "doi", "url") if src[f]]
        receipt = src.get("metadata_receipt")
        if src.get("purpose") == "model":
            fields.insert(0, "只查模型与定义，不作引用")
        elif src.get("kind") == "local_manuscript" or k + ".1" in manuscript_parts:
            fields.insert(0, "本地手稿（未注明年份）")
            fields.insert(1, "书目已独立核对" if receipt and sources.complete_metadata(src) else "书目待核对")
        elif src["files"] and not sources.complete_metadata(src):
            fields.insert(0, "书目待核对")
        if receipt:
            fields.append(f"书目提取 #{receipt['reading_call']}，独立核对 #{receipt['review_call']}")
        lines += [
            "",
            f"### {k}　{name}",
            "",
            "　".join(fields),
            "",
            f"{needed}　{src['access']}　{src.get('original', '')}　{src.get('access_error', '')}".rstrip(),
        ]
    for k in sorted(s["evidence"], key=_evidence_order):
        item = s["evidence"][k]
        ref = f"原文分析 #{item['reading_call']}"
        if item.get("review_call"):
            ref += f"　独立核对 #{item['review_call']}"
        lines += [
            "",
            f"### {k}　{item['source']}　{item['page']}　{item['locator']}",
            "",
            f"{item['relation']} / {item['status']}　{ref}",
            "",
        ]
        if item["status"] == "rejected":
            lines += ["以下候选引文未能定位，不可引用。", ""]
        lines += [
            "> " + item["quote"].replace("\n", "\n> "),
            "",
            item.get("review", {}).get("reason", item.get("reason", "")),
        ]
        if item["status"] == "verified":
            if item["review"].get("definition") in {"confirmed", "continued"}:
                lines.append("- 已核实定义出处，仅用于署引，不能作为证明前提。")
            if item.get("proposed_relation"):
                lines.append(f"- 研读初判　{item['proposed_relation']}　独立核对　{item['relation']}")
            for field, label in (
                ("hypotheses", "原文假设"),
                ("conclusion", "原文结论"),
                ("proof_steps", "关键步骤"),
                ("mapping", "本文对应"),
            ):
                lines.append(f"- {label}　{item['review'][field]}")
    if s["claims"]:
        lines += ["", "## 命题和推导"]
    for k in graph.order(s["claims"]):
        c = s["claims"][k]
        lines += ["", f"### {k}　{c['status']}", "", c["statement"], ""]
        for label, ids in (
            ("前提", c["inputs"]),
            ("依赖", c["depends_on"]),
            ("情形", c["cases"]),
            ("证据", [u["id"] + " (" + u["mode"] + ")" for u in c["uses"]]),
        ):
            if ids:
                lines.append("- " + label + "　" + "、".join(ids))
        if c.get("proposal_call"):
            lines.append(
                f"- 推导 #{c['proposal_call']}"
                + (f"　独立复核 #{c['receipt']['call']}" if "receipt" in c else "　待核查")
            )
        lines += ["", c.get("candidate", {}).get("derivation", "未有可用推导。")]
    lines += _provenance(s)
    if s["routes"] or s["failures"] or s.get("exploration"):
        lines += ["", "## 路线与失败记录", ""]
        for r in s["routes"]:
            lines += [f"- {r['id']}　{r['status']}　{r['approach']}　{r['obstacle']}"]
        for f in s["failures"]:
            affected = "、".join(f.get("affected", []))
            if f.get("legacy_plan_call"):
                affected = f"旧规划记录 R{f['legacy_revision']}　#{f['legacy_plan_call']}（当时缺少已找到的背景）"
            elif f.get("plan_call"):
                affected = f"规划 #{f['plan_call']}"
            lines += ["- " + f["stage"] + "　" + affected + "　" + f["reason"]]
    if s["reviews"]:
        lines += ["", "## 独立审稿", ""]
    for r in s["reviews"]:
        lines += [f"- 检查点 {r['revision']}　#{r['call']}　{r['role']}　{r.get('id', '')}　{r['audit']['decision']}"]
        if r.get("blocked"):
            lines += ["  - 本地核查未放行。" + r["blocked"]]
        if not r["audit"]["sources"] and r["audit"]["checks"]["citations"] != "issue":
            lines.append("  - 无登记引文，本项不能确认出处。")
        for item in r["audit"].get("attributions", []):
            lines += [
                f"  - 署引核对　{item['claim']}　{item['id']}　{item['kind']}　{item['assessment']}　{item['reason']}",
                "    - 稿件原句　" + (item["passage"] or "未找到"),
            ]
        presentation = r["audit"].get("presentation")
        if presentation:
            lines += ["  - " + ("数学正文" if r.get("part") == "body" else "整稿") + "写作审查"]
            for key, label in (
                ("headings", "分节"),
                ("notation", "记号与模型"),
                ("statements", "陈述"),
                ("proofs", "证明组织"),
            ):
                lines.append(f"    - {label}　{presentation[key]}")
            for issue in presentation["issues"]:
                lines.append(f"    - 待修改　{issue['location']}　{issue['repair']}")
        model = r["audit"].get("model_check")
        if model:
            lines += [f"  - 主模型适用范围　{model['result']}　{model['basis']}"]
        for item in r["audit"]["inspected"] + r["audit"]["sources"]:
            lines += [f"  - {item['id']}　{item['reason']}"]
        for item in r["audit"]["cases"]:
            lines += [f"  - {item['id']}　{item['assessment']}　{item['reason']}"]
        for f in r["audit"]["findings"]:
            lines += [f"  - {f['id']}　{f['kind']}　{f['location']}　{f['reason']}　{f['repair']}"]
    if s["paper"] and s["paper"].get("polishing"):
        calls = "、".join("#" + str(v) for v in s["paper"]["polishing"]["calls"])
        lines += ["", f"写稿 #{s['paper']['author_call']}　润色与局部复核 {calls}"]
    if s.get("build"):
        build = s["build"]
        lines += ["", "## 编译和页面预览", "", "编译状态 " + build["status"] + "　[编译日志](build.log)"]
        lines.extend("- " + w for w in build.get("warnings", []))
        lines.extend(f"- {e['path']} 第 {e['line']} 行　{e['message']}" for e in build.get("errors", []))
        for page in build.get("pages", []):
            lines += [f"- [第 {page['page']} 页](../../{page['preview']})"]
    # Text from a citation or a model should not load remote images when the
    # author opens a Markdown preview. The JSON exports retain the exact text.
    return "\n".join(lines).replace("![", "&#33;[").replace("<", "&lt;") + "\n"


def snapshot(store):
    # Take a consistent, read-only snapshot while a runner may still be active.
    with store.mutex, store.db:
        store.db.execute("BEGIN")
        info = status(store)
        _, s = store.load(info["revision"])
        data = {
            "state": s,
            "status": info,
            "history": store.history(),
            "calls": calls(store),
            "literature": {
                k: s[k]
                for k in (
                    "sources",
                    "searches",
                    "catalogue",
                    "literature",
                    "evidence",
                    "inquiries",
                    "context_recalls",
                    "review_queue",
                    "prior_reviews",
                    "prior_lookups",
                    "prior_queue",
                    "prior_supplied",
                )
                if k in s
            },
            "proofs": {
                k: s[k]
                for k in (
                    "brief",
                    "claims",
                    "routes",
                    "reviews",
                    "prior_reviews",
                    "prior_lookups",
                    "legacy_delivery",
                    "failures",
                    "open",
                    "exploration",
                    "notation",
                    "counterexamples",
                    "target",
                    "goal_status",
                )
                if k in s
            },
            "events": [dict(row) for row in store.db.execute("SELECT * FROM events ORDER BY id")],
        }
    return data


def documents(data):
    s, info = data["state"], data["status"]
    files = {"report.md": markdown(s, info).encode(), "dependencies.dot": dot(s).encode()}
    if s.get("build"):
        files["build.log"] = s["build"]["log"].encode()
    for name, value in data.items():
        files[name + ".json"] = (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode()
    return files


def export(store):
    data = snapshot(store)
    files = documents(data)
    # A differently rendered report at the same checkpoint must not collide
    # with the previous export. Keep legacy paths when the order is unchanged.
    keys = data["state"]["evidence"]
    identity = (
        data
        if list(keys) == sorted(keys, key=_evidence_order)
        else {name: digest(content) for name, content in files.items()}
    )
    base = "reports/%06d-%s" % (data["status"]["revision"], digest(identity)[:12])
    for name, content in files.items():
        store.artifact(base + "/" + name, content)
    return str(store.root / base)


def compare(store, first, second):
    versions = []
    for rev in (first, second):
        _, state = store.load(rev)
        if state["paper"]:
            tex, bib = paper.read_draft(store, state)
            text = tex + "\n" + bib
        else:
            text = json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        versions.append(text.splitlines(True))
    return "".join(difflib.unified_diff(*versions, fromfile=str(first), tofile=str(second)))
