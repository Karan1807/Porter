"""What Porter's messages look like.

Each message is described once as a list of simple parts (heading, text, fields,
section, buttons, footer). `to_slack` and `to_teams` turn those parts into real
Block Kit and Adaptive Card payloads.
"""

import json
from datetime import datetime

from backend.mock_data import DEVELOPERS, MODELS
from backend.schemas import (
    DecisionOutcome,
    EntitlementStatus,
    EvaluationLevel,
    RequestResult,
)

LEVEL_CHIPS = {
    EvaluationLevel.HIGH: "🟢 HIGH",
    EvaluationLevel.MEDIUM: "🟡 MEDIUM",
    EvaluationLevel.LOW: "🟠 LOW",
    EvaluationLevel.PASS: "✅ PASS",
    EvaluationLevel.FAIL: "🔴 FAIL",
}
EVALUATOR_NAMES = {
    "impact_need": "Impact & Need",
    "performance": "Performance",
    "price_budget": "Price & Budget",
    "usage_history": "Usage History",
    "security": "Security (hard gate)",
}
DECISION_HEADLINES = {
    DecisionOutcome.APPROVE: "✅ Approved: temporary access",
    DecisionOutcome.APPROVE_WITH_LIMITS: "🟡 Approved with limits: short pilot",
    DecisionOutcome.ESCALATE: "🔎 Escalated for human review",
    DecisionOutcome.RECOMMEND_ALTERNATIVE: "💡 Use the standard model instead",
    DecisionOutcome.NEEDS_MORE_EVIDENCE: "📎 More evidence needed",
    DecisionOutcome.DENY: "⛔ Not approved",
}
ENDED_HEADLINES = {
    EntitlementStatus.REVOKED: "🔒 Access revoked",
    EntitlementStatus.EXPIRED: "⌛ Access expired",
}
AUDIT_LABELS = {
    "request_received": "Request received",
    "ticket_checked": "Ticket checked",
    "evaluations_completed": "Five evaluations completed",
    "decision_made": "Policy decision made",
    "entitlement_created": "Temporary access granted",
    "duplicate_request_returned": "Repeat request matched to this one",
    "outcome_recorded": "Outcome recorded",
    "entitlement_revoked": "Access revoked",
    "entitlement_expired": "Access expired",
}
AUDIT_EVENTS_SHOWN = 10


# --- Message parts ---


def heading(text: str) -> dict:
    return {"kind": "heading", "text": text}


def text(content: str) -> dict:
    return {"kind": "text", "text": content}


def fields(pairs: list[tuple[str, str]]) -> dict:
    return {"kind": "fields", "pairs": pairs}


def section(title: str, lines: list[str]) -> dict:
    return {"kind": "section", "title": title, "lines": lines}


def buttons(items: list[tuple[str, dict]]) -> dict:
    """Each item is a label and the data sent back when it is clicked."""
    return {"kind": "buttons", "items": items}


def footer(title: str, lines: list[str]) -> dict:
    return {"kind": "footer", "title": title, "lines": lines}


# --- Evidence and decision cards ---


def evidence_card(result: RequestResult) -> list[dict]:
    ticket = result.ticket
    price = next(e for e in result.evaluations if e.evaluator == "price_budget")

    card = [
        heading(f"Evidence for {ticket.id}"),
        text(ticket.title),
        fields([
            ("Priority", ticket.priority.value),
            ("Assignee", DEVELOPERS[ticket.assignee_id].name),
            ("Deadline", ticket.deadline.isoformat() if ticket.deadline else "None"),
            ("Data classification", ticket.data_classification.value.title()),
            ("Requested model", MODELS[result.request.model_id].name),
            (
                "Estimated cost vs budget left",
                f"Up to ${price.facts['estimated_cost_usd']:.0f} vs "
                f"${price.facts['budget_remaining_usd']:.0f}",
            ),
        ]),
    ]
    for evaluation in result.evaluations:
        name = EVALUATOR_NAMES[evaluation.evaluator]
        lines = [f"✓ {item}" for item in evaluation.evidence]
        lines += [f"⚠ {item}" for item in evaluation.concerns]
        lines.append(f"Confidence: {evaluation.confidence.value}")
        card.append(section(f"{LEVEL_CHIPS[evaluation.level]}  {name}", lines))
    return card


def decision_card(result: RequestResult) -> list[dict]:
    decision = result.decision
    headline = DECISION_HEADLINES[decision.outcome]
    next_step = decision.next_step
    details = []
    if result.entitlement:
        headline = ENDED_HEADLINES.get(result.entitlement.status, headline)
        details += [
            ("Access expires", format_time(result.entitlement.expires_at)),
            ("Spend cap", f"${result.entitlement.spend_cap_usd:.0f}"),
            ("Access status", result.entitlement.status.value.title()),
        ]
    if result.recorded_outcome:
        next_step = "Outcome recorded. A new request will need new evidence."
        details.append(("Outcome", result.recorded_outcome.outcome.value.replace("_", " ").title()))
    details += [("Policy version", decision.policy_version), ("Audit record", result.id)]

    card = [
        heading(headline),
        fields(details),
        section("Why this was decided", [f"• {reason}" for reason in decision.reasons]),
        section("Next step", [next_step]),
    ]

    actions = []
    if result.entitlement and not result.recorded_outcome:
        for label, outcome in [
            ("Outcome: achieved", "achieved"),
            ("Outcome: partial", "partially_achieved"),
            ("Outcome: not achieved", "not_achieved"),
        ]:
            actions.append(
                (label, {"action": "outcome", "request_id": result.id, "outcome": outcome})
            )
    if result.entitlement and result.entitlement.status == EntitlementStatus.ACTIVE:
        actions.append(("Revoke access", {"action": "revoke", "request_id": result.id}))
    if actions:
        card.append(buttons(actions))

    card.append(footer("Audit timeline", [
        f"{event.timestamp:%H:%M:%S} UTC  {AUDIT_LABELS[event.event_type]} ({event.actor})"
        for event in result.audit_timeline[-AUDIT_EVENTS_SHOWN:]
    ]))
    return card


def format_time(moment: datetime) -> str:
    return f"{moment:%d %b %Y, %H:%M} UTC"


# --- Slack Block Kit ---


def to_slack(channel: str, card: list[dict]) -> dict:
    return {
        "channel": channel,
        # Shown in notifications. Every card starts with a text or a title.
        "text": slack_escape(card[0].get("text") or card[0]["title"]),
        "blocks": [slack_block(part) for part in card],
    }


def slack_block(part: dict) -> dict:
    kind = part["kind"]
    if kind == "heading":
        return {"type": "header", "text": {"type": "plain_text", "text": part["text"]}}
    if kind == "fields":
        return {
            "type": "section",
            "fields": [
                slack_text(f"*{slack_escape(label)}*\n{slack_escape(value)}")
                for label, value in part["pairs"]
            ],
        }
    if kind == "buttons":
        return {
            "type": "actions",
            "elements": [
                {
                    "type": "button",
                    "text": {"type": "plain_text", "text": label},
                    "action_id": f"porter_{number}",
                    "value": json.dumps(data),
                }
                for number, (label, data) in enumerate(part["items"])
            ],
        }
    if kind == "text":
        return {"type": "section", "text": slack_text(slack_escape(part["text"]))}

    body = slack_text(
        f"*{slack_escape(part['title'])}*\n" + "\n".join(slack_escape(x) for x in part["lines"])
    )
    if kind == "footer":
        return {"type": "context", "elements": [body]}
    return {"type": "section", "text": body}


def slack_text(content: str) -> dict:
    return {"type": "mrkdwn", "text": content}


def slack_escape(content: str) -> str:
    """Stops ticket text from creating links or mentions such as <!channel>."""
    return content.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


# --- Teams Adaptive Cards ---


def to_teams(conversation_id: str, card: list[dict]) -> dict:
    return {
        "type": "message",
        "conversation": {"id": conversation_id},
        "attachments": [
            {
                "contentType": "application/vnd.microsoft.card.adaptive",
                "content": {
                    "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
                    "type": "AdaptiveCard",
                    "version": "1.4",
                    "body": [teams_element(part) for part in card],
                },
            }
        ],
    }


def teams_element(part: dict) -> dict:
    kind = part["kind"]
    if kind == "heading":
        return teams_text(part["text"], size="Large", weight="Bolder")
    if kind == "text":
        return teams_text(part["text"])
    if kind == "fields":
        return {
            "type": "FactSet",
            "facts": [{"title": label, "value": value} for label, value in part["pairs"]],
        }
    if kind == "buttons":
        return {
            "type": "ActionSet",
            "actions": [
                {"type": "Action.Submit", "title": label, "data": data}
                for label, data in part["items"]
            ],
        }
    style = {"size": "Small", "isSubtle": True} if kind == "footer" else {}
    return {
        "type": "Container",
        "separator": True,
        "items": [
            teams_text(part["title"], weight="Bolder"),
            *[teams_text(line, spacing="None", **style) for line in part["lines"]],
        ],
    }


def teams_text(content: str, **style) -> dict:
    # Teams renders [label](url) as a link; the space keeps ticket text as text.
    return {"type": "TextBlock", "text": content.replace("](", "] ("), "wrap": True, **style}
