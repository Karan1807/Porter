"""Slack / Microsoft Teams adapter: platform events in, message payloads out.

The bot only asks questions and shows results. service.py and policy.py do the
deciding. Nothing is sent over the network.
"""

import json
import re
from datetime import date, timedelta

from backend import service
from backend.cards import buttons, decision_card, evidence_card, section, text, to_slack, to_teams
from backend.mock_data import DEVELOPERS, SCENARIOS, TODAY
from backend.schemas import AccessRequest, OutcomeInput, RequestResult

DEFAULT_MODEL_ID = "premium-a"
MAX_HOURS = 168

# Asked in this order. Keys match the AccessRequest fields.
QUESTIONS = {
    "ticket_id": "Which ticket is this for? (for example PAY-4821)",
    "why_needed": "Why do you need the top-tier model?",
    "what_blocked": "What is blocked right now?",
    "impact_if_denied": "What is the impact if access is denied?",
    "deadline": "What is the deadline? (today, in 3 days, 2030-01-31, or none)",
    "duration_hours": "How long do you need access? (for example 8 hours or 2 days)",
    "expected_outcome": "What outcome will this help you achieve?",
}
SCENARIO_BUTTONS = [
    ("Approve case", {"action": "scenario", "key": "approve"}),
    ("Deny case", {"action": "scenario", "key": "alternative"}),
    ("Escalate case", {"action": "scenario", "key": "escalate"}),
]

# Answers so far, per conversation. In memory only: a restart clears them.
conversations: dict[tuple, dict] = {}


# --- Platform events ---


def handle_slack_event(payload: dict) -> list[dict]:
    if payload["type"] == "block_actions":  # a button click
        user, channel = payload["user"]["id"], payload["channel"]["id"]
        cards = handle_click(("slack", channel, user), user, json.loads(payload["actions"][0]["value"]))
    else:  # a chat message
        event = payload["event"]
        user, channel = event["user"], event["channel"]
        cards = handle_message(("slack", channel, user), user, event["text"])
    return [to_slack(channel, card) for card in cards]


def handle_teams_event(payload: dict) -> list[dict]:
    user, conversation_id = payload["from"]["id"], payload["conversation"]["id"]
    key = ("teams", conversation_id, user)
    if payload.get("value"):  # a button click
        cards = handle_click(key, user, payload["value"])
    else:  # a chat message
        cards = handle_message(key, user, payload["text"])
    return [to_teams(conversation_id, card) for card in cards]


# --- The interview ---


def handle_message(key: tuple, user: str, message: str) -> list[list[dict]]:
    if user not in DEVELOPERS:
        return [unknown_user_message()]

    message = message.strip()
    if key not in conversations or message.lower() == "restart":
        conversations[key] = {}
        return [greeting(user)]

    answers = conversations[key]
    field = next_question(answers)
    try:
        answers[field] = parse_answer(field, message)
    except ValueError as problem:
        return [[text(f"{problem} {QUESTIONS[field]}")]]

    following = next_question(answers)
    if following:
        return [[text(QUESTIONS[following])]]

    del conversations[key]
    request = AccessRequest(developer_id=user, model_id=DEFAULT_MODEL_ID, **answers)
    return result_cards(service.submit_request(request))


def next_question(answers: dict) -> str | None:
    return next((field for field in QUESTIONS if field not in answers), None)


def parse_answer(field: str, message: str) -> str | int | date | None:
    """Turn a chat answer into a typed value. ValueError means ask again."""
    if not message:
        raise ValueError("I need an answer to continue.")
    if field == "ticket_id":
        if not re.fullmatch(r"[A-Za-z]+-\d+", message):
            raise ValueError("That doesn't look like a ticket ID.")
        return message.upper()
    if field == "deadline":
        return parse_deadline(message.lower())
    if field == "duration_hours":
        return parse_hours(message.lower())
    return message


def parse_deadline(message: str) -> date | None:
    if message in ("none", "no", "no deadline"):
        return None
    if message == "today":
        return TODAY
    if message == "tomorrow":
        return TODAY + timedelta(days=1)
    in_days = re.fullmatch(r"in (\d{1,3}) days?", message)
    if in_days:
        return TODAY + timedelta(days=int(in_days[1]))
    try:
        return date.fromisoformat(message)
    except ValueError:
        raise ValueError("I couldn't read that date.") from None


def parse_hours(message: str) -> int:
    match = re.fullmatch(r"(\d{1,4})\s*(h|hours?|d|days?)?", message)
    if not match:
        raise ValueError("I couldn't read that duration.")
    hours = int(match[1]) * (24 if (match[2] or "").startswith("d") else 1)
    if not 1 <= hours <= MAX_HOURS:
        raise ValueError("Access can last from 1 hour to 7 days.")
    return hours


# --- Button clicks ---


def handle_click(key: tuple, user: str, data: dict) -> list[list[dict]]:
    if user not in DEVELOPERS:
        return [unknown_user_message()]
    if data["action"] == "scenario":
        conversations.pop(key, None)
        return run_scenario(data["key"])

    try:
        result = service.get_request(data["request_id"])
        if result.request.developer_id != user:
            return [[text("Only the developer who made this request can do that.")]]
        if data["action"] == "outcome":
            result = service.record_outcome(result.id, OutcomeInput(outcome=data["outcome"]))
        elif data["action"] == "revoke":
            if result.entitlement is None:
                return [[text("This request has no access to revoke.")]]
            result = service.revoke_entitlement(result.entitlement.id, actor=user)
    except (service.NotFound, service.Conflict) as error:
        return [[text(f"{error}.")]]
    return [decision_card(result)]


def run_scenario(scenario_key: str) -> list[list[dict]]:
    """Demo shortcut: submit prefilled answers as that scenario's developer."""
    request = SCENARIOS[scenario_key].request
    answers = request.model_dump(mode="json")
    answers["duration_hours"] = f"{request.duration_hours} hours"
    lines = []
    for field, question in QUESTIONS.items():
        answer = "None" if answers[field] is None else answers[field]
        lines.append(f"{question.split(' (')[0]} → {answer}")
    name = DEVELOPERS[request.developer_id].name
    interview = [section(f"Demo: {name}'s answers", lines)]
    return [interview, *result_cards(service.submit_request(request))]


# --- Messages ---


def greeting(user: str) -> list[dict]:
    return [
        text(
            f"Hi {DEVELOPERS[user].name}, I'm Porter, the platform team's front door for "
            "premium AI models. I'll ask seven questions, check the evidence, and explain "
            "the decision."
        ),
        text(QUESTIONS["ticket_id"]),
        buttons(SCENARIO_BUTTONS),
    ]


def unknown_user_message() -> list[dict]:
    return [text("I couldn't match you to a developer profile. Please contact the platform team.")]


def result_cards(result: RequestResult) -> list[list[dict]]:
    cards = []
    if result.duplicate:
        cards.append([text("You already have active access for this ticket. Here it is again.")])
    # No evaluations means the ticket check failed, so don't show ticket details.
    if result.evaluations:
        cards.append(evidence_card(result))
    cards.append(decision_card(result))
    return cards
