"""Builds the events Slack and Teams would send, trimmed to the fields Porter uses."""

import json


def slack_message_event(user: str, message: str) -> dict:
    return {
        "type": "event_callback",
        "event": {"type": "message", "user": user, "channel": f"D-{user}", "text": message},
    }


def slack_click_event(user: str, data: dict) -> dict:
    return {
        "type": "block_actions",
        "user": {"id": user},
        "channel": {"id": f"D-{user}"},
        "actions": [{"type": "button", "value": json.dumps(data)}],
    }


def teams_message_event(user: str, message: str) -> dict:
    return {
        "type": "message",
        "from": {"id": user},
        "conversation": {"id": f"T-{user}"},
        "text": message,
    }


def teams_click_event(user: str, data: dict) -> dict:
    return {
        "type": "message",
        "from": {"id": user},
        "conversation": {"id": f"T-{user}"},
        "value": data,
    }
