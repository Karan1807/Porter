"""The request lifecycle: verify, evaluate, decide, grant, audit.

The API and the bot both call these functions, so they follow the same rules.
"""

from datetime import datetime, timezone
from uuid import uuid4

from backend import database as db
from backend import mock_data
from backend.evaluators import evaluate_all
from backend.policy import decide, ticket_problems
from backend.schemas import (
    AccessRequest,
    AuditEvent,
    Developer,
    Entitlement,
    EntitlementStatus,
    ModelTier,
    OutcomeInput,
    RequestResult,
    RequestSummary,
    Team,
)


class InvalidRequest(Exception):
    """The request names something that doesn't exist or can't be requested."""


class NotFound(Exception):
    pass


class Conflict(Exception):
    """The action doesn't fit the current state, such as revoking twice."""


def submit_request(request: AccessRequest) -> RequestResult:
    developer = mock_data.DEVELOPERS.get(request.developer_id)
    model = mock_data.MODELS.get(request.model_id)
    if developer is None:
        raise InvalidRequest(f"Unknown developer: {request.developer_id}")
    if model is None:
        raise InvalidRequest(f"Unknown model: {request.model_id}")
    if model.tier != ModelTier.PREMIUM:
        raise InvalidRequest(f"{model.name} is not a premium model, so it needs no request")

    now = datetime.now(timezone.utc)
    with db.transaction() as conn:
        expire_old_entitlements(conn, now)

        existing_id = db.find_active_request_id(conn, developer.id, request.ticket_id)
        if existing_id:
            audit(conn, existing_id, now, developer.id, "duplicate_request_returned")
            existing = db.get_request(conn, existing_id)
            return existing.model_copy(update={"duplicate": True})

        request_id = new_id("req")
        audit(conn, request_id, now, developer.id, "request_received",
              request.model_dump(mode="json"))

        ticket = mock_data.TICKETS.get(request.ticket_id)
        problems = ticket_problems(request, ticket)
        audit(conn, request_id, now, "porter", "ticket_checked", {
            "passed": not problems,
            "problems": problems,
            "ticket": ticket.model_dump(mode="json") if ticket else None,
        })

        evaluations = []
        if not problems:
            evaluations = evaluate_all(
                request,
                ticket,
                model=model,
                standard_model=mock_data.MODELS["standard"],
                team=team_with_available_budget(conn, developer),
                history=[
                    a for a in mock_data.PRIOR_ALLOCATIONS if a.developer_id == developer.id
                ],
                today=mock_data.TODAY,
            )
            audit(conn, request_id, now, "porter", "evaluations_completed", {
                "evaluations": [e.model_dump(mode="json") for e in evaluations],
            })

        decision = decide(request, ticket, evaluations, now=now)
        audit(conn, request_id, now, "policy", "decision_made", decision.model_dump(mode="json"))

        result = RequestResult(
            id=request_id,
            created_at=now,
            request=request,
            ticket=ticket,
            evaluations=evaluations,
            decision=decision,
            entitlement=None,
            recorded_outcome=None,
            audit_timeline=[],
        )
        db.insert_request(conn, result)

        # Only approvals carry an expiry; the Decision schema enforces that.
        if decision.expiry:
            entitlement = Entitlement(
                id=new_id("ent"),
                request_id=request_id,
                developer_id=developer.id,
                model_id=model.id,
                starts_at=now,
                expires_at=decision.expiry,
                spend_cap_usd=decision.spend_cap_usd,
            )
            db.insert_entitlement(conn, entitlement)
            audit(conn, request_id, now, "porter", "entitlement_created",
                  entitlement.model_dump(mode="json"))

        return db.get_request(conn, request_id)


def get_request(request_id: str) -> RequestResult:
    with db.transaction() as conn:
        expire_old_entitlements(conn, datetime.now(timezone.utc))
        return find_request(conn, request_id)


def list_requests() -> list[RequestSummary]:
    with db.transaction() as conn:
        expire_old_entitlements(conn, datetime.now(timezone.utc))
        results = db.list_requests(conn)
    return [
        RequestSummary(
            id=result.id,
            created_at=result.created_at,
            developer_id=result.request.developer_id,
            ticket_id=result.request.ticket_id,
            model_id=result.request.model_id,
            outcome=result.decision.outcome,
            expiry=result.decision.expiry,
            spend_cap_usd=result.decision.spend_cap_usd,
            entitlement_status=result.entitlement.status if result.entitlement else None,
        )
        for result in results
    ]


def record_outcome(request_id: str, outcome: OutcomeInput) -> RequestResult:
    """Recording again replaces the outcome; the audit log keeps both."""
    now = datetime.now(timezone.utc)
    with db.transaction() as conn:
        expire_old_entitlements(conn, now)
        result = find_request(conn, request_id)
        if result.entitlement is None:
            raise Conflict("No access was granted, so there is no outcome to record")
        db.save_outcome(conn, request_id, outcome)
        audit(conn, request_id, now, result.request.developer_id, "outcome_recorded",
              outcome.model_dump(mode="json"))
        return db.get_request(conn, request_id)


def revoke_entitlement(entitlement_id: str, actor: str = "platform_admin") -> RequestResult:
    now = datetime.now(timezone.utc)
    with db.transaction() as conn:
        expire_old_entitlements(conn, now)
        entitlement = db.get_entitlement(conn, entitlement_id)
        if entitlement is None:
            raise NotFound(f"Entitlement {entitlement_id} was not found")
        if entitlement.status != EntitlementStatus.ACTIVE:
            raise Conflict(f"Entitlement is already {entitlement.status.value}")
        db.set_entitlement_status(conn, entitlement_id, EntitlementStatus.REVOKED)
        audit(conn, entitlement.request_id, now, actor, "entitlement_revoked",
              {"entitlement_id": entitlement_id})
        return db.get_request(conn, entitlement.request_id)


# --- Helpers ---


def find_request(conn, request_id: str) -> RequestResult:
    result = db.get_request(conn, request_id)
    if result is None:
        raise NotFound(f"Request {request_id} was not found")
    return result


def team_with_available_budget(conn, developer: Developer) -> Team:
    """Set aside the caps of the team's active grants, so budget isn't promised twice."""
    team = mock_data.TEAMS[developer.team_id]
    reserved = sum(
        entitlement.spend_cap_usd
        for entitlement in db.active_entitlements(conn)
        if mock_data.DEVELOPERS[entitlement.developer_id].team_id == team.id
    )
    available = max(0, team.premium_budget_remaining_usd - reserved)
    return team.model_copy(update={"premium_budget_remaining_usd": available})


def expire_old_entitlements(conn, now: datetime) -> None:
    """Runs before every operation, so the prototype needs no background job."""
    for entitlement in db.active_entitlements(conn):
        if entitlement.expires_at <= now:
            db.set_entitlement_status(conn, entitlement.id, EntitlementStatus.EXPIRED)
            audit(conn, entitlement.request_id, now, "porter", "entitlement_expired",
                  {"entitlement_id": entitlement.id})


def audit(conn, request_id, now, actor, event_type, details=None) -> None:
    db.add_audit_event(
        conn,
        AuditEvent(
            request_id=request_id,
            timestamp=now,
            actor=actor,
            event_type=event_type,
            details=details or {},
        ),
    )


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid4().hex[:8]}"
