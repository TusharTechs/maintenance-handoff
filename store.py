"""Persistent demo shift log, handoff review and work-order ledger."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Iterator
from uuid import uuid4

WORK_ORDER = "WO-1042"
OTHER_ORDER = "WO-2099"
INCOMING = "Maya Chen"
OUTGOING = "Eli Romero"

SOURCES = (
    {
        "id": "SL-018",
        "title": "Line 2 shift log",
        "detail": "Carton label alignment drift observed at 09:20 and 10:05 on packaging lane P-02. Operators flagged the affected cartons for the existing quality review.",
    },
    {
        "id": WORK_ORDER,
        "title": "Open maintenance work order",
        "detail": "Recurring label alignment observation for lane P-02. Follow-up is pending with the incoming shift. The work order is open and no follow-up has been recorded in this handoff.",
    },
)
ORDERS = {
    WORK_ORDER: "Line 2 · Carton label alignment",
    OTHER_ORDER: "Line 4 · Carton counter observation",
}


@dataclass(frozen=True)
class WorksiteCase:
    title: str
    area: str
    work_order_id: str
    shift_ref: str
    shift_text: str
    work_order_text: str
    outgoing_subject: str
    outgoing_name: str
    incoming_subject: str
    incoming_name: str

    def sources(self) -> tuple[dict[str, str], ...]:
        return (
            {"id": self.shift_ref, "title": "Shift log", "detail": self.shift_text},
            {"id": self.work_order_id, "title": "Work-order record", "detail": self.work_order_text},
        )


class Conflict(Exception):
    """The handoff is missing a current, reviewed authorization."""


class InvalidDraft(Exception):
    """The reviewed text is missing a required source or exceeds the note size."""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def database() -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(os.environ.get("HANDOFF_DB", "handoff.sqlite3"), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def initialize() -> None:
    with database() as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS handoffs (
                id TEXT PRIMARY KEY, created_at TEXT NOT NULL,
                version INTEGER NOT NULL DEFAULT 0, draft TEXT,
                digest TEXT, model TEXT, accepted_by TEXT, accepted_at TEXT
            );
            CREATE TABLE IF NOT EXISTS work_order_notes (
                id TEXT PRIMARY KEY, work_order_id TEXT NOT NULL,
                handoff_id TEXT NOT NULL REFERENCES handoffs(id),
                version INTEGER NOT NULL, note TEXT NOT NULL,
                request_id TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL,
                UNIQUE (handoff_id, version)
            );
            CREATE TABLE IF NOT EXISTS decisions (
                request_id TEXT PRIMARY KEY,
                handoff_id TEXT NOT NULL REFERENCES handoffs(id),
                created_at TEXT NOT NULL, evidence TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS review_history (
                id INTEGER PRIMARY KEY,
                handoff_id TEXT NOT NULL REFERENCES handoffs(id),
                version INTEGER NOT NULL, action TEXT NOT NULL, actor TEXT NOT NULL,
                created_at TEXT NOT NULL, detail TEXT, duration_ms INTEGER
            );
            CREATE TABLE IF NOT EXISTS publication_requests (
                request_id TEXT PRIMARY KEY,
                handoff_id TEXT NOT NULL REFERENCES handoffs(id),
                version INTEGER NOT NULL, expires_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS worksite_cases (
                handoff_id TEXT PRIMARY KEY REFERENCES handoffs(id),
                title TEXT NOT NULL, area TEXT NOT NULL, work_order_id TEXT NOT NULL,
                shift_ref TEXT NOT NULL, shift_text TEXT NOT NULL, work_order_text TEXT NOT NULL,
                outgoing_subject TEXT NOT NULL, outgoing_name TEXT NOT NULL,
                incoming_subject TEXT NOT NULL, incoming_name TEXT NOT NULL, accepted_subject TEXT
            );
            CREATE INDEX IF NOT EXISTS worksite_incoming ON worksite_cases(incoming_subject);
            CREATE INDEX IF NOT EXISTS worksite_outgoing ON worksite_cases(outgoing_subject);
            CREATE INDEX IF NOT EXISTS notes_work_order ON work_order_notes(work_order_id, created_at);
            CREATE INDEX IF NOT EXISTS decisions_handoff ON decisions(handoff_id);
            CREATE INDEX IF NOT EXISTS review_history_handoff ON review_history(handoff_id, action, version);
            CREATE TABLE IF NOT EXISTS worksite_sessions (
                fingerprint TEXT PRIMARY KEY, subject TEXT NOT NULL, expires_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS maintainx_outbox (
                note_id TEXT PRIMARY KEY REFERENCES work_order_notes(id), remote_order_id INTEGER NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('queued', 'sending', 'confirmed', 'rejected', 'reconcile')),
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL, remote_comment_id INTEGER, detail TEXT
            );
            """
        )


def _session_fingerprint(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def save_session(token: str, subject: str, expires_at: int, current_time: int) -> None:
    with database() as conn:
        conn.execute("DELETE FROM worksite_sessions WHERE expires_at <= ?", (current_time,))
        conn.execute("INSERT INTO worksite_sessions VALUES (?, ?, ?)", (_session_fingerprint(token), subject, expires_at))


def session_subject(token: str, current_time: int) -> str | None:
    with database() as conn:
        row = conn.execute(
            "SELECT subject FROM worksite_sessions WHERE fingerprint = ? AND expires_at > ?",
            (_session_fingerprint(token), current_time),
        ).fetchone()
    return row["subject"] if row else None


def end_session(token: str) -> None:
    with database() as conn:
        conn.execute("DELETE FROM worksite_sessions WHERE fingerprint = ?", (_session_fingerprint(token),))


def new_handoff() -> str:
    handoff_id = f"HF-{uuid4().hex[:8].upper()}"
    with database() as conn:
        conn.execute("INSERT INTO handoffs (id, created_at) VALUES (?, ?)", (handoff_id, now()))
    return handoff_id


def new_worksite_case(record: WorksiteCase) -> str:
    handoff_id = f"HF-{uuid4().hex[:14].upper()}"
    with database() as conn:
        conn.execute("INSERT INTO handoffs (id, created_at) VALUES (?, ?)", (handoff_id, now()))
        conn.execute(
            """INSERT INTO worksite_cases
               (handoff_id, title, area, work_order_id, shift_ref, shift_text, work_order_text,
                outgoing_subject, outgoing_name, incoming_subject, incoming_name)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (handoff_id, record.title, record.area, record.work_order_id, record.shift_ref,
             record.shift_text, record.work_order_text, record.outgoing_subject, record.outgoing_name,
             record.incoming_subject, record.incoming_name),
        )
    return handoff_id


def worksite_membership(handoff_id: str) -> tuple[str, str] | None:
    with database() as conn:
        row = conn.execute(
            "SELECT outgoing_subject, incoming_subject FROM worksite_cases WHERE handoff_id = ?", (handoff_id,)
        ).fetchone()
    return (row["outgoing_subject"], row["incoming_subject"]) if row else None


def list_worksite_cases(subject: str, planner: bool) -> list[dict]:
    with database() as conn:
        rows = conn.execute(
            """SELECT h.id, c.title, c.area, c.work_order_id, h.created_at,
                      CASE
                        WHEN o.status = 'confirmed' THEN 'Confirmed in MaintainX'
                        WHEN o.status IN ('queued', 'sending') THEN 'MaintainX delivery pending'
                        WHEN o.status IN ('rejected', 'reconcile') THEN 'Review MaintainX delivery'
                        WHEN n.id IS NOT NULL AND EXISTS (
                             SELECT 1 FROM decisions d WHERE d.handoff_id = h.id
                             AND json_extract(d.evidence, '$.note_id') = n.id
                             AND json_extract(d.evidence, '$.status') IN ('written', 'already_written')
                        ) THEN 'Verified in local tracker'
                        WHEN n.id IS NOT NULL THEN 'Needs runtime verification'
                        WHEN (
                             SELECT json_extract(d.evidence, '$.status') FROM decisions d WHERE d.handoff_id = h.id
                             AND json_extract(d.evidence, '$.mode') = 'publish'
                             AND json_extract(d.evidence, '$.revision') = h.version
                             ORDER BY d.rowid DESC LIMIT 1
                        ) IN ('pending', 'unverified') THEN 'Check publication'
                        WHEN h.accepted_by IS NOT NULL THEN 'Accepted'
                        WHEN h.draft IS NOT NULL THEN 'Needs approval'
                        ELSE 'Awaiting draft' END AS status
               FROM worksite_cases c JOIN handoffs h ON h.id = c.handoff_id
               LEFT JOIN work_order_notes n ON n.handoff_id = h.id AND n.version = h.version
               LEFT JOIN maintainx_outbox o ON o.note_id = n.id
               WHERE ? OR c.incoming_subject = ? OR c.outgoing_subject = ?
               ORDER BY h.rowid DESC LIMIT 100""",
            (planner, subject, subject),
        ).fetchall()
    return [dict(row) for row in rows]


def worksite_metrics() -> list[sqlite3.Row]:
    cutoff = (datetime.now(timezone.utc) - timedelta(days=90)).isoformat(timespec="seconds")
    with database() as conn:
        return conn.execute(
            """SELECT h.id, h.created_at,
                      (SELECT duration_ms FROM review_history
                       WHERE handoff_id = h.id AND version = 1 AND action = 'drafted') AS initial_model_ms,
                      unixepoch(h.accepted_at) - unixepoch(h.created_at) AS seconds_to_accepted_revision,
                      (SELECT COUNT(*) FROM review_history WHERE handoff_id = h.id AND action = 'reopened')
                          AS approvals_reopened,
                      n.created_at AS note_saved_at,
                      (SELECT COALESCE(json_extract(d.evidence, '$.verified_at'), d.created_at)
                       FROM decisions d WHERE d.handoff_id = h.id
                       AND json_extract(d.evidence, '$.note_id') = n.id
                       AND json_extract(d.evidence, '$.status') IN ('written', 'already_written')
                       ORDER BY d.rowid LIMIT 1) AS publication_verified_at,
                      o.status AS cmms_status
               FROM worksite_cases c JOIN handoffs h ON h.id = c.handoff_id
               LEFT JOIN work_order_notes n ON n.handoff_id = h.id AND n.version = h.version
               LEFT JOIN maintainx_outbox o ON o.note_id = n.id
               WHERE h.created_at >= ?
               ORDER BY h.rowid DESC""", (cutoff,),
        ).fetchall()


def latest_handoff() -> str:
    with database() as conn:
        row = conn.execute(
            """SELECT id FROM handoffs WHERE NOT EXISTS
               (SELECT 1 FROM worksite_cases WHERE handoff_id = handoffs.id) ORDER BY rowid DESC LIMIT 1"""
        ).fetchone()
    return row["id"] if row else new_handoff()


def get_handoff(conn: sqlite3.Connection, handoff_id: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM handoffs WHERE id = ?", (handoff_id,)).fetchone()
    if row is None:
        raise Conflict("Handoff does not exist.")
    return row


def _case(conn: sqlite3.Connection, handoff_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM worksite_cases WHERE handoff_id = ?", (handoff_id,)).fetchone()


def _case_sources(case: sqlite3.Row | None) -> tuple[dict[str, str], ...]:
    if case is None:
        return SOURCES
    record = WorksiteCase(**{key: case[key] for key in WorksiteCase.__dataclass_fields__})
    return record.sources()


def _review_digest(handoff_id: str, work_order_id: str, version: int, draft: str) -> str:
    approved = json.dumps([handoff_id, work_order_id, version, draft], ensure_ascii=False)
    return hashlib.sha256(approved.encode()).hexdigest()


def validate_draft(draft: str, sources: tuple[dict[str, str], ...] = SOURCES) -> str:
    note = " ".join(draft.split())
    if not note or len(note) > 750:
        raise InvalidDraft("Enter a note of 1–750 characters.")
    allowed_citations = {source["id"] for source in sources}
    citations = set(re.findall(r"\[([^\[\]]+)\]", note))
    if citations != allowed_citations:
        expected = " and ".join(f"[{source['id']}]" for source in sources)
        raise InvalidDraft(f"Cite both source records using {expected}.")
    return note


def record_review(conn, handoff_id, version, action, actor, detail=None, duration_ms=None):
    conn.execute(
        """INSERT INTO review_history
           (handoff_id, version, action, actor, created_at, detail, duration_ms)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (handoff_id, version, action, actor, now(), detail, duration_ms),
    )


def save_draft(
    handoff_id: str, expected_version: int, draft: str, model: str | None, duration_ms: int | None = None,
    *, manual_subject: str | None = None,
) -> None:
    with database() as conn:
        conn.execute("BEGIN IMMEDIATE")
        current = get_handoff(conn, handoff_id)
        case = _case(conn, handoff_id)
        if current["version"] != expected_version or current["accepted_by"]:
            raise Conflict("The handoff changed while the draft was being prepared.")
        if manual_subject is not None and (case is None or current["draft"] is not None):
            raise Conflict("Open the current draft to continue this handoff.")
        draft = validate_draft(draft, _case_sources(case))
        work_order = case["work_order_id"] if case else WORK_ORDER
        version = expected_version + 1
        conn.execute(
            "UPDATE handoffs SET version = ?, draft = ?, digest = ?, model = ? WHERE id = ?",
            (version, draft, _review_digest(handoff_id, work_order, version, draft), model, handoff_id),
        )
        action, actor = ("drafted", "Maintenance agent")
        if manual_subject is not None:
            action, actor = ("manual", _reviewer(case, manual_subject))
        record_review(conn, handoff_id, version, action, actor, draft, duration_ms)


def _reviewer(case: sqlite3.Row | None, subject: str | None) -> str:
    if case is None:
        return INCOMING
    if subject != case["incoming_subject"]:
        raise Conflict("Only the assigned incoming supervisor can review this handoff.")
    return case["incoming_name"]


def edit_draft(handoff_id: str, expected_digest: str, draft: str, subject: str | None = None) -> None:
    with database() as conn:
        conn.execute("BEGIN IMMEDIATE")
        current = get_handoff(conn, handoff_id)
        case = _case(conn, handoff_id)
        reviewer = _reviewer(case, subject)
        draft = validate_draft(draft, _case_sources(case))
        if current["draft"] is None or current["digest"] != expected_digest:
            raise Conflict("The review changed. Reopen the current draft before editing.")
        if current["draft"] == draft:
            return
        published = conn.execute("SELECT 1 FROM work_order_notes WHERE handoff_id = ?", (handoff_id,)).fetchone()
        if published:
            raise Conflict("This handoff has been published. Start a new handoff for a correction.")
        version = current["version"] + 1
        work_order = case["work_order_id"] if case else WORK_ORDER
        conn.execute(
            """UPDATE handoffs SET version = ?, draft = ?, digest = ?, accepted_by = NULL, accepted_at = NULL
               WHERE id = ?""",
            (version, draft, _review_digest(handoff_id, work_order, version, draft), handoff_id),
        )
        if case:
            conn.execute("UPDATE worksite_cases SET accepted_subject = NULL WHERE handoff_id = ?", (handoff_id,))
        action = "reopened" if current["accepted_at"] else "edited"
        record_review(conn, handoff_id, version, action, reviewer, draft)


def accept(handoff_id: str, digest: str, subject: str | None = None) -> None:
    with database() as conn:
        conn.execute("BEGIN IMMEDIATE")
        current = get_handoff(conn, handoff_id)
        case = _case(conn, handoff_id)
        reviewer = _reviewer(case, subject)
        if not current["draft"] or current["digest"] != digest:
            raise Conflict("Review the current draft before accepting the handoff.")
        if current["accepted_at"] is None:
            conn.execute(
                "UPDATE handoffs SET accepted_by = ?, accepted_at = ? WHERE id = ?",
                (reviewer, now(), handoff_id),
            )
            if case:
                conn.execute("UPDATE worksite_cases SET accepted_subject = ? WHERE handoff_id = ?", (subject, handoff_id))
            record_review(conn, handoff_id, current["version"], "accepted", reviewer)


def authorize_publication(
    handoff_id: str, version: int, review_digest: str, request_id: str, subject: str | None = None,
    *, attempt: dict | None = None,
) -> None:
    """Reserve a short-lived write for a specific, still accepted revision."""
    expires = (datetime.now(timezone.utc) + timedelta(minutes=3)).isoformat(timespec="seconds")
    with database() as conn:
        conn.execute("BEGIN IMMEDIATE")
        current = get_handoff(conn, handoff_id)
        case = _case(conn, handoff_id)
        reviewer = _reviewer(case, subject)
        if (current["accepted_by"] != reviewer or current["version"] != version or current["digest"] != review_digest
                or (case and case["accepted_subject"] != subject)):
            raise Conflict("The handoff changed. Accept the current revision before publishing.")
        conn.execute(
            "INSERT INTO publication_requests (request_id, handoff_id, version, expires_at) VALUES (?, ?, ?, ?)",
            (request_id, handoff_id, version, expires),
        )
        if attempt is not None:
            conn.execute(
                "INSERT INTO decisions VALUES (?, ?, ?, ?)",
                (request_id, handoff_id, now(), json.dumps(attempt)),
            )


def close_publication(request_id: str) -> None:
    with database() as conn:
        conn.execute("DELETE FROM publication_requests WHERE request_id = ?", (request_id,))


def append_note(work_order_id: str, handoff_id: str, review_digest: str, request_id: str) -> dict:
    """Write the exact accepted content. This handler runs only behind the MCP proxy."""
    with database() as conn:
        conn.execute("BEGIN IMMEDIATE")
        current = get_handoff(conn, handoff_id)
        case = _case(conn, handoff_id)
        accepted = (case["accepted_subject"] == case["incoming_subject"] if case else current["accepted_by"] == INCOMING)
        if (os.environ.get("HANDOFF_PROFILE") == "pilot" and case is None) or (
            work_order_id != (case["work_order_id"] if case else WORK_ORDER) or not accepted
        ):
            raise Conflict("The accepted handoff does not authorize this work order.")
        if not review_digest or current["digest"] != review_digest:
            raise Conflict("The reviewed draft version is no longer current.")
        permit = conn.execute(
            """SELECT 1 FROM publication_requests
               WHERE request_id = ? AND handoff_id = ? AND version = ? AND expires_at >= ?""",
            (request_id, handoff_id, current["version"], now()),
        ).fetchone()
        if not permit:
            raise Conflict("This request has no active publication authorization.")
        prior = conn.execute(
            "SELECT id, work_order_id FROM work_order_notes WHERE handoff_id = ? AND version = ?",
            (handoff_id, current["version"]),
        ).fetchone()
        if prior:
            return {"note_id": prior["id"], "work_order_id": prior["work_order_id"], "status": "already_saved"}
        note_id = f"NOTE-{uuid4().hex[:8].upper()}"
        conn.execute(
            """INSERT INTO work_order_notes
               (id, work_order_id, handoff_id, version, note, request_id, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (note_id, work_order_id, handoff_id, current["version"], current["draft"], request_id, now()),
        )
    return {"note_id": note_id, "work_order_id": work_order_id, "status": "saved"}


def count_notes(handoff_id: str, work_order_id: str) -> int:
    with database() as conn:
        return conn.execute(
            "SELECT COUNT(*) FROM work_order_notes WHERE handoff_id = ? AND work_order_id = ?",
            (handoff_id, work_order_id),
        ).fetchone()[0]


def get_reviewed_note(handoff_id: str, work_order_id: str, version: int) -> dict | None:
    with database() as conn:
        row = conn.execute(
            "SELECT * FROM work_order_notes WHERE handoff_id = ? AND work_order_id = ? AND version = ?",
            (handoff_id, work_order_id, version),
        ).fetchone()
        return dict(row) if row else None


def _enqueue_verified_delivery(conn, handoff_id: str, evidence: dict, remote_order_id: int | None) -> None:
    audit = evidence.get("runtime_audit") or {}
    if (remote_order_id is not None and evidence.get("note_id") and evidence["status"] in ("written", "already_written")
            and audit.get("allowed") is True and audit.get("result") == "success" and audit.get("terminal_stage") == "upstream"):
        conn.execute(
            """INSERT INTO maintainx_outbox (note_id, remote_order_id, status, created_at, updated_at)
               SELECT id, ?, 'queued', ?, ? FROM work_order_notes WHERE id = ? AND handoff_id = ?
               ON CONFLICT(note_id) DO NOTHING""",
            (remote_order_id, now(), now(), evidence["note_id"], handoff_id),
        )


def save_decision(handoff_id: str, request_id: str, evidence: dict, remote_order_id: int | None = None) -> None:
    with database() as conn:
        conn.execute(
            "INSERT INTO decisions VALUES (?, ?, ?, ?)",
            (request_id, handoff_id, now(), json.dumps(evidence)),
        )
        _enqueue_verified_delivery(conn, handoff_id, evidence, remote_order_id)


def publication_attempt(handoff_id: str, request_id: str) -> tuple[dict, bool]:
    with database() as conn:
        row = conn.execute(
            """SELECT d.evidence, EXISTS (
                   SELECT 1 FROM publication_requests p WHERE p.request_id = d.request_id AND p.expires_at >= ?
               ) AS active
               FROM decisions d
               WHERE d.handoff_id = ? AND d.request_id = ? AND json_extract(d.evidence, '$.mode') = 'publish'""",
            (now(), handoff_id, request_id),
        ).fetchone()
    if row is None:
        raise Conflict("No publication attempt matches this handoff and request.")
    return json.loads(row["evidence"]), bool(row["active"])


def finish_publication(handoff_id: str, evidence: dict, remote_order_id: int | None = None) -> dict:
    """Settle the original attempt once, without overwriting a recorded final decision."""
    request_id = evidence["request_id"]
    with database() as conn:
        conn.execute("BEGIN IMMEDIATE")
        saved = conn.execute(
            """UPDATE decisions SET evidence = ? WHERE request_id = ? AND handoff_id = ?
               AND json_extract(evidence, '$.status') IN ('pending', 'unverified')""",
            (json.dumps(evidence), request_id, handoff_id),
        )
        if saved.rowcount:
            _enqueue_verified_delivery(conn, handoff_id, evidence, remote_order_id)
            return evidence
        row = conn.execute(
            "SELECT evidence FROM decisions WHERE request_id = ? AND handoff_id = ?", (request_id, handoff_id)
        ).fetchone()
        if row is None:
            raise Conflict("The original publication attempt is unavailable.")
        return json.loads(row["evidence"])


def next_delivery() -> dict | None:
    cutoff = (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat(timespec="seconds")
    with database() as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            """UPDATE maintainx_outbox SET status = 'reconcile', detail = 'Delivery attempt was interrupted.', updated_at = ?
               WHERE status = 'sending' AND updated_at < ?""",
            (now(), cutoff),
        )
        row = conn.execute(
            """SELECT o.note_id, o.remote_order_id, n.handoff_id, n.note FROM maintainx_outbox o
               JOIN work_order_notes n ON n.id = o.note_id WHERE o.status = 'queued' ORDER BY o.rowid LIMIT 1"""
        ).fetchone()
        if row:
            conn.execute("UPDATE maintainx_outbox SET status = 'sending', updated_at = ? WHERE note_id = ?", (now(), row["note_id"]))
    return dict(row) if row else None


def pending_reconciliation(note_id: str) -> dict | None:
    with database() as conn:
        row = conn.execute(
            """SELECT o.note_id, o.remote_order_id, n.handoff_id, n.note FROM maintainx_outbox o
               JOIN work_order_notes n ON n.id = o.note_id WHERE o.note_id = ? AND o.status = 'reconcile'""",
            (note_id,),
        ).fetchone()
    return dict(row) if row else None


def resolve_delivery(note_id: str, status: str, detail: str, remote_comment_id: int | None = None) -> None:
    with database() as conn:
        conn.execute(
            """UPDATE maintainx_outbox SET status = ?, detail = ?, remote_comment_id = ?, updated_at = ?
               WHERE note_id = ? AND status IN ('sending', 'reconcile')""",
            (status, detail, remote_comment_id, now(), note_id),
        )


def get_state(handoff_id: str) -> dict:
    with database() as conn:
        handoff = dict(get_handoff(conn, handoff_id))
        case = _case(conn, handoff_id)
        decisions = conn.execute(
            "SELECT evidence FROM decisions WHERE handoff_id = ? ORDER BY rowid",
            (handoff_id,),
        ).fetchall()
        notes = conn.execute(
            """SELECT n.*, o.status AS cmms_status, o.remote_comment_id AS cmms_comment_id, o.detail AS cmms_detail
               FROM work_order_notes n LEFT JOIN maintainx_outbox o ON o.note_id = n.id
               WHERE n.handoff_id = ? ORDER BY n.rowid""",
            (handoff_id,),
        ).fetchall()
        history = conn.execute(
            """SELECT version, action, actor, created_at, detail, duration_ms FROM review_history
               WHERE handoff_id = ? ORDER BY id""",
            (handoff_id,),
        ).fetchall()
    return {
        "handoff": handoff,
        "title": case["title"] if case else "Carton label alignment",
        "area": case["area"] if case else "Line 02",
        "sources": _case_sources(case),
        "orders": {case["work_order_id"]: case["title"]} if case else ORDERS,
        "work_order_id": case["work_order_id"] if case else WORK_ORDER,
        "other_order_id": None if case else OTHER_ORDER,
        "incoming": case["incoming_name"] if case else INCOMING,
        "outgoing": case["outgoing_name"] if case else OUTGOING,
        "decisions": [json.loads(row["evidence"]) for row in decisions],
        "notes": [dict(row) for row in notes],
        "review_history": [dict(row) for row in history],
    }
