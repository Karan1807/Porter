"""Print Porter's evaluations and decision for each demo scenario.

Run:  python -m scripts.show_decisions
"""

from backend import mock_data as data
from backend.evaluators import evaluate_all
from backend.policy import decide

for scenario in data.SCENARIOS.values():
    request = scenario.request
    ticket = data.TICKETS[request.ticket_id]
    developer = data.DEVELOPERS[request.developer_id]
    evaluations = evaluate_all(
        request,
        ticket,
        model=data.MODELS[request.model_id],
        standard_model=data.MODELS["standard"],
        team=data.TEAMS[developer.team_id],
        history=[a for a in data.PRIOR_ALLOCATIONS if a.developer_id == developer.id],
        today=data.TODAY,
    )
    decision = decide(request, ticket, evaluations)

    print(f"\n=== {scenario.title} ===")
    for evaluation in evaluations:
        print(
            f"  {evaluation.evaluator:14} {evaluation.level.value:7} "
            f"(confidence: {evaluation.confidence.value})"
        )
    print(f"DECISION: {decision.outcome.value}  [policy {decision.policy_version}]")
    if decision.expiry:
        print(f"  Expires {decision.expiry:%Y-%m-%d %H:%M} UTC, cap ${decision.spend_cap_usd:.0f}")
    for reason in decision.reasons:
        print(f"  - {reason}")
    print(f"  Next: {decision.next_step}")
