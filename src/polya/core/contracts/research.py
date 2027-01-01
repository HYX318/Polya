"""Research workspace settings, activity and checkpoint views."""

from typing import Dict, List, Literal, Optional, TypedDict, Union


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


class ResearchSourceAccess(TypedDict):
    access: str
    required: bool
    allow_api: bool


class ResearchSource(ResearchSourceAccess):
    id: str
    title: str
    authors: str
    files: Dict[str, str]


class ResearchSourceCheck(ResearchSourceAccess):
    purpose: str


class ResearchChecks(TypedDict):
    credentials: str
    workspace: str
    writing_rules: str


class ResearchDiagnostic(TypedDict):
    offline: bool
    provider: Literal["openai", "codex"]
    checks: ResearchChecks
    model_blockers: List[str]
    programs: Dict[str, bool]
    sources: Dict[str, ResearchSourceCheck]


class ResearchPriorReceipt(TypedDict):
    call: int
    binding: str


class ResearchClaimOptions(TypedDict, total=False):
    prior: ResearchPriorReceipt


class ResearchClaim(ResearchClaimOptions):
    id: str
    statement: str
    status: str
    depends_on: List[str]


class ResearchArtifact(TypedDict):
    base: str
    files: Dict[str, str]
    digest: str


class ResearchPriorReviewOptions(TypedDict, total=False):
    definition_check: bool


class ResearchPriorReview(ResearchPriorReviewOptions):
    claim: str
    revision: int
    call: int
    evidence: List[str]
    unresolved: List[str]


class ResearchPriorLookupOptions(TypedDict, total=False):
    followup_of: int
    reused_from: int
    windows: Dict[str, Dict[str, Union[str, int]]]
    definition_pages: bool


class ResearchPriorLookup(ResearchPriorLookupOptions):
    claim: str
    call: int
    source: str
    query: str
    status: str
    ids: List[str]


class ResearchStateOptions(TypedDict, total=False):
    prior_reviews: List[ResearchPriorReview]
    prior_lookups: List[ResearchPriorLookup]
    prior_queue: List[str]
    legacy_delivery: str


class ResearchState(ResearchStateOptions):
    """Stable fields shared by newly created projects and past checkpoints."""

    engine: str
    stage: str
    brief: ResearchBrief
    goal_status: str
    sources: Dict[str, ResearchSource]
    claims: Dict[str, ResearchClaim]
    paper: Optional[ResearchArtifact]
    delivery: Optional[ResearchArtifact]


class ResearchCall(TypedDict):
    id: int
    revision: int
    provider: Literal["openai", "codex"]
    role: str
    subject: str
    model: str
    started: str
    finished: Optional[str]
    status: str
    cost_nano: Optional[int]
    error: Optional[str]


class ResearchEvent(TypedDict):
    id: int
    created: str
    revision: int
    status: str
    note: str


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
    state: ResearchState
    doctor: Optional[ResearchDiagnostic]
    calls: List[ResearchCall]
    events: List[ResearchEvent]
    history: List[ResearchCheckpoint]
