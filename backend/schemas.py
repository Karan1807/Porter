"""Data contracts shared by every part of Porter.

What a developer *claims* lives on AccessRequest. What the system can *verify*
lives on Ticket, Team, ModelOption and PriorAllocation. Keeping the two apart is
what lets the policy trust evidence rather than persuasive wording.
"""

from datetime import date, datetime
from enum import Enum

from pydantic import BaseModel, Field, model_validator


# --- Fixed vocabularies ---


class Priority(str, Enum):
    P1 = "P1"
    P2 = "P2"
    P3 = "P3"
    P4 = "P4"


class TicketStatus(str, Enum):
    OPEN = "open"
    IN_PROGRESS = "in_progress"
    CLOSED = "closed"


class DataClassification(str, Enum):
    INTERNAL = "internal"
    RESTRICTED = "restricted"


class ImpactArea(str, Enum):
    CUSTOMER = "customer"
    REVENUE = "revenue"
    SECURITY = "security"
    COMPLIANCE = "compliance"
    RELEASE = "release"


class ModelTier(str, Enum):
    STANDARD = "standard"
    PREMIUM = "premium"


class Confidence(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class EvaluationLevel(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    # Security is a gate, not a score, so it only ever uses these two.
    PASS = "pass"
    FAIL = "fail"


class DecisionOutcome(str, Enum):
    APPROVE = "approve"
    APPROVE_WITH_LIMITS = "approve_with_limits"
    ESCALATE = "escalate"
    RECOMMEND_ALTERNATIVE = "recommend_alternative"
    NEEDS_MORE_EVIDENCE = "needs_more_evidence"
    DENY = "deny"


class WorkOutcome(str, Enum):
    ACHIEVED = "achieved"
    PARTIALLY_ACHIEVED = "partially_achieved"
    NOT_ACHIEVED = "not_achieved"


class EntitlementStatus(str, Enum):
    ACTIVE = "active"
    EXPIRED = "expired"
    REVOKED = "revoked"


# --- Verifiable facts ---


class Team(BaseModel):
    id: str
    name: str
    premium_budget_remaining_usd: float = Field(ge=0)


class Developer(BaseModel):
    id: str
    name: str
    team_id: str


class Ticket(BaseModel):
    id: str
    title: str
    priority: Priority
    status: TicketStatus
    assignee_id: str
    deadline: date | None = None
    blocked: bool
    impact_areas: list[ImpactArea] = Field(default_factory=list)
    data_classification: DataClassification
    standard_model_attempts: int = Field(default=0, ge=0)
    standard_model_failures: int = Field(default=0, ge=0)
    needs_large_context: bool = False
    evidence_notes: list[str] = Field(default_factory=list)


class ModelOption(BaseModel):
    id: str
    name: str
    provider: str
    tier: ModelTier
    # Data classifications this provider is approved to handle.
    approved_for: list[DataClassification]
    cost_per_hour_low_usd: float = Field(ge=0)
    cost_per_hour_high_usd: float = Field(ge=0)


class PriorAllocation(BaseModel):
    """One earlier premium grant, used by the Usage History evaluator."""

    developer_id: str
    ticket_id: str
    spend_cap_usd: float = Field(gt=0)
    used_usd: float = Field(ge=0)
    outcome: WorkOutcome | None = None
    outcome_note: str | None = None


# --- The developer's request (claims) ---


class AccessRequest(BaseModel):
    developer_id: str
    ticket_id: str
    model_id: str
    why_needed: str
    what_blocked: str
    impact_if_denied: str
    deadline: date | None = None
    duration_hours: int = Field(gt=0, le=168)
    expected_outcome: str


# --- What Porter produces ---


class Evaluation(BaseModel):
    evaluator: str
    level: EvaluationLevel
    evidence: list[str] = Field(default_factory=list)
    concerns: list[str] = Field(default_factory=list)
    confidence: Confidence
    # Numbers the policy needs, so it never has to parse the text above.
    facts: dict[str, float] = Field(default_factory=dict)


class Decision(BaseModel):
    outcome: DecisionOutcome
    reasons: list[str] = Field(min_length=1)
    next_step: str
    expiry: datetime | None = None
    spend_cap_usd: float | None = Field(default=None, gt=0)
    policy_version: str

    @model_validator(mode="after")
    def only_approvals_grant_access(self) -> "Decision":
        """Every approval is time-boxed and capped; nothing else grants access."""
        is_approval = self.outcome in (
            DecisionOutcome.APPROVE,
            DecisionOutcome.APPROVE_WITH_LIMITS,
        )
        if is_approval and (self.expiry is None or self.spend_cap_usd is None):
            raise ValueError("An approval must have an expiry and a spend cap")
        if not is_approval and (self.expiry is not None or self.spend_cap_usd is not None):
            raise ValueError("Only approvals may have an expiry or a spend cap")
        return self


class Entitlement(BaseModel):
    id: str
    request_id: str
    developer_id: str
    model_id: str
    starts_at: datetime
    expires_at: datetime
    spend_cap_usd: float = Field(gt=0)
    status: EntitlementStatus = EntitlementStatus.ACTIVE


class AuditEvent(BaseModel):
    request_id: str
    timestamp: datetime
    actor: str
    event_type: str
    details: dict = Field(default_factory=dict)


# --- Demo support ---


class Scenario(BaseModel):
    key: str
    title: str
    request: AccessRequest
    expected_decision: DecisionOutcome


# --- API inputs and results ---


class OutcomeInput(BaseModel):
    outcome: WorkOutcome
    note: str = ""


class RequestResult(BaseModel):
    """Everything about one request: what was asked, found, decided and done."""

    id: str
    created_at: datetime
    duplicate: bool = False
    request: AccessRequest
    ticket: Ticket | None  # as it looked when the decision was made
    evaluations: list[Evaluation]
    decision: Decision
    entitlement: Entitlement | None
    recorded_outcome: OutcomeInput | None
    audit_timeline: list[AuditEvent]


class RequestSummary(BaseModel):
    id: str
    created_at: datetime
    developer_id: str
    ticket_id: str
    model_id: str
    outcome: DecisionOutcome
    expiry: datetime | None
    spend_cap_usd: float | None
    entitlement_status: EntitlementStatus | None
