"""The deterministic policy. This module makes every access decision.

No LLM is involved. Rules run top to bottom and the first match wins, so any
decision can be traced to one rule.
"""

from datetime import datetime, timedelta, timezone

from backend.evaluators import deadline_conflicts
from backend.schemas import (
    AccessRequest,
    Decision,
    DecisionOutcome,
    Evaluation,
    EvaluationLevel,
    Ticket,
    TicketStatus,
)

POLICY_VERSION = "v1"
STANDARD_GRANT_HOURS = 24
PILOT_GRANT_HOURS = 4
CAP_MULTIPLIER = 1.5


def decide(
    request: AccessRequest,
    ticket: Ticket | None,
    evaluations: list[Evaluation],
    now: datetime | None = None,
) -> Decision:
    """`ticket` is None when the ticket ID was not found; evaluations are then empty."""
    now = now or datetime.now(timezone.utc)

    # Rule 1: the ticket must be real, open, the developer's own, and explained.
    problems = ticket_problems(request, ticket)
    if problems:
        return Decision(
            outcome=DecisionOutcome.NEEDS_MORE_EVIDENCE,
            reasons=problems,
            next_step="Fix the points above and submit the request again.",
            policy_version=POLICY_VERSION,
        )

    by_name = {evaluation.evaluator: evaluation for evaluation in evaluations}
    impact = by_name["impact_need"]
    price = by_name["price_budget"]
    history = by_name["usage_history"]
    security = by_name["security"]

    over_budget = price.level == EvaluationLevel.LOW
    evidence_conflicts = deadline_conflicts(request, ticket)

    # Rule 2: security is a hard gate. Nothing below can override it.
    if security.level == EvaluationLevel.FAIL:
        reasons = ["Security check failed.", *security.concerns, *impact.evidence]
        next_step = "A security reviewer will check for an exception or an approved model."
        if over_budget:
            reasons += price.concerns
            next_step += " The budget owner must also review the cost."
        return Decision(
            outcome=DecisionOutcome.ESCALATE,
            reasons=reasons,
            next_step=next_step,
            policy_version=POLICY_VERSION,
        )

    # Rule 3: low impact, and nothing shows the standard model falls short.
    if impact.level == EvaluationLevel.LOW and ticket.standard_model_failures == 0:
        return Decision(
            outcome=DecisionOutcome.RECOMMEND_ALTERNATIVE,
            reasons=[
                "Impact is low and the standard model has not been shown to fall short.",
                *impact.evidence,
                *impact.concerns,
                *history.concerns,
            ],
            next_step=(
                "Use the standard model. If it fails, record the attempts on the ticket "
                "and ask again."
            ),
            policy_version=POLICY_VERSION,
        )

    can_auto_approve = not over_budget and not evidence_conflicts
    need_evidenced = ticket.standard_model_failures > 0
    poor_history = history.level == EvaluationLevel.LOW

    # Rule 4: high impact, proven need, affordable.
    if (
        can_auto_approve
        and impact.level == EvaluationLevel.HIGH
        and need_evidenced
        and not poor_history
    ):
        return approval(
            DecisionOutcome.APPROVE,
            STANDARD_GRANT_HOURS,
            ["Impact is high, the need is evidenced and the cost is within budget."],
            request,
            evaluations,
            now,
        )

    # Rule 5: worth trying, but not yet proven. Start with a short pilot.
    if can_auto_approve and impact.level != EvaluationLevel.LOW:
        reasons = []
        if impact.level == EvaluationLevel.MEDIUM:
            reasons.append("Impact is medium, so access starts as a short pilot.")
        if not need_evidenced:
            reasons.append("No standard-model failure is recorded, so the value is uncertain.")
        if poor_history:
            reasons.append("Earlier premium access mostly had no recorded result.")
        return approval(
            DecisionOutcome.APPROVE_WITH_LIMITS,
            PILOT_GRANT_HOURS,
            reasons,
            request,
            evaluations,
            now,
        )

    # Rule 6: a person needs to weigh the cost or the conflicting evidence.
    if over_budget or evidence_conflicts:
        reasons = []
        if over_budget:
            reasons += price.concerns
        if evidence_conflicts:
            reasons.append("The claimed deadline does not match the ticket.")
        return Decision(
            outcome=DecisionOutcome.ESCALATE,
            reasons=[*reasons, *impact.evidence],
            next_step="The platform team will review this request with the budget owner.",
            policy_version=POLICY_VERSION,
        )

    # Rule 7: the standard model fell short, but the work is too low-impact to fund.
    return Decision(
        outcome=DecisionOutcome.DENY,
        reasons=[
            "Impact is too low to justify premium cost.",
            *impact.evidence,
            *impact.concerns,
        ],
        next_step="To appeal, update the ticket with new impact evidence and ask again.",
        policy_version=POLICY_VERSION,
    )


def ticket_problems(request: AccessRequest, ticket: Ticket | None) -> list[str]:
    if ticket is None:
        return [f"Ticket {request.ticket_id} was not found."]

    problems = []
    if ticket.assignee_id != request.developer_id:
        problems.append(f"{ticket.id} is not assigned to you.")
    if ticket.status == TicketStatus.CLOSED:
        problems.append(f"{ticket.id} is closed.")

    answers = {
        "why you need the model": request.why_needed,
        "what is blocked": request.what_blocked,
        "the impact if denied": request.impact_if_denied,
        "the expected outcome": request.expected_outcome,
    }
    for question, answer in answers.items():
        if not answer.strip():
            problems.append(f"You did not explain {question}.")
    return problems


def approval(
    outcome: DecisionOutcome,
    max_hours: int,
    reasons: list[str],
    request: AccessRequest,
    evaluations: list[Evaluation],
    now: datetime,
) -> Decision:
    """Build an approval: never longer than requested, never above the budget left."""
    by_name = {evaluation.evaluator: evaluation for evaluation in evaluations}
    price = by_name["price_budget"]

    hours = min(request.duration_hours, max_hours)
    estimated_cost = price.facts["cost_per_hour_usd"] * hours
    spend_cap = min(
        round(estimated_cost * CAP_MULTIPLIER), price.facts["budget_remaining_usd"]
    )

    return Decision(
        outcome=outcome,
        reasons=[
            *reasons,
            *by_name["impact_need"].evidence,
            *price.evidence,
            *by_name["usage_history"].evidence,
            *by_name["security"].evidence,
        ],
        next_step="Record the outcome before access expires. Renewal needs new evidence.",
        expiry=now + timedelta(hours=hours),
        spend_cap_usd=spend_cap,
        policy_version=POLICY_VERSION,
    )
