"""Resumable, headless driver. A transition commits only after all its gates pass."""

import json
import signal
import threading
from copy import deepcopy

from polya.core.errors import Problem, must
from polya.core.storage import digest
from polya.research import background, contracts, demand, editing, literature, prior_review, science
from polya.research.meter import Gateway
from polya.research.settings import model_lock, writing_rules
from polya.research.store import TERMINAL

HANDLERS = {
    "collect": literature.collect,
    "catalogue": literature.catalogue,
    "retrieve": literature.retrieve,
    "literature": literature.literature,
    "lookup": demand.resolve,
    "source_review": science.source_review,
    "explore": science.explore,
    "plan": science.plan,
    "prove": science.prove,
    "referee": science.referee,
    "prior_review": prior_review.review,
    "prior_lookup": prior_review.locate,
    "prior_source_review": prior_review.verify_source,
    "write": editing.write,
    "paper_review": editing.paper_review,
    "polish": editing.polish,
    "compile": editing.compile_paper,
}


class Step:
    def __init__(self, store, config, rev, before, interrupted):
        self.store, self.config, self.rev, self.before = store, config, rev, before
        self.stage = before["stage"]
        self.state = deepcopy(before)
        self.interrupted = interrupted
        self.gateway = Gateway(store, config, self.check)
        self.paused = ""
        self.answer_role = None
        self._rules = None

    def check(self, *, boundary=False):
        self.store.verify(self.before)
        must(self.config == self.store.config(), "运行期间配置发生变化，已暂停。请检查后 resume。", 409)
        if not self.config["tools"]["share_arxiv"] and any(
            src["origin"] == "arxiv" and src["files"] and src["allow_api"] for src in self.before["sources"].values()
        ):
            raise Problem(403, "当前检查点使用了 arXiv 原文，已停止发送。请核对 share_arxiv 或用 sync --rescan。")
        if self._rules is not None:
            must(self._rules == writing_rules(self.before["brief"]), "写作规则已改变，请检查后重试。", 409)
        if not boundary and (self.interrupted.is_set() or self.store.control()["stop"]):
            raise Problem(409, "已按请求暂停。")

    def problem(self, inputs=None):
        # Do not inherit memories, status flags, feedback, user preferences
        # about writing, or the author's verdict in a mathematical review.
        b = self.state["brief"]
        result = {
            k: b[k]
            for k in (
                "topic",
                "goal",
                "target_tex",
                "background",
                "constraints",
                "assumptions",
                "definitions",
                "notation",
                "cases",
            )
        }
        if b.get("model_tex"):
            result["model_tex"] = model_lock(b)
            if result["model_tex"] != b["model_tex"]:
                # The full condition is just as binding as the formula. Keep
                # it separate from the literal TeX required in the manuscript.
                result["model_description"] = b["model_tex"]
        if inputs is not None:
            for field in ("assumptions", "definitions", "notation"):
                result[field] = {k: v for k, v in b[field].items() if k in inputs}
        if self.stage in {"explore", "plan", "prove", "source_review", "referee", "write", "paper_review"}:
            model = demand.model_context(self)
            if model:
                result["model_context"] = model
            if self.stage != "source_review":
                references = background.collect(self.store, self.state)
                if references:
                    result["background_only"] = references
        return result

    def rules(self):
        if self._rules is None:
            self._rules = writing_rules(self.state["brief"])
        return self._rules

    def ask(self, role, key, packet, rules="", *, schema=None):
        if self.state["brief"].get("model_tex"):
            if role in {"referee", "paper_review"}:
                schema = schema or contracts.MODEL_AUDIT
                rules += "\n" + contracts.MODEL_REVIEW
            elif role in {"explore", "plan", "prove"} or (role == "write" and key != "front"):
                rules += "\n" + contracts.MODEL_RULES
        if role not in {"referee", "prior_review", "source_review", "paper_review"}:
            previous = [
                e["reason"] for e in self.state["failures"] if e.get("invalid") == role and e["stage"] == self.stage
            ]
            if previous:
                packet = dict(packet, local_checks=previous[-1:])
        prompt = (
            contracts.COMMON
            + contracts.PROMPTS[role]
            + "\n"
            + rules
            + "\n"
            + json.dumps(packet, ensure_ascii=False, sort_keys=True)
        )
        result = self.gateway.call(self.rev, role, key, prompt, schema or contracts.SCHEMAS[role])
        # All concurrent submissions in a step have the same role. A previous
        # probe or an interrupted attempt at this revision is not an answer.
        self.answer_role = role
        return result

    def pause(self, reason):
        self.paused = reason

    def stop(self, cause, reason):
        state = self.state
        state["open"].append(dict(cause=cause, reason=reason, stage=self.stage))
        state["stage"] = (
            "refuted" if cause == "refuted" else "needs_input" if cause in {"change_goal", "need_source"} else "partial"
        )

    def retry(self, tag, stage, reason):
        counts = self.state["retries"]
        counts[tag] = counts.get(tag, 0) + 1
        if counts[tag] > self.config["max_revisions"]:
            self.stop("limit", reason)
            self.state["repair"] = dict(tag=tag, stage=stage, minimum=counts[tag])
            return False
        self.state["stage"] = stage
        return True

    def execute(self):
        self.check()
        s = self.state
        if s["brief"]["missing"]:
            raise Problem(
                403, "请补全 brief.json 并核对后清空 missing，再执行 sync。\n" + "\n".join(s["brief"]["missing"])
            )
        # Check before any stage, including public retrieval or an old polish
        # checkpoint that does not otherwise request a problem packet.
        model_lock(s["brief"])
        if s.get("paper") and self.stage in {"polish", "paper_review", "compile"}:
            must(
                digest(self.rules()) == s["paper"]["rules_digest"],
                "写作技能或偏好已变化，请使用 sync --rewrite 重新写作。",
                409,
            )
        must(self.stage in HANDLERS, "未知研究阶段。", 409)
        try:
            if not literature.switch_to_exploration(s, self.config):
                HANDLERS[self.stage](self)
        except Problem as exc:
            # Structural/semantic validation failures of a returned packet are
            # retryable, unlike transport, budget or version failures.
            if exc.status not in {400, 422} or not self.answer_role:
                raise
            self.state = deepcopy(self.before)
            self.state["failures"].append(dict(stage=self.stage, invalid=self.answer_role, reason=str(exc)))
            self.retry("invalid." + self.stage, self.stage, str(exc))
        self.check(boundary=True)
        self.store.verify(self.state)
        return self.state


def can_repair(store, state):
    """Only an explicit increase after exhaustion reopens a bounded repair."""
    return bool(
        state["stage"] == "partial"
        and state.get("repair")
        and store.config()["max_revisions"] >= state["repair"]["minimum"]
    )


def run(store, max_steps=None, *, interrupted=None, on_start=None, resume=False):
    interrupted = interrupted or threading.Event()
    with store.exclusive():
        rev, state = store.load()
        # A confirmed web launch may wait for the background process to start.
        # Freeze the approved limits before signalling readiness. Step.check
        # will then detect even an external edit made in that brief interval.
        approved = None
        if store.expected is not None:
            approved = store.config()
            store.check_expected()
        if state["stage"] in TERMINAL:
            store.verify(state)
            if not resume or not can_repair(store, state):
                return state["stage"]
            repair = state.pop("repair")
            must(
                state["open"] and state["open"][-1]["cause"] == "limit" and repair["stage"] in HANDLERS,
                "返修检查点不完整。",
                409,
            )
            state["open"].pop()
            state["stage"] = repair["stage"]
            rev = store.checkpoint(state, "increased repair limit " + repair["tag"], status="ready")
        previous = {}
        if threading.current_thread() is threading.main_thread():
            for sig in (signal.SIGINT, signal.SIGTERM):
                previous[sig] = signal.signal(sig, lambda *_: interrupted.set())
        try:
            store.status("running")
            if on_start:
                on_start()
            config = approved if approved is not None else store.config()
            steps = 0
            while True:
                step = Step(store, config, rev, state, interrupted)
                state = step.execute()
                event = step.stage + " → " + state["stage"]
                rev = store.checkpoint(state, event)
                if state["stage"] in TERMINAL:
                    return state["stage"]
                steps += 1
                if step.paused or interrupted.is_set() or store.control()["stop"]:
                    store.status("paused", step.paused or "按请求暂停，已保存检查点。")
                    return "paused"
                if max_steps is not None and steps >= max_steps:
                    store.status(
                        "paused",
                        f"本次已完成指定的 {steps} 步，已保存 R{rev}。下一阶段为 {state['stage']}，恢复研究即可继续。",
                    )
                    return "paused"
        except Problem as exc:
            store.status("paused", str(exc))
            return "paused"
        except KeyboardInterrupt:
            store.status("paused", "已中断，保留最近检查点和预留。")
            return "paused"
        except Exception as exc:
            store.status("paused", f"本地执行异常（{type(exc).__name__}），请检查工作区和工程版本。")
            raise
        finally:
            for sig, old in previous.items():
                signal.signal(sig, old)
