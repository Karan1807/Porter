"""Synthetic data for the three demo scenarios. Nothing here is real.

Deadlines are relative to the day the app starts, so the demo never goes stale.
Model names, providers and prices are invented.
"""

from datetime import date, timedelta

from backend.schemas import (
    AccessRequest,
    DataClassification,
    DecisionOutcome,
    Developer,
    ImpactArea,
    ModelOption,
    ModelTier,
    PriorAllocation,
    Priority,
    Scenario,
    Team,
    Ticket,
    TicketStatus,
    WorkOutcome,
)

TODAY = date.today()
IN_THREE_DAYS = TODAY + timedelta(days=3)

TEAMS = {
    "payments": Team(id="payments", name="Payments", premium_budget_remaining_usd=420),
    "internal-tools": Team(
        id="internal-tools", name="Internal Tools", premium_budget_remaining_usd=180
    ),
    "platform": Team(id="platform", name="Platform", premium_budget_remaining_usd=60),
}

DEVELOPERS = {
    "maya": Developer(id="maya", name="Maya", team_id="payments"),
    "rohan": Developer(id="rohan", name="Rohan", team_id="internal-tools"),
    "sarah": Developer(id="sarah", name="Sarah", team_id="platform"),
}

MODELS = {
    "standard": ModelOption(
        id="standard",
        name="Standard Model",
        provider="Northwind AI",
        tier=ModelTier.STANDARD,
        approved_for=[DataClassification.INTERNAL, DataClassification.RESTRICTED],
        cost_per_hour_low_usd=0.20,
        cost_per_hour_high_usd=0.50,
    ),
    "premium-a": ModelOption(
        id="premium-a",
        name="Premium Model A",
        provider="Northwind AI",
        tier=ModelTier.PREMIUM,
        approved_for=[DataClassification.INTERNAL],
        cost_per_hour_low_usd=3.00,
        cost_per_hour_high_usd=5.00,
    ),
    "premium-b": ModelOption(
        id="premium-b",
        name="Premium Model B",
        provider="Contoso Models",
        tier=ModelTier.PREMIUM,
        approved_for=[DataClassification.INTERNAL],  # not approved for restricted data
        cost_per_hour_low_usd=3.00,
        cost_per_hour_high_usd=5.00,
    ),
}

TICKETS = {
    "PAY-4821": Ticket(
        id="PAY-4821",
        title="Checkout failures after deploy",
        priority=Priority.P1,
        status=TicketStatus.IN_PROGRESS,
        assignee_id="maya",
        deadline=TODAY,
        blocked=True,
        impact_areas=[ImpactArea.CUSTOMER],
        data_classification=DataClassification.INTERNAL,
        standard_model_attempts=2,
        standard_model_failures=2,
        evidence_notes=["Standard model failed twice on the root-cause trace"],
    ),
    "INT-117": Ticket(
        id="INT-117",
        title="Refactor admin dashboard labels",
        priority=Priority.P4,
        status=TicketStatus.OPEN,
        assignee_id="rohan",
        deadline=None,
        blocked=False,
        data_classification=DataClassification.INTERNAL,
    ),
    "SEC-209": Ticket(
        id="SEC-209",
        title="Migrate auth tokens for partner integration",
        priority=Priority.P2,
        status=TicketStatus.IN_PROGRESS,
        assignee_id="sarah",
        deadline=IN_THREE_DAYS,
        blocked=True,
        impact_areas=[ImpactArea.SECURITY],
        needs_large_context=True,
        data_classification=DataClassification.RESTRICTED,
    ),
}

# Sarah has no entry: her history is clean.
PRIOR_ALLOCATIONS = [
    PriorAllocation(
        developer_id="maya",
        ticket_id="PAY-4610",
        spend_cap_usd=120,
        used_usd=84,
        outcome=WorkOutcome.ACHIEVED,
        outcome_note="Fix merged",
    ),
    PriorAllocation(
        developer_id="maya",
        ticket_id="PAY-4702",
        spend_cap_usd=90,
        used_usd=61,
        outcome=WorkOutcome.ACHIEVED,
        outcome_note="Fix merged",
    ),
    PriorAllocation(
        developer_id="rohan",
        ticket_id="INT-098",
        spend_cap_usd=100,
        used_usd=4,
    ),
]

SCENARIOS = {
    "approve": Scenario(
        key="approve",
        title="Maya: checkout failures (P1)",
        request=AccessRequest(
            developer_id="maya",
            ticket_id="PAY-4821",
            model_id="premium-a",
            why_needed="The standard model failed twice on the root-cause trace.",
            what_blocked="I can't find the root cause, so the checkout fix is stuck.",
            impact_if_denied="Customers keep hitting checkout failures.",
            deadline=TODAY,
            duration_hours=24,
            expected_outcome="Root cause found and a fix merged today.",
        ),
        expected_decision=DecisionOutcome.APPROVE,
    ),
    "alternative": Scenario(
        key="alternative",
        title="Rohan: dashboard labels (P4)",
        request=AccessRequest(
            developer_id="rohan",
            ticket_id="INT-117",
            model_id="premium-a",
            why_needed="I'd like the best model for this refactor.",
            what_blocked="Nothing is blocked.",
            impact_if_denied="The refactor might take a little longer.",
            deadline=None,
            duration_hours=8,
            expected_outcome="Cleaner, consistent dashboard labels.",
        ),
        expected_decision=DecisionOutcome.RECOMMEND_ALTERNATIVE,
    ),
    "escalate": Scenario(
        key="escalate",
        title="Sarah: auth token migration (P2)",
        request=AccessRequest(
            developer_id="sarah",
            ticket_id="SEC-209",
            model_id="premium-b",
            why_needed="The migration spans several services and needs careful reasoning.",
            what_blocked="The partner integration can't go live until tokens are migrated.",
            impact_if_denied="We may miss the partner deadline in 3 days.",
            deadline=IN_THREE_DAYS,
            duration_hours=24,
            expected_outcome="A reviewed migration plan and migrated auth tokens.",
        ),
        expected_decision=DecisionOutcome.ESCALATE,
    ),
}
