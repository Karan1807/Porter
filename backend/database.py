"""SQLite storage. Plain SQL in, schema objects out; no decisions made here."""

import json
import os
import sqlite3
from contextlib import contextmanager

from backend.schemas import (
    AccessRequest,
    AuditEvent,
    Decision,
    Entitlement,
    EntitlementStatus,
    Evaluation,
    OutcomeInput,
    RequestResult,
    Ticket,
)

TABLES = """
CREATE TABLE IF NOT EXISTS requests (
    id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    developer_id TEXT NOT NULL,
    ticket_id TEXT NOT NULL,
    request_json TEXT NOT NULL,
    ticket_json TEXT,
    evaluations_json TEXT NOT NULL,
    decision_json TEXT NOT NULL,
    outcome_json TEXT
);
CREATE TABLE IF NOT EXISTS entitlements (
    id TEXT PRIMARY KEY,
    request_id TEXT NOT NULL REFERENCES requests(id),
    developer_id TEXT NOT NULL,
    model_id TEXT NOT NULL,
    starts_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    spend_cap_usd REAL NOT NULL,
    status TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    actor TEXT NOT NULL,
    event_type TEXT NOT NULL,
    details_json TEXT NOT NULL
);
"""


@contextmanager
def transaction():
    """Open the database for one all-or-nothing operation.

    BEGIN IMMEDIATE lets one writer in at a time, so two identical requests
    arriving together cannot both create an entitlement.
    """
    conn = sqlite3.connect(os.environ.get("PORTER_DB", "porter.db"), isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        conn.executescript(TABLES)
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        conn.execute("COMMIT")
    finally:
        conn.close()


# --- Requests ---


def insert_request(conn, result: RequestResult) -> None:
    conn.execute(
        "INSERT INTO requests VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL)",
        (
            result.id,
            result.created_at.isoformat(),
            result.request.developer_id,
            result.request.ticket_id,
            result.request.model_dump_json(),
            result.ticket.model_dump_json() if result.ticket else None,
            json.dumps([e.model_dump(mode="json") for e in result.evaluations]),
            result.decision.model_dump_json(),
        ),
    )


def get_request(conn, request_id: str) -> RequestResult | None:
    row = conn.execute("SELECT * FROM requests WHERE id = ?", (request_id,)).fetchone()
    return build_result(conn, row) if row else None


def list_requests(conn) -> list[RequestResult]:
    rows = conn.execute("SELECT * FROM requests ORDER BY created_at DESC").fetchall()
    return [build_result(conn, row) for row in rows]


def build_result(conn, row) -> RequestResult:
    entitlement = conn.execute(
        "SELECT * FROM entitlements WHERE request_id = ?", (row["id"],)
    ).fetchone()
    events = conn.execute(
        "SELECT * FROM audit_events WHERE request_id = ? ORDER BY id", (row["id"],)
    ).fetchall()
    return RequestResult(
        id=row["id"],
        created_at=row["created_at"],
        request=AccessRequest.model_validate_json(row["request_json"]),
        ticket=Ticket.model_validate_json(row["ticket_json"]) if row["ticket_json"] else None,
        evaluations=[Evaluation(**e) for e in json.loads(row["evaluations_json"])],
        decision=Decision.model_validate_json(row["decision_json"]),
        entitlement=Entitlement(**dict(entitlement)) if entitlement else None,
        recorded_outcome=(
            OutcomeInput.model_validate_json(row["outcome_json"]) if row["outcome_json"] else None
        ),
        audit_timeline=[
            AuditEvent(
                request_id=event["request_id"],
                timestamp=event["timestamp"],
                actor=event["actor"],
                event_type=event["event_type"],
                details=json.loads(event["details_json"]),
            )
            for event in events
        ],
    )


def save_outcome(conn, request_id: str, outcome: OutcomeInput) -> None:
    conn.execute(
        "UPDATE requests SET outcome_json = ? WHERE id = ?",
        (outcome.model_dump_json(), request_id),
    )


# --- Entitlements ---


def insert_entitlement(conn, entitlement: Entitlement) -> None:
    conn.execute(
        "INSERT INTO entitlements VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            entitlement.id,
            entitlement.request_id,
            entitlement.developer_id,
            entitlement.model_id,
            entitlement.starts_at.isoformat(),
            entitlement.expires_at.isoformat(),
            entitlement.spend_cap_usd,
            entitlement.status.value,
        ),
    )


def get_entitlement(conn, entitlement_id: str) -> Entitlement | None:
    row = conn.execute("SELECT * FROM entitlements WHERE id = ?", (entitlement_id,)).fetchone()
    return Entitlement(**dict(row)) if row else None


def active_entitlements(conn) -> list[Entitlement]:
    rows = conn.execute(
        "SELECT * FROM entitlements WHERE status = ?", (EntitlementStatus.ACTIVE.value,)
    ).fetchall()
    return [Entitlement(**dict(row)) for row in rows]


def find_active_request_id(conn, developer_id: str, ticket_id: str) -> str | None:
    row = conn.execute(
        """SELECT requests.id FROM requests
           JOIN entitlements ON entitlements.request_id = requests.id
           WHERE requests.developer_id = ? AND requests.ticket_id = ?
             AND entitlements.status = ?""",
        (developer_id, ticket_id, EntitlementStatus.ACTIVE.value),
    ).fetchone()
    return row["id"] if row else None


def set_entitlement_status(conn, entitlement_id: str, status: EntitlementStatus) -> None:
    conn.execute(
        "UPDATE entitlements SET status = ? WHERE id = ?", (status.value, entitlement_id)
    )


# --- Audit log (only ever added to) ---


def add_audit_event(conn, event: AuditEvent) -> None:
    conn.execute(
        """INSERT INTO audit_events (request_id, timestamp, actor, event_type, details_json)
           VALUES (?, ?, ?, ?, ?)""",
        (
            event.request_id,
            event.timestamp.isoformat(),
            event.actor,
            event.event_type,
            json.dumps(event.details),
        ),
    )
