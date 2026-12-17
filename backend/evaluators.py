"""The five evaluators. Pure functions: facts in, Evaluation out.

They judge verified facts (ticket, budget, history), never the wording of the
developer's answers. For every evaluator, a higher level means a stronger case
for access. Security is the exception: it is a gate, so it only passes or fails.
"""

from datetime import date

from backend.schemas import (
    AccessRequest,
    Confidence,
    Evaluation,
    EvaluationLevel,
    ModelOption,
    PriorAllocation,
    Priority,
    Team,
    Ticket,
    WorkOutcome,
)

URGENT_WITHIN_DAYS = 7
COMFORTABLE_BUDGET_SHARE = 0.5
BARELY_USED_SHARE = 0.1


def evaluate_all(
    request: AccessRequest,
    ticket: Ticket,
    model: ModelOption,
    standard_model: ModelOption,
    team: Team,
    history: list[PriorAllocation],
    today: date,
) -> list[Evaluation]:
    return [
        impact_need(request, ticket, today),
        performance(ticket),
        price_budget(request, ticket, model, standard_model, team),
        usage_history(history),
        security(ticket, model),
    ]


def impact_need(request: AccessRequest, ticket: Ticket, today: date) -> Evaluation:
    """Primary evaluator: how much does this work matter, and is it stuck?"""
    urgent = (
        ticket.deadline is not None and (ticket.deadline - today).days <= URGENT_WITHIN_DAYS
    )

    if ticket.blocked and urgent and ticket.priority == Priority.P1:
        level = EvaluationLevel.HIGH
    elif ticket.blocked and urgent and ticket.priority == Priority.P2 and ticket.impact_areas:
        level = EvaluationLevel.HIGH
    elif ticket.priority in (Priority.P3, Priority.P4) and not ticket.blocked:
        level = EvaluationLevel.LOW
    else:
        level = EvaluationLevel.MEDIUM

    evidence = [f"{ticket.id} is {ticket.priority.value}: {ticket.title}"]
    concerns = []

    if ticket.impact_areas:
        areas = ", ".join(area.value for area in ticket.impact_areas)
        evidence.append(f"Ticket records {areas} impact")
    else:
        concerns.append("Ticket records no customer, revenue, security, compliance or release impact")

    if ticket.blocked:
        evidence.append("Ticket is marked as blocked")
    else:
        concerns.append("Ticket is not blocked")

    if ticket.deadline:
        evidence.append(f"Ticket deadline is {ticket.deadline.isoformat()}")
    else:
        concerns.append("Ticket has no deadline")

    if ticket.standard_model_failures:
        evidence.append(
            f"Standard model failed {ticket.standard_model_failures} of "
            f"{ticket.standard_model_attempts} recorded attempts"
        )
    else:
        concerns.append("No recorded standard-model failure")

    if deadline_conflicts(request, ticket):
        concerns.append(
            f"Developer claims a {request.deadline.isoformat()} deadline, "
            "which the ticket does not support"
        )

    confidence = Confidence.HIGH if ticket.standard_model_failures else Confidence.MEDIUM
    return Evaluation(
        evaluator="impact_need",
        level=level,
        evidence=evidence,
        concerns=concerns,
        confidence=confidence,
    )


def deadline_conflicts(request: AccessRequest, ticket: Ticket) -> bool:
    """True when the developer claims an earlier deadline than the ticket shows."""
    if request.deadline is None:
        return False
    return ticket.deadline is None or request.deadline < ticket.deadline


def performance(ticket: Ticket) -> Evaluation:
    """Is a premium model likely to do better? Synthetic data can't prove it."""
    failures = ticket.standard_model_failures
    evidence = list(ticket.evidence_notes)
    concerns = ["Expected lift is an estimate, not a measured result"]

    if ticket.needs_large_context:
        evidence.append("Ticket needs large-context reasoning")
    if ticket.standard_model_attempts == 0:
        concerns.append("Standard model has not been tried")

    if failures >= 2:
        level = EvaluationLevel.HIGH
    elif failures == 1 or ticket.needs_large_context:
        level = EvaluationLevel.MEDIUM
    else:
        level = EvaluationLevel.LOW

    return Evaluation(
        evaluator="performance",
        level=level,
        evidence=evidence,
        concerns=concerns,
        confidence=Confidence.MEDIUM if failures >= 2 else Confidence.LOW,
    )


def price_budget(
    request: AccessRequest,
    ticket: Ticket,
    model: ModelOption,
    standard_model: ModelOption,
    team: Team,
) -> Evaluation:
    """Can the team afford it? Uses the high end of the estimate to be safe.

    All premium spend counts as incremental: standard usage is not charged to
    the team's premium budget.
    """
    hours = request.duration_hours
    cost_low = model.cost_per_hour_low_usd * hours
    cost_high = model.cost_per_hour_high_usd * hours
    remaining = team.premium_budget_remaining_usd

    evidence = [
        f"Estimated premium cost is ${cost_low:.0f}-${cost_high:.0f} for {hours}h; "
        f"{team.name} has ${remaining:.0f} left"
    ]
    concerns = []

    if cost_high > remaining:
        level = EvaluationLevel.LOW
        concerns.append(
            f"Estimated cost of up to ${cost_high:.0f} exceeds the ${remaining:.0f} "
            "remaining budget"
        )
    elif cost_high <= remaining * COMFORTABLE_BUDGET_SHARE:
        level = EvaluationLevel.HIGH
    else:
        level = EvaluationLevel.MEDIUM
        concerns.append("This request would use more than half of the remaining budget")

    if ticket.standard_model_failures == 0:
        standard_cost = standard_model.cost_per_hour_high_usd * hours
        concerns.append(
            f"{standard_model.name} may be enough, at up to ${standard_cost:.0f} "
            "for the same period"
        )

    return Evaluation(
        evaluator="price_budget",
        level=level,
        evidence=evidence,
        concerns=concerns,
        confidence=Confidence.MEDIUM,
        facts={
            "cost_per_hour_usd": model.cost_per_hour_high_usd,
            "estimated_cost_usd": cost_high,
            "budget_remaining_usd": remaining,
        },
    )


def usage_history(history: list[PriorAllocation]) -> Evaluation:
    """Did earlier premium access lead to results? Results matter, not volume."""
    if not history:
        return Evaluation(
            evaluator="usage_history",
            level=EvaluationLevel.MEDIUM,
            evidence=["No prior premium allocations"],
            confidence=Confidence.LOW,
        )

    evidence = []
    concerns = []
    with_results = 0
    for grant in history:
        usage = f"{grant.ticket_id}: used ${grant.used_usd:.0f} of ${grant.spend_cap_usd:.0f}"
        if grant.outcome in (WorkOutcome.ACHIEVED, WorkOutcome.PARTIALLY_ACHIEVED):
            with_results += 1
            evidence.append(f"{usage}, outcome: {grant.outcome_note or grant.outcome.value}")
        elif grant.used_usd < grant.spend_cap_usd * BARELY_USED_SHARE:
            concerns.append(f"{usage}, barely used and no result")
        else:
            concerns.append(f"{usage}, no result")

    without_results = len(history) - with_results
    if without_results == 0:
        level = EvaluationLevel.HIGH
    elif without_results > with_results:
        level = EvaluationLevel.LOW
    else:
        level = EvaluationLevel.MEDIUM

    return Evaluation(
        evaluator="usage_history",
        level=level,
        evidence=evidence,
        concerns=concerns,
        confidence=Confidence.MEDIUM,
    )


def security(ticket: Ticket, model: ModelOption) -> Evaluation:
    """Hard gate: is this provider approved for this ticket's data?"""
    data = ticket.data_classification
    if data in model.approved_for:
        return Evaluation(
            evaluator="security",
            level=EvaluationLevel.PASS,
            evidence=[f"{model.provider} is approved for {data.value} data"],
            confidence=Confidence.HIGH,
        )
    return Evaluation(
        evaluator="security",
        level=EvaluationLevel.FAIL,
        concerns=[f"{model.provider} is not approved for {data.value} data"],
        confidence=Confidence.HIGH,
    )
