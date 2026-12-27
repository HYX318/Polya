"""Local editor and research contracts. Run python3 api_contract.py to refresh browser types."""
from pathlib import Path
import json
from typing import Dict, List, Literal, Optional, TypedDict, Union, get_args, get_origin, get_type_hints


class FileRef(TypedDict):
    id: str
    path: str


class FileEntry(FileRef):
    kind: str
    main_candidate: bool


class SourceFile(FileRef):
    text: str
    revision: str


class WorkspaceFocus(TypedDict, total=False):
    # Older saved workspaces implicitly open the main document.
    focus_id: str
    single_file: bool


class Workspace(WorkspaceFocus):
    id: str
    path: str
    main_id: str
    mains: List[FileRef]
    name: str
    opened: str


class Span(TypedDict):
    id: str
    file_id: str
    path: str
    start: int
    end: int
    line: int
    revision: str
    title: str


class SourceRange(Span):
    kind: str


class ProofRange(SourceRange):
    proof_id: str


class Section(SourceRange):
    ranges: List[SourceRange]
    level: int


class BibEntry(SourceRange):
    key: str


class LabelledEquation(SourceRange):
    label: str


class Target(Span):
    text: str
    hash: str
    range_id: Optional[str]


class ClaimNumber(TypedDict, total=False):
    number: str
    part_labels: List[str]


class Claim(ClaimNumber):
    id: str
    label: str
    kind: str
    title: str
    statement: List[SourceRange]
    proofs: List[ProofRange]
    refs: List[str]
    referenced_by: List[str]
    cites: List[str]


class Outline(TypedDict):
    revision: str
    revisions: Dict[str, str]
    claims: List[Claim]
    sections: List[Section]
    bibliography: List[BibEntry]
    equations: List[LabelledEquation]
    whole: List[SourceRange]
    reading_order: List[SourceRange]
    reading_preamble: str
    files: List[str]
    unassigned_proofs: List[ProofRange]
    default_proof: List[str]
    warnings: List[str]


class FindingFields(TypedDict, total=False):
    kind: Literal["question", "note", "optional"]
    headline: str


class RoleIssue(FindingFields):
    target_id: str
    category: str
    severity: Literal["P0", "P1", "P2", "P3", "P4"]
    reason: str
    suggestion: str
    impact: str
    evidence_ids: List[str]


class PriorVerdict(TypedDict, total=False):
    previous_verdict: str
    previous_resolution: str


class Issue(RoleIssue, PriorVerdict):
    id: str
    role: str
    verdict: str
    resolution: str


class Source(TypedDict):
    id: str
    target_id: str
    title: str
    url: str
    locator: str
    version: str
    mapping: str
    excerpt: str
    access: Literal["full_text", "abstract", "unavailable"]
    relation: Literal["direct", "adapt", "related", "no_match", "unverified"]


class Evidence(Source):
    date: str


class Proposal(TypedDict):
    target_id: str
    before: str
    after: str
    reason: str
    impact: str
    strength: Literal["preserved", "changed", "uncertain"]
    group: Optional[str]
    issue_ids: List[str]
    evidence_ids: List[str]


class Candidate(Proposal):
    id: str
    base_revision: str
    before_hash: str
    verification: str
    status: Literal["ready", "decision", "blocked", "accepted", "rejected", "edited"]


class Verdict(TypedDict):
    id: str
    verdict: str
    reason: str


class Dependency(TypedDict):
    kind: Literal["premise", "adapted_proof_step"]
    target_id: str
    claim_id: str
    reason: str


class ReviewGroup(TypedDict):
    claims: List[str]
    referenced_claims: List[str]
    citations: List[str]


class RoleFields(TypedDict, total=False):
    dependencies: List[Dependency]
    issues: List[RoleIssue]
    sources: List[Source]
    candidates: List[Proposal]
    resolutions: List[Verdict]
    patches: List[Verdict]
    queries: List[str]
    search: str
    decision: str


class RoleResult(RoleFields):
    summary: str


class Event(TypedDict):
    task_id: str
    seq: int
    role: str
    phase: str
    status: str
    summary: str
    time: str


class PublicCitation(TypedDict, total=False):
    authors: str
    title: str
    year: str
    doi: str
    arxiv: str
    locators: List[str]


class SearchDetails(TypedDict, total=False):
    citations: List[PublicCitation]
    sources: List[Evidence]
    unverified: List[str]
    summary: str
    reason: str


class Search(SearchDetails):
    status: str
    queries: List[str]


class ReplyFields(TypedDict, total=False):
    id: str
    issue_id: str
    included_by: List[str]
    source_task_id: str


class Feedback(ReplyFields):
    action: str
    text: str
    time: str
    patch_id: Optional[str]


class Change(TypedDict):
    id: str
    files: List[str]
    patch_ids: List[str]


class JournalEntry(TypedDict):
    id: str
    status: str
    time: int
    patches: List[str]
    task: str
    undo_of: Optional[str]


class Upstream(TypedDict):
    id: str
    task_id: str
    reason: str
    revision: str


class ReadingClaim(TypedDict):
    title: str
    statement: str
    target_ids: List[str]


class ReadingFormat(TypedDict):
    preamble: str
    refs: Dict[str, str]


class ContextExcerpt(TypedDict):
    kind: str
    title: str
    path: str
    line: int
    end_line: int


class IssueReview(TypedDict):
    task_id: str
    issue_id: str


class UsageCall(TypedDict):
    role: str
    time: str
    response_id: str
    model: str
    usage: Dict[str, int]


class PolishReview(TypedDict):
    digest: str
    calls: int
    passages: List[str]
    checks: List[str]
    rules: Dict[str, Literal["ok", "na"]]


class CompletedFields(TypedDict, total=False):
    skill: str
    skill_digest: str
    model: str
    reasoning_effort: Optional[str]
    review_model: str
    review_reasoning_effort: Optional[str]
    polish_review: PolishReview
    usage_calls: List[UsageCall]
    web_search: bool
    verification_gate: Literal["open", "held", "waiting", "dispatched", "closed"]
    review_of: IssueReview
    context_excerpts: List[ContextExcerpt]
    review_scope: Literal["selected", "whole"]
    reading_claims: List[ReadingClaim]
    reading_format: ReadingFormat
    context_files: List[str]
    dependencies: List[Dependency]
    groups: List[ReviewGroup]
    upstream: List[Upstream]
    decision: str


class ReviewTask(CompletedFields):
    id: str
    wid: str
    main_id: str
    mode: Literal["language_flow", "joint", "polish", "literature", "reasoning"]
    provider: Literal["demo", "codex", "openai"]
    revision: str
    version: int
    status: Literal["queued", "running", "revising", "waiting_author", "completed", "partial", "failed", "cancelled"]
    edit_scope: str
    stale: bool
    summary: str
    instructions: str
    events: List[Event]
    targets: List[Target]
    patches: List[Candidate]
    issues: List[Issue]
    sources: List[Evidence]
    records: Dict[str, List[RoleResult]]
    changes: List[Change]
    errors: Dict[str, str]
    search: Search
    feedback: List[Feedback]
    usage: Optional[Dict[str, int]]


class BuildError(TypedDict):
    path: str
    line: int
    message: str


class Build(TypedDict, total=False):
    warnings: List[str]
    status: str
    pdf_url: str
    source_revision: str
    pdf_time: str
    time: str
    stale: bool
    log: str
    errors: List[BuildError]


Preferences = TypedDict("Preferences", {"global": str, "paper": str, "auto_compile": bool})


class Capabilities(TypedDict):
    available: bool
    logged_in: bool
    version: Optional[str]
    reason: str
    search: bool
    flags: List[str]


class SkillInfo(TypedDict):
    available: bool
    reason: str


class Session(TypedDict):
    real_provider: Literal["codex", "openai"]
    independent_polish_review: bool
    language_flow: bool
    targeted_literature_search: bool
    scoped_reviews: bool
    contextual_passages: bool
    issue_replies: bool
    token: str
    example: str
    dini_example: str
    math_writing: SkillInfo
    engines: List[str]
    providers: Capabilities
    pdf_text: bool


class ResearchBriefOptions(TypedDict, total=False):
    model_tex: str


class ResearchBrief(ResearchBriefOptions):
    topic: str
    goal: str
    background: str
    constraints: List[str]
    assumptions: Dict[str, str]
    definitions: Dict[str, str]
    notation: Dict[str, str]
    cases: Dict[str, str]
    target_tex: str
    preferences: str
    missing: List[str]
    applied: bool


class RecentResearch(TypedDict):
    id: str
    path: str
    topic: str
    opened: str


Amount = Union[str, int, float]


class ResearchPriceBase(TypedDict):
    input: Amount
    output: Amount


class ResearchPrice(ResearchPriceBase, total=False):
    cached_input: Amount
    long_threshold: int
    long_input: Amount
    long_output: Amount
    long_cached_input: Amount


class ResearchPricing(TypedDict):
    url: str
    checked_on: str
    write_models: List[str]


class ResearchCatalog(TypedDict):
    recent: List[RecentResearch]
    defaults: ResearchBrief
    roles: List[str]
    template: Optional[ResearchBrief]
    standard_prices: Dict[str, ResearchPrice]
    pricing: ResearchPricing


class ResearchActivity(TypedDict):
    revision: int
    event: int
    call: Optional[int]
    inflight: int
    active: bool
    files: List[Optional[str]]


class ResearchBudget(TypedDict):
    max_usd: Amount
    max_calls: int
    max_tokens: int


class StageBudget(TypedDict, total=False):
    max_usd: Amount
    max_calls: int
    max_tokens: int


class ResearchModelDefaults(TypedDict):
    model: str
    reasoning_effort: Optional[str]
    review_model: str
    review_reasoning_effort: Optional[str]


class ResearchModelOption(TypedDict):
    id: str
    label: str
    efforts: List[str]
    default_effort: Optional[str]
    cli: bool
    api: Optional[bool]


class SubscriptionLimit(TypedDict):
    used_percent: Union[int, float]
    window_minutes: int
    resets_at: int


class ResearchModelCatalogOptions(TypedDict, total=False):
    subscription_limits: List[SubscriptionLimit]


class ResearchModelCatalog(ResearchModelCatalogOptions):
    models: List[ResearchModelOption]
    cli_source: Literal["live", "cache", "unavailable"]
    api_source: Literal["live", "unavailable"]
    defaults: ResearchModelDefaults
    notices: List[str]


class ResearchConfig(ResearchModelDefaults):
    provider: Literal["openai", "codex"]
    literature_mode: Literal["on_demand", "exhaustive"]
    budget: ResearchBudget
    stage_budgets: Dict[str, StageBudget]
    prices_per_million: Dict[str, ResearchPrice]
    max_output_tokens: int
    stage_output_tokens: Dict[str, int]
    timeout_seconds: int
    concurrency: int
    max_revisions: int
    tools: Dict[str, bool]
    public_queries: List[str]
    results_per_query: int


class ResearchUsage(TypedDict):
    calls: int
    codex_calls: int
    codex_tokens: int
    total_tokens: int
    estimated_usd: str
    reserved_usd: str
    unknown_calls: int


class ResearchStatus(TypedDict):
    provider: Optional[Literal["openai", "codex"]]
    status: str
    reason: str
    stop: int
    revision: int
    stage: str
    engine: str
    topic: str
    goal_status: str
    missing: List[str]
    claims: Dict[str, str]
    refs: int
    sources: int
    evidence: int
    budget: Optional[ResearchBudget]
    usage: ResearchUsage
    candidate: Optional[str]
    delivery: Optional[str]


class ResearchCheckpoint(TypedDict):
    revision: int
    created: str
    event: str
    stage: str
    engine: str
    digest: str


class ResearchOverview(TypedDict):
    path: str
    start: Optional[Literal["run", "resume"]]
    stamp: Optional[str]
    engine: str
    errors: List[str]
    activity: ResearchActivity
    brief: Optional[ResearchBrief]
    config: Optional[ResearchConfig]
    status: ResearchStatus
    history: List[ResearchCheckpoint]


def ts_type(typ):
    primitives = {str: "string", int: "number", float: "number", bool: "boolean", type(None): "null"}
    if typ in primitives:
        return primitives[typ]
    origin, args = get_origin(typ), get_args(typ)
    if origin is list:
        return "Array<" + ts_type(args[0]) + ">"
    if origin is dict:
        return f"Record<{ts_type(args[0])}, {ts_type(args[1])}>"
    if origin is Union:
        return " | ".join(dict.fromkeys(ts_type(arg) for arg in args))
    if origin is Literal:
        return " | ".join(json.dumps(value) for value in args)
    return typ.__name__


def typescript():
    lines = ["// Generated by python3 api_contract.py. Edit the Python declarations.", ""]
    for name, typ in globals().items():
        if not hasattr(typ, "__required_keys__") or typ.__module__ != __name__:
            continue
        lines.append(f"export interface {name} {{")
        for field, hint in get_type_hints(typ).items():
            optional = "" if field in typ.__required_keys__ else "?"
            lines.append(f"  {field}{optional}: {ts_type(hint)};")
        lines.extend(["}", ""])
    return "\n".join(lines)


if __name__ == "__main__":
    (Path(__file__).parent / "web/contracts.d.ts").write_text(typescript(), encoding="utf-8")
