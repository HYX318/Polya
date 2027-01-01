"""Exercise the full research workflow using only local model and network fixtures."""

import json
import os
import re
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from polya.core.storage import store_json
from polya.research import contracts, graph, manage, report, settings, workflow
from polya.research.store import Store, create

from tests.fixtures.polish import SKILL, accepted_review

TEXT = "Synthetic Note\nA. Example, 2020, version 1\n\fLemma 1. The sum of two even integers is even.\n"
FACT = dict(
    page="text:2",
    locator="Lemma 1",
    quote="The sum of two even integers is even.",
    hypotheses="even integer inputs",
    conclusion="even sum",
    proof_steps="factor out two",
    mapping="apply to the same input twice",
    relation="direct",
)
BRIEF = dict(
    settings.brief(
        "Parity",
        "Check whether doubling an even integer preserves parity.",
        constraints=["Use the integer convention."],
    ),
    assumptions={"A": "The integer n is even."},
    cases={"Z": "Include zero."},
    preferences="STYLE_SENTINEL",
)
TARGET = dict(
    id="T",
    kind="target",
    statement="If $n$ is even, then $2n$ is even.",
    purpose="AUTHOR_SELF_EVALUATION",
    inputs=["A"],
    depends_on=[],
    uses=[],
    cases=["Z"],
)
RULES = dict(skill=SKILL, preferences="STYLE_SENTINEL")
DRAFT = "It is clear that $2n$ is even."
POLISHED = "Thus $2n$ is even."
PROOF = "By the definition of parity, " + DRAFT
USAGE = dict(
    input_tokens=30,
    output_tokens=10,
    total_tokens=40,
    input_tokens_details={"cached_tokens": 10},
    output_tokens_details={"reasoning_tokens": 5},
)


def config():
    rates = dict(input="2", cached_input="1", output="4")
    data = settings.default_settings()
    # The original end-to-end fixtures exercise the opt-in exhaustive pipeline.
    data.update(
        literature_mode="exhaustive",
        model="test-writer",
        review_model="test-reader",
        reasoning_effort="high",
        review_reasoning_effort="low",
        budget=dict(max_calls=80, max_tokens=1000000, max_usd="5"),
        prices_per_million={"test-writer": rates, "test-reader": rates},
    )
    return data


def review(packet, *, kind=None, decision="revise", message="GAP_SENTINEL", key=None):
    result = dict(
        checks={k: "ok" for k in contracts.CHECKS},
        decision="clear",
        findings=[],
        cases=[dict(id=k, assessment="covered", reason="Check the zero input.") for k in packet.get("case_ids", [])],
        added_hypotheses=[],
        inspected=[dict(id=k, reason="Factor out two.") for k in packet["inspect_ids"]],
        sources=[dict(id=k, reason="Matched the source.") for k in packet["source_ids"]],
    )
    if not packet["source_ids"]:
        result["checks"]["citations"] = "none"
    if "attribution_plan" in packet:
        result["attributions"] = []
        for row in packet["attribution_plan"]:
            passage = next(
                (
                    line
                    for line in packet["manuscript"].splitlines()
                    if re.search(r"\\cite(?:\[[^\]]*\])?\{" + re.escape(row["source"]) + r"\}", line)
                ),
                "",
            )
            result["attributions"].append(
                dict(
                    claim=row["claim"],
                    id=row["id"],
                    kind=row["kind"],
                    passage=passage,
                    assessment="accurate",
                    reason="The cited step is identified.",
                )
            )
    if packet.get("part") in {"body", "article"}:
        result["presentation"] = dict(
            headings="Grouping follows the integer argument.",
            notation="The integer is fixed before the result.",
            statements="The parity assumption is explicit.",
            proofs="The multiple of two is displayed.",
            issues=[],
        )
    if kind:
        if kind in graph.CRITICAL:
            result["checks"]["inference"] = "issue"
            result["decision"] = decision
        result["findings"].append(
            dict(
                id=key or packet["inspect_ids"][0],
                check="inference",
                kind=kind,
                location="first equality",
                reason=message,
                repair="Explain the equality.",
            )
        )
    return result


class OfflineCase(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.home = self.base / "synthetic"
        self.source_file = self.base / "note.txt"
        self.source_file.write_text(TEXT)
        self.config = config()
        self.create()
        self.requests = []
        self.queue = {}
        self.patched = []
        self.on_call = None
        self.patch_env = patch.dict(os.environ, dict(OPENAI_API_KEY="secret-synthetic-token", POLYA_PROVIDER="codex"))
        self.patch_env.start()
        self.addCleanup(self.patch_env.stop)
        self.post = self.mock("polya.providers.openai_api._post", side_effect=self.transport)
        self.codex = self.mock("polya.providers.codex.executable_call", side_effect=AssertionError("subscription used"))
        self.network = self.mock("polya.research.sources.fetch", side_effect=AssertionError("unexpected web search"))
        self.mock("polya.research.workflow.writing_rules", return_value=RULES)

    def mock(self, target, **kwargs):
        p = patch(target, **kwargs)
        self.addCleanup(p.stop)
        return p.start()

    def create(self):
        create(self.home, deepcopy(BRIEF), self.config)
        self.store = Store(self.home)
        self.addCleanup(self.store.db.close)

    def configure(self, **overrides):
        self.config.update(overrides)
        store_json(self.home / "config.json", self.config)

    def add(self, **kwargs):
        values = dict(
            title="Synthetic Note",
            authors="A. Example",
            year="2020",
            version_name="v1",
            filename=self.source_file,
            allow_api=True,
        )
        manage.add_source(self.store, "Note", **dict(values, **kwargs))

    def state(self):
        return self.store.load()[1]

    def roles(self):
        return [role for role, packet, body in self.requests]

    def run_job(self, expected="paused", steps=None):
        outcome = workflow.run(self.store, steps)
        self.assertEqual(outcome, expected, (report.status(self.store), self.state()["failures"]))
        self.codex.assert_not_called()
        return self.state()

    def transport(self, key, body, cancelled, timeout):
        spec = body["text"]["format"]
        role = spec["name"]
        packet = json.loads(body["input"].splitlines()[-1]) if role != "probe" else {}
        self.requests.append((role, packet, body))
        if self.on_call:
            self.on_call(role, packet)
        if self.queue.get(role):
            value = self.queue[role].pop(0)
            if isinstance(value, BaseException):
                raise value
            if isinstance(value, tuple):
                return value
            result = value(packet, spec["schema"]) if callable(value) else value
        else:
            result = self.reply(role, packet, spec["schema"])
        item = dict(type="message", role="assistant", content=[dict(type="output_text", text=json.dumps(result))])
        return 200, dict(
            status="completed",
            id=f"resp_{len(self.requests)}",
            model=body["model"] + "-snapshot",
            output=[item],
            usage=USAGE,
        )

    def reply(self, role, packet, schema):
        if role == "catalogue":
            return dict(summary="metadata only", selected=list(packet["catalogue"]))
        if role == "literature":
            return dict(summary="COVERAGE_SENTINEL", evidence=[FACT] if packet["pages"] else [])
        if role == "source_review":
            return dict(
                identity="match",
                relation="direct",
                reason="SOURCE_VERDICT_SENTINEL",
                **({"definition": "absent"} if schema and "definition" in schema["properties"] else {}),
                **{k: FACT[k] for k in ("hypotheses", "conclusion", "proof_steps", "mapping")},
            )
        if role == "explore":
            return dict(
                special_cases=["zero"],
                counterexamples=[],
                decision="plan",
                reason="test",
                requests=[],
                routes=[dict(id="R", status="viable", approach="ROUTE_SENTINEL", obstacle="none")],
            )
        if role == "plan":
            uses = [dict(id=e["id"], mode=e["relation"], bridge="") for e in packet["evidence"]]
            result = dict(route="R", notation=[], claims=[dict(TARGET, uses=uses)], decision="prove", reason="simple")
            if "intent" in schema["properties"]:
                result.update(requests=[], query="", intent="none")
            return result
        if role == "prove":
            uses = packet["claim"]["uses"]
            citation = packet["evidence"][0]["source"]["id"] if uses else ""
            proof = (
                r"By Lemma 1 of \cite{" + citation + r"}, $n+n$ is even. " if uses else r"We have $2n=2\cdot n$. "
            ) + DRAFT
            if packet["revisions"]:
                proof = (
                    "The definition applies with $k=n$. "
                    if len(packet["revisions"]) == 1
                    else "Here $n$ is an integer and $2n$ is twice this integer. "
                ) + proof
            if packet["claim"]["depends_on"]:
                proof += " See " + " and ".join(r"\ref{cl:" + k + "}" for k in packet["claim"]["depends_on"]) + "."
            return dict(
                outcome="proof",
                derivation=proof,
                issue="",
                source_map=[
                    dict(
                        id=u["id"],
                        source_item="Lemma 1",
                        role="parity",
                        present="two copies",
                        status="available verbatim",
                    )
                    for u in uses
                ],
            )
        if role == "prior_review":
            uses = packet["claim"]["uses"]
            methods = {u["id"] for u in uses if u["mode"] == "method"}
            credited = {x["source"]["id"] for x in packet["originals"] if x["id"] in {u["id"] for u in uses}}
            return dict(
                result="elementary",
                result_basis="The result follows from the definition of even.",
                method="adapted" if methods else "elementary",
                method_basis="Factor out the common two.",
                comparisons=[
                    dict(
                        id=k,
                        assessment="credit" if k in credited else "distinct",
                        reason="Compared the parity hypotheses.",
                    )
                    for k in packet["compare_ids"]
                ],
                credits=[
                    dict(
                        id=u["id"],
                        kind="method" if u["id"] in methods else "application",
                        step="factor out two",
                        distinction="Apply to two equal inputs.",
                    )
                    for u in uses
                ],
                decision="clear",
                source="",
                query="",
                reason="Checked the supplied sources only.",
            )
        if role in {"paper_review", "referee"}:
            return review(packet)
        if role == "write":
            if packet.get("part") == "front":
                return dict(
                    abstract="Doubling preserves parity for even integers.", introduction="We consider even integers."
                )
            if packet.get("part") == "body":
                lemmas = [c["id"] for c in packet["claims"] if c["kind"] == "lemma"]
                return dict(
                    title="A synthetic parity test",
                    setting="Let $n$ be an integer.",
                    preliminaries=[],
                    sections=[dict(title="Preliminary results", lead="", lemmas=lemmas)] if lemmas else [],
                    discussion="",
                    claims=[
                        dict(id=c["id"], statement=c["statement"], proof=c["derivation"]) for c in packet["claims"]
                    ],
                )
            return dict(
                title="A synthetic parity test",
                abstract="Doubling preserves parity for even integers.",
                introduction="We consider even integers.",
                setting="Let $n$ be an integer.",
                claims=[dict(id=c["id"], statement=c["statement"], proof=c["derivation"]) for c in packet["claims"]],
                discussion="",
            )
        if role == "polish":
            return dict(
                edits=[
                    dict(id=t["id"], text=t["text"].replace(DRAFT, POLISHED))
                    for t in packet["targets"]
                    if DRAFT in t["text"]
                ]
            )
        if role == "polish_review":
            return accepted_review(packet, schema)
        if role == "probe":
            return {"status": "ok"}
        self.fail("Unknown role " + role)
