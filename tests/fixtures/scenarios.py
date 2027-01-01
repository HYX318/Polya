"""Shared replies for model selection, paper planning and literature checks."""

from tests.fixtures.research import FACT, TARGET, review


def focus(source="", query="Lemma 1", intent="citation"):
    return dict(
        question="Does doubling preserve parity for even inputs?",
        obstacle="The zero case.",
        routes=[dict(id="R", status="viable", approach="Factor out two.", obstacle="Check zero.")],
        decision="lookup" if source else "plan",
        reason="FOCUS_REASON",
        requests=[source] if source else [],
        query=query if source else "",
        intent=intent if source else "none",
        special_cases=["zero"],
        counterexamples=[],
    )


def propose(*ids):
    uses = [dict(id=key, mode="direct", bridge="") for key in ids]
    return dict(
        route="R",
        notation=[],
        claims=[dict(TARGET, uses=uses)],
        decision="prove",
        reason="PLAN_REASON",
        requests=[],
        query="",
        intent="none",
    )


def reading(**overrides):
    bib = dict(title="Synthetic Note", authors=["A. Example"], year="2020", version="version 1", doi="")
    return dict(summary="READING_SENTINEL", evidence=[FACT], bibliography=dict(bib, **overrides))


BASIS = "SCOPE_CHECK_SENTINEL"


def audited(packet, verdict="matches"):
    return dict(review(packet), model_check=dict(result=verdict, basis=BASIS))


TOKENS = dict(input_tokens=42, cached_input_tokens=20, output_tokens=17, total_tokens=59)
PICKER = [
    dict(model="test-writer", supportedReasoningEfforts=[dict(reasoningEffort="high")]),
    dict(model="test-reader", supportedReasoningEfforts=[dict(reasoningEffort="low")]),
]
