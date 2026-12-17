"""Bot tests: mock Slack and Teams events in, real payloads out."""

import json

import pytest

from backend import bot_adapter, mock_data, mock_events, service
from backend.cards import DECISION_HEADLINES
from scripts.bot_demo import BUTTON_LABELS, find_button


class Chat:
    def __init__(self, platform, user):
        self.platform, self.user, self.replies = platform, user, []

    def say(self, message):
        return self.send("message", message)

    def click(self, label):
        return self.send("click", find_button(self.replies, label))

    def send(self, kind, content):
        event = getattr(mock_events, f"{self.platform}_{kind}_event")(self.user, content)
        self.replies = getattr(bot_adapter, f"handle_{self.platform}_event")(event)
        return json.dumps(self.replies, ensure_ascii=False)


@pytest.fixture(autouse=True)
def clean_state(tmp_path, monkeypatch):
    monkeypatch.setenv("PORTER_DB", str(tmp_path / "test.db"))
    bot_adapter.conversations.clear()


@pytest.fixture(params=["slack", "teams"])
def platform(request):
    return request.param


def answer_all(chat, ticket_id="PAY-4821", deadline="today"):
    chat.say("hi")
    for answer in [ticket_id, "Standard model failed", "The fix", "Failures go on", deadline, "24 hours"]:
        chat.say(answer)
    return chat.say("Merged fix")


@pytest.mark.parametrize("key", mock_data.SCENARIOS)
def test_scenario_button_shows_evidence_and_decision(platform, key):
    scenario = mock_data.SCENARIOS[key]
    chat = Chat(platform, scenario.request.developer_id)
    chat.say("hi")
    shown = chat.click(BUTTON_LABELS[key])
    assert len(chat.replies) == 3  # answers, evidence, decision
    assert f"Evidence for {scenario.request.ticket_id}" in shown
    assert DECISION_HEADLINES[scenario.expected_decision] in shown
    assert "Audit timeline" in shown


def test_questions_are_asked_in_order(platform):
    chat = Chat(platform, "maya")
    questions = list(bot_adapter.QUESTIONS.values())
    assert questions[0] in chat.say("hi")
    answers = ["pay-4821", "It failed", "The fix", "Failures", "today", "1 day"]
    for answer, next_question in zip(answers, questions[1:]):
        assert next_question in chat.say(answer)
    assert "Approved: temporary access" in chat.say("Merged fix")


def test_unreadable_answers_are_asked_again():
    chat = Chat("slack", "maya")
    chat.say("hi")
    assert "doesn't look like a ticket ID" in chat.say("<!channel>")
    for answer in ["PAY-4821", "Why", "What", "Impact"]:
        chat.say(answer)
    assert "couldn't read that date" in chat.say("soonish")
    chat.say("none")
    assert "from 1 hour to 7 days" in chat.say("30 days")


def test_outcome_and_revoke_buttons(platform):
    chat = Chat(platform, "maya")
    answer_all(chat)
    assert "Outcome recorded (maya)" in chat.click("Outcome: achieved")
    shown = chat.click("Revoke access")
    assert "🔒 Access revoked" in shown
    assert "Access revoked (maya)" in shown
    assert service.list_requests()[0].entitlement_status.value == "revoked"


def test_other_developers_cannot_use_the_buttons(platform):
    maya = Chat(platform, "maya")
    answer_all(maya)
    rohan = Chat(platform, "rohan")
    rohan.replies = maya.replies
    assert "Only the developer who made this request" in rohan.click("Revoke access")
    assert service.list_requests()[0].entitlement_status.value == "active"


def test_someone_elses_ticket_details_are_not_shown(platform):
    shown = answer_all(Chat(platform, "rohan"), ticket_id="SEC-209")
    assert "SEC-209 is not assigned to you" in shown
    assert "Migrate auth tokens" not in shown


def test_repeat_request_returns_existing_access(platform):
    chat = Chat(platform, "maya")
    answer_all(chat)
    assert "already have active access" in answer_all(chat)
    assert len(service.list_requests()) == 1


def test_ticket_text_cannot_create_mentions_or_links(platform, monkeypatch):
    ticket = mock_data.TICKETS["PAY-4821"]
    hostile = ticket.model_copy(update={"title": "<!channel> [click](http://bad.example)"})
    monkeypatch.setitem(mock_data.TICKETS, "PAY-4821", hostile)
    shown = answer_all(Chat(platform, "maya"))
    assert ("<!channel>" if platform == "slack" else "](http") not in shown


def test_unknown_user_is_turned_away(platform):
    assert "couldn't match you" in Chat(platform, "stranger").say("hi")
