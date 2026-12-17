"""API tests. Each test gets its own empty database."""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from backend import database, mock_data
from backend.main import app
from backend.schemas import TicketStatus


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("PORTER_DB", str(tmp_path / "test.db"))
    return TestClient(app)


def submit(client, key, **changes):
    body = mock_data.SCENARIOS[key].request.model_dump(mode="json") | changes
    return client.post("/requests", json=body)


def event_types(result):
    return [event["event_type"] for event in result["audit_timeline"]]


def test_scenarios_run_end_to_end(client):
    for scenario in client.get("/scenarios").json():
        response = client.post("/requests", json=scenario["request"])
        assert response.status_code == 201
        result = response.json()
        assert result["decision"]["outcome"] == scenario["expected_decision"]
        assert len(result["evaluations"]) == 5
        assert "decision_made" in event_types(result)
        assert client.get(f"/requests/{result['id']}").json() == result
    assert len(client.get("/requests").json()) == 3


def test_only_approval_creates_an_entitlement(client):
    approved = submit(client, "approve").json()
    assert approved["entitlement"]["status"] == "active"
    assert approved["entitlement"]["expires_at"] == approved["decision"]["expiry"]
    assert approved["entitlement"]["spend_cap_usd"] == approved["decision"]["spend_cap_usd"]
    assert submit(client, "alternative").json()["entitlement"] is None
    assert submit(client, "escalate").json()["entitlement"] is None


def test_unknown_ticket_is_saved_and_audited(client):
    result = submit(client, "approve", ticket_id="NOPE-1").json()
    assert result["decision"]["outcome"] == "needs_more_evidence"
    assert event_types(result) == ["request_received", "ticket_checked", "decision_made"]


# Each case changes one scenario's ticket to reach a different policy outcome.
@pytest.mark.parametrize(
    "key, ticket_changes, expected",
    [
        ("approve", {}, "approve"),
        ("approve", {"blocked": False}, "approve_with_limits"),
        ("escalate", {}, "escalate"),
        ("alternative", {}, "recommend_alternative"),
        ("alternative", {"standard_model_attempts": 1, "standard_model_failures": 1}, "deny"),
        ("approve", {"status": TicketStatus.CLOSED}, "needs_more_evidence"),
    ],
)
def test_every_outcome_leaves_a_full_audit_record(
    client, monkeypatch, key, ticket_changes, expected
):
    ticket_id = mock_data.SCENARIOS[key].request.ticket_id
    ticket = mock_data.TICKETS[ticket_id].model_copy(update=ticket_changes)
    monkeypatch.setitem(mock_data.TICKETS, ticket_id, ticket)

    result = submit(client, key).json()
    audit = {event["event_type"]: event["details"] for event in result["audit_timeline"]}

    assert result["decision"]["outcome"] == expected
    assert audit["decision_made"] == result["decision"]
    assert audit["decision_made"]["reasons"]
    assert audit["decision_made"]["policy_version"] == "v1"
    assert audit["ticket_checked"]["ticket"]["id"] == ticket_id
    if expected == "needs_more_evidence":
        assert audit["ticket_checked"]["problems"]
    else:
        assert audit["evaluations_completed"]["evaluations"] == result["evaluations"]


def test_duplicate_returns_the_existing_request(client):
    first = submit(client, "approve").json()
    second = submit(client, "approve")
    assert second.status_code == 200
    assert second.json()["id"] == first["id"]
    assert second.json()["duplicate"] is True
    assert len(client.get("/requests").json()) == 1


def test_revoke_works_once_and_allows_a_new_request(client):
    first = submit(client, "approve").json()
    url = f"/entitlements/{first['entitlement']['id']}/revoke"
    revoked = client.post(url).json()
    assert revoked["entitlement"]["status"] == "revoked"
    assert event_types(revoked)[-1] == "entitlement_revoked"
    assert client.post(url).status_code == 409
    assert submit(client, "approve").json()["id"] != first["id"]


def test_outcome_is_recorded_only_when_access_was_granted(client):
    body = {"outcome": "achieved", "note": "Fix merged"}
    approved = submit(client, "approve").json()
    recorded = client.post(f"/requests/{approved['id']}/outcome", json=body).json()
    assert recorded["recorded_outcome"] == body
    assert event_types(recorded)[-1] == "outcome_recorded"

    escalated = submit(client, "escalate").json()
    assert client.post(f"/requests/{escalated['id']}/outcome", json=body).status_code == 409


def test_active_grants_reserve_team_budget(client, monkeypatch):
    """Maya's $180 cap leaves $240, so $250 more must go to a person."""
    second = mock_data.TICKETS["PAY-4821"].model_copy(update={"id": "PAY-5000"})
    monkeypatch.setitem(mock_data.TICKETS, "PAY-5000", second)
    submit(client, "approve")
    result = submit(client, "approve", ticket_id="PAY-5000", duration_hours=50).json()
    assert result["decision"]["outcome"] == "escalate"


def test_access_expires(client):
    first = submit(client, "approve").json()
    past = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    with database.transaction() as conn:
        conn.execute("UPDATE entitlements SET expires_at = ?", (past,))
    result = client.get(f"/requests/{first['id']}").json()
    assert result["entitlement"]["status"] == "expired"
    assert event_types(result)[-1] == "entitlement_expired"


def test_bad_ids_are_rejected(client):
    assert submit(client, "approve", developer_id="nobody").status_code == 422
    assert submit(client, "approve", model_id="standard").status_code == 422
    assert client.get("/requests/nope").status_code == 404
    assert client.post("/entitlements/nope/revoke").status_code == 404
