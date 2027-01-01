"""Structured model responses for editor review roles."""

from polya.core.schema import ALLOW_EMPTY, STR, array, choice, obj

ISSUE = obj(
    target_id=STR,
    kind=choice("question", "note", "optional"),
    headline=STR,
    category=STR,
    severity=choice("P0", "P1", "P2", "P3", "P4"),
    reason=STR,
    suggestion=ALLOW_EMPTY,
    impact=STR,
    evidence_ids=array(STR),
)
SOURCE = obj(
    id=STR,
    target_id=STR,
    title=STR,
    url=ALLOW_EMPTY,
    locator=ALLOW_EMPTY,
    version=ALLOW_EMPTY,
    mapping=STR,
    excerpt=ALLOW_EMPTY,
    access=choice("full_text", "abstract", "unavailable"),
    relation=choice("direct", "adapt", "related", "no_match", "unverified"),
)
CANDIDATE = obj(
    target_id=STR,
    before=STR,
    after=ALLOW_EMPTY,
    reason=STR,
    impact=STR,
    strength=choice("preserved", "changed", "uncertain"),
    group=STR,
    issue_ids=array(STR),
    evidence_ids=array(STR),
)
BASE = dict(summary=STR, issues=array(ISSUE))
SCHEMAS = {
    "polish": obj(edits=array(obj(id=STR, text=STR))),
    "search": obj(
        summary=STR, queries=array(STR), sources=array(SOURCE), search=choice("searched", "partial", "unavailable")
    ),
    "literature": obj(**BASE, sources=array(SOURCE)),
    "architect": obj(
        **BASE,
        dependencies=array(obj(target_id=STR, claim_id=STR, reason=STR, kind=choice("premise", "adapted_proof_step"))),
    ),
    "referee": obj(**BASE),
    "writing": obj(**BASE, candidates=array(CANDIDATE)),
    "editor": obj(**BASE, candidates=array(CANDIDATE)),
    "verifier": obj(
        **BASE,
        decision=choice("clear", "open", "revise"),
        resolutions=array(obj(id=STR, verdict=choice("resolved", "open", "revise"), reason=STR)),
        patches=array(obj(id=STR, verdict=choice("verified", "blocked", "decision"), reason=STR)),
    ),
}
