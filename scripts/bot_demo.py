"""Run the demo scenarios through mock Slack or Teams events.

  python -m scripts.bot_demo                          all three, one click each
  python -m scripts.bot_demo approve --chat           answer each question in chat
  python -m scripts.bot_demo escalate --platform teams
  python -m scripts.bot_demo approve --json           exact payloads

Each run uses a temporary database, so it always starts clean.
"""

import argparse
import html
import json
import os
import tempfile

from backend import bot_adapter, mock_events
from backend.mock_data import SCENARIOS

BUTTON_LABELS = {
    "approve": "Approve case",
    "alternative": "Deny case",
    "escalate": "Escalate case",
}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("scenario", nargs="?", choices=["all", *SCENARIOS], default="all")
    parser.add_argument("--platform", choices=["slack", "teams"], default="slack")
    parser.add_argument("--chat", action="store_true", help="answer the questions one by one")
    parser.add_argument("--json", action="store_true", help="print the exact payloads")
    args = parser.parse_args()

    keys = list(SCENARIOS) if args.scenario == "all" else [args.scenario]
    with tempfile.TemporaryDirectory() as folder:
        os.environ["PORTER_DB"] = os.path.join(folder, "demo.db")
        for key in keys:
            Demo(args.platform, SCENARIOS[key].request, args.json).run(key, args.chat)


class Demo:
    """Plays one developer talking to Porter."""

    def __init__(self, platform: str, request, as_json: bool):
        self.platform = platform
        self.request = request
        self.user = request.developer_id
        self.as_json = as_json
        self.last_replies = []

    def run(self, key: str, chat: bool) -> None:
        if not self.as_json:
            print(f"\n{'=' * 70}\n{SCENARIOS[key].title}\n{'=' * 70}")
        self.say("Hi Porter")
        if chat:
            for answer in self.chat_answers():
                self.say(answer)
        else:
            self.click(BUTTON_LABELS[key])
        if key == "approve":
            self.click("Outcome: achieved")
            self.click("Revoke access")

    def chat_answers(self) -> list[str]:
        request = self.request
        return [
            request.ticket_id,
            request.why_needed,
            request.what_blocked,
            request.impact_if_denied,
            request.deadline.isoformat() if request.deadline else "none",
            f"{request.duration_hours} hours",
            request.expected_outcome,
        ]

    def say(self, message: str) -> None:
        self.send("says", message, "message", message)

    def click(self, label: str) -> None:
        """Click a button that Porter really sent, using the data it carries."""
        self.send("clicks", label, "click", find_button(self.last_replies, label))

    def send(self, verb: str, shown: str, kind: str, content) -> None:
        make_event = getattr(mock_events, f"{self.platform}_{kind}_event")
        handle = getattr(bot_adapter, f"handle_{self.platform}_event")
        event = make_event(self.user, content)
        self.last_replies = handle(event)
        if self.as_json:
            print(json.dumps({"event": event, "replies": self.last_replies}, indent=2,
                             ensure_ascii=False))
            return
        print(f"\n{self.user.title()} {verb}: {shown}")
        for reply in self.last_replies:
            print("\n".join(f"  | {line}" for line in readable_lines(reply)))
            print("  " + "-" * 40)


def find_button(replies: list[dict], label: str) -> dict:
    for reply in replies:
        for block in reply.get("blocks", []):
            for element in block.get("elements", []):
                if element["type"] == "button" and element["text"]["text"] == label:
                    return json.loads(element["value"])
        for attachment in reply.get("attachments", []):
            for element in attachment["content"]["body"]:
                for action in element.get("actions", []):
                    if action["title"] == label:
                        return action["data"]
    raise SystemExit(f"Porter did not offer a button called {label!r}")


def readable_lines(reply: dict) -> list[str]:
    """Show a payload as plain text, roughly as it would look in chat."""
    lines = []
    for block in reply.get("blocks", []):  # Slack
        if "text" in block:
            lines += block["text"]["text"].split("\n")
        for field in block.get("fields", []):
            lines.append(field["text"].replace("\n", " "))
        button_labels = []
        for element in block.get("elements", []):
            if element["type"] == "button":
                button_labels.append(f"[{element['text']['text']}]")
            else:
                lines += element["text"].split("\n")
        if button_labels:
            lines.append(" ".join(button_labels))
    for attachment in reply.get("attachments", []):  # Teams
        for element in attachment["content"]["body"]:
            if element["type"] == "TextBlock":
                lines.append(element["text"])
            elif element["type"] == "FactSet":
                lines += [f"{fact['title']}: {fact['value']}" for fact in element["facts"]]
            elif element["type"] == "Container":
                lines += [item["text"] for item in element["items"]]
            elif element["type"] == "ActionSet":
                lines.append(" ".join(f"[{action['title']}]" for action in element["actions"]))
    return [html.unescape(line) for line in lines]


if __name__ == "__main__":
    main()
