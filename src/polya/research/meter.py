"""One budgeted model gateway for research, including the existing polishing loop."""

import json
import re
import time
from collections import Counter, defaultdict

from polya.core.errors import Problem, must
from polya.core.schema import validate
from polya.core.storage import digest, encode, now
from polya.providers import openai_api
from polya.research import charges, model_catalog, subscription
from polya.research.charges import cost, metered, price_tier
from polya.research.pricing import PRICING, STANDARD_PRICES
from polya.research.settings import (
    credentials,
    effective_price,
    model_for,
    nanodollars,
    price_issue,
    usd,
)


def reservation(rates, inputs, outputs, *, reserve_writes=True):
    """Cover the upper bound in every reachable tier, even with custom prices."""
    # No reads are guaranteed. Responses uses 30m implicit writes where supported.
    # This gateway never requests 12h retention or explicit breakpoints.
    candidates = [inputs]
    if price_tier(rates, inputs) == "long":
        candidates.append(rates["long_threshold"])
    return max(
        (cost(rates, n, outputs, write_30m=n if reserve_writes else 0), price_tier(rates, n)) for n in candidates
    )


def provider_of(quote):
    # Older immutable API records predate the provider field. The provider is
    # captured alongside the reservation, never inferred from today's config.
    return "codex" if isinstance(quote, dict) and quote.get("provider") == "codex" else "openai"


def totals(store):
    counts, roles = Counter(), defaultdict(Counter)
    with store.mutex:
        rows = store.db.execute("SELECT role,usage,cost_nano,reserved_nano,reserved_tokens,rates FROM calls")
        for row in rows:
            item = Counter(calls=1)
            if row["cost_nano"] is not None:
                item.update(json.loads(row["usage"]))
                item["cost_nano"] = row["cost_nano"]
            else:
                item.update(unknown_calls=1, reserved_nano=row["reserved_nano"], reserved_tokens=row["reserved_tokens"])
            try:
                rates = json.loads(row["rates"] or "{}")
            except (ValueError, TypeError):
                rates = {}
            if isinstance(rates, dict) and provider_of(rates.get("_quote")) == "codex":
                item.update(codex_calls=1, codex_tokens=item["total_tokens"])
            counts.update(item)
            roles[row["role"]].update(item)
    return counts, roles


def summary(store):
    def view(counter):
        return {
            **counter,
            "calls": counter["calls"],
            "total_tokens": counter["total_tokens"],
            "codex_calls": counter["codex_calls"],
            "codex_tokens": counter["codex_tokens"],
            "estimated_usd": usd(counter["cost_nano"]),
            "reserved_usd": usd(counter["reserved_nano"]),
            "unknown_calls": counter["unknown_calls"],
        }

    total, by_role = totals(store)
    return dict(view(total), by_role={k: view(v) for k, v in by_role.items()})


def within(count, limits, tokens, price, label, *, settled=False):
    needed = dict(
        max_calls=count["calls"] + (0 if settled else 1),
        max_tokens=count["total_tokens"] + count["reserved_tokens"] + tokens,
        max_usd=count["cost_nano"] + count["reserved_nano"] + (price or 0),
    )
    for key, n in limits.items():
        if key == "max_usd" and price is None:
            continue
        bound = nanodollars(n) if key == "max_usd" else n
        if needed[key] > bound:
            amount = usd(needed[key]) if key == "max_usd" else needed[key]
            note = "已计入用量及未确认预留" if settled else "本次预留后需"
            raise Problem(
                402, f"{label} {key} 预算不足，{note} {amount}，上限 {n}。请核对用量及 config.json 后 resume。"
            )


def check_subscription(config):
    """No prompt or research data goes to model discovery. A cache is never proof of access."""
    subscription.check_login()
    catalog = model_catalog.discover(provider="codex")
    if catalog["cli_source"] != "live":
        # discover() maps provider failures to local, non-sensitive notices.
        hint = (catalog.get("notices") or ["请检查 ChatGPT 登录和网络后恢复。"])[0]
        raise Problem(403, "未能核对 Codex 订阅目录，本次未发起模型调用。" + hint)
    choices = {r["id"]: r["efforts"] for r in catalog["models"] if r["cli"]}
    for role in ("write", "referee"):
        model, effort = model_for(config, role)
        must(
            model in choices and (not effort or effort in choices[model]),
            f"Codex 订阅目录未列出 {model} 或所选推理级别。请在「模型与预算」重新选择。",
            403,
        )
    exhausted = [
        r["resets_at"]
        for r in catalog.get("subscription_limits", [])
        if r["used_percent"] >= 100 and r["resets_at"] > time.time()
    ]
    if exhausted:
        reset = time.strftime("%Y-%m-%d %H:%M %Z", time.localtime(max(exhausted)))
        raise Problem(429, f"Codex 订阅用量已达上限。预计 {reset} 重置，届时请手动恢复。")


class Gateway:
    """One explicit transport per run. No fallback, including on interruption."""

    def __init__(self, store, settings, check):
        self.store, self.settings, self.check = store, settings, check
        self.completed = {}
        self.provider = settings.get("provider", "openai")
        must(self.provider in ("openai", "codex"), "未知的研究执行方式。", 403)
        self.subscription_checked = False

    def _limits(self, role, tokens=0, price=None, *, settled=False):
        total, roles = totals(self.store)
        within(total, self.settings["budget"], tokens, price, "累计", settled=settled)
        within(roles[role], self.settings["stage_budgets"].get(role, {}), tokens, price, role, settled=settled)

    def call(self, revision, role, subject, prompt, schema, *, per_request=None):
        self.check()
        codex = self.provider == "codex"
        must(not codex or (role != "probe" and per_request is None), "请在 API 模式使用连通测试。", 403)
        model, effort = model_for(self.settings, role)
        output = self.settings["stage_output_tokens"].get(role, self.settings["max_output_tokens"])
        # Preserve existing API replay keys. CLI output limits only size the
        # reservation, so increasing a cap can reuse an already completed turn.
        fingerprint = digest(
            ["codex", prompt, schema, model, effort] if codex else [prompt, schema, model, effort, output]
        )
        db = self.store.db
        # Only text and strict JSON are sent. Reserve a conservative byte-based estimate
        # including schema framing. The service's actual token counts supersede it.
        inputs = len(encode([prompt, schema, model, role, effort]).encode()) + 1024
        with self.store.mutex, db:
            # Recovery within the SAME checkpoint only. A later independent review
            # always makes a fresh request, even for an identical manuscript.
            row = db.execute(
                "SELECT id,result,result_digest FROM calls WHERE revision=? AND role=? AND subject=? "
                "AND fingerprint=? AND status='ok' ORDER BY id DESC LIMIT 1",
                (revision, role, subject, fingerprint),
            ).fetchone()
            if row:
                if codex:
                    self._limits(role, settled=True)
                must(row["result_digest"] == digest(row["result"].encode()), "已保存的模型结果已改变。", 409)
                result = json.loads(row["result"])
                validate(result, schema)
                self.completed[role, subject] = row["id"]
                return result
            if codex:
                self._limits(role, inputs + output)
                if not self.subscription_checked:
                    check_subscription(self.settings)
                    self.check()
                    self.subscription_checked = True
                rates, reserve = {}, 0
                quote = dict(
                    provider="codex", price_source="subscription", timeout_seconds=self.settings["timeout_seconds"]
                )
            else:
                credentials()
                rates, source = effective_price(self.settings, model)
                issue = price_issue(model, rates)
                must(not issue, issue, 403)
                require_writes = model in PRICING["write_models"]
                writes = model not in STANDARD_PRICES or require_writes
                rates = charges.snapshot(rates, writes=writes)
                reserve, tier = reservation(rates, inputs, output, reserve_writes=writes)
                if per_request:
                    within(Counter(), per_request, inputs + output, reserve, "单次")
                self._limits(role, inputs + output, reserve)
                quote = dict(provider="openai", version=charges.VERSION, price_source=source, reserved_price_tier=tier)
                if source == "standard":
                    quote.update(price_url=PRICING["url"], price_checked_on=PRICING["checked_on"])
            call_id = db.execute(
                "INSERT INTO calls (revision,role,subject,fingerprint,model,effort,started,status,"
                "max_output_tokens,reserved_tokens,reserved_nano,rates) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    revision,
                    role,
                    subject,
                    fingerprint,
                    model,
                    effort,
                    now(),
                    "inflight",
                    output,
                    inputs + output,
                    reserve,
                    encode(dict(rates, _quote=quote)),
                ),
            ).lastrowid

        # Commit reservation BEFORE doing I/O. An unconfirmed request remains charged
        # against all caps, even after a crash, cancellation, or checkpoint restore.
        def record(info):
            if codex:
                usage, price = charges.normalized_usage(info), 0
            else:
                usage, price = metered(info["usage"], rates, require_writes=require_writes)
            if usage is not None:
                with self.store.mutex, db:
                    db.execute(
                        "UPDATE calls SET usage=?,cost_nano=?,response_id=?,returned_model=? WHERE id=?",
                        (
                            encode(usage),
                            price,
                            None if codex else info["response_id"],
                            None if codex else info["model"],
                            call_id,
                        ),
                    )

        try:
            options = dict(
                model=model, reasoning_effort=effort, timeout=self.settings["timeout_seconds"], on_usage=record
            )
            if codex:
                result, usage = subscription.call(role, prompt, schema, **options)
                actual, amount = charges.normalized_usage(usage), 0
                must(actual is not None, "Codex 未返回有效用量，已保留本次 token 预留。", 502)
            else:
                result, usage = openai_api.responses_call(
                    role, prompt, schema, web_search=False, max_output_tokens=output, **options
                )
                actual, amount = metered(usage or {}, rates, require_writes=require_writes)
                must(actual is not None, "API 未返回完整用量，保留本次预留。请检查计量后 resume。", 502)
                must(
                    actual["total_tokens"] <= inputs + output and amount <= reserve,
                    "实际用量超过本次估算，已停止继续派单。请核对价格和用量。",
                    402,
                )
            validate(result, schema)
        except Exception as exc:
            # Do not copy arbitrary provider messages, responses, or credentials to logs.
            status = re.search(r"^OpenAI API 返回 HTTP (\d{3})", str(exc))
            hint = {
                "400": "请核对模型、推理级别、输出上限和结构化输出支持。",
                "401": "请检查 API 凭证。",
                "403": "请检查项目权限。",
                "404": "请检查模型 ID 和权限。",
                "429": "请检查额度和速率限制。",
            }
            if status and not codex:
                reason = f"OpenAI API HTTP {status[1]}。" + hint.get(status[1], "请核对服务状态。")
            elif isinstance(exc, Problem):
                reason = exc.message
            elif isinstance(exc, ValueError):
                reason = "模型返回的结构不符合要求。"
            elif codex:
                reason = "Codex 订阅请求未完成。请检查本机 CLI 和网络，确认后恢复。"
            else:
                reason = "OpenAI API 请求中断或未完成。请检查网络、权限、输出上限和服务状态。"
            with self.store.mutex, db:
                db.execute("UPDATE calls SET status='failed',finished=?,error=? WHERE id=?", (now(), reason, call_id))
            if isinstance(exc, ValueError) and role in {"polish", "polish_review"}:
                raise ValueError(reason) from None
            raise Problem(502, reason) from None
        with self.store.mutex, db:
            db.execute(
                "UPDATE calls SET status='ok',finished=?,result=?,result_digest=?,usage=?,cost_nano=? WHERE id=?",
                (now(), encode(result), digest(result), encode(actual), amount, call_id),
            )
            self.completed[role, subject] = call_id
        if codex:
            # CLI may include its own instructions and cannot cap generation
            # exactly. Commit valid work before pausing on an overrun.
            with self.store.mutex:
                self._limits(role, settled=True)
        return result
