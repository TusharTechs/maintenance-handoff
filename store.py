"""Persistent demo shift log, handoff review and work-order ledger."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from contextlib import contextmanager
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
            """
        )


def new_handoff() -> str:
    handoff_id = f"HF-{uuid4().hex[:8].upper()}"
    with database() as conn:
        conn.execute("INSERT INTO handoffs (id, created_at) VALUES (?, ?)", (handoff_id, now()))
    return handoff_id


def latest_handoff() -> str:
    with database() as conn:
        row = conn.execute("SELECT id FROM handoffs ORDER BY rowid DESC LIMIT 1").fetchone()
    return row["id"] if row else new_handoff()


def get_handoff(conn: sqlite3.Connection, handoff_id: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM handoffs WHERE id = ?", (handoff_id,)).fetchone()
    if row is None:
        raise Conflict("Handoff does not exist.")
    return row


def _review_digest(handoff_id: str, version: int, draft: str) -> str:
    approved = json.dumps([handoff_id, WORK_ORDER, version, draft], ensure_ascii=False)
    return hashlib.sha256(approved.encode()).hexdigest()


def validate_draft(draft: str) -> str:
    note = " ".join(draft.split())
    if not note or len(note) > 750:
        raise InvalidDraft("Enter a note of 1–750 characters.")
    allowed_citations = {source["id"] for source in SOURCES}
    citations = set(re.findall(r"\[([^\[\]]+)\]", note))
    if citations != allowed_citations:
        raise InvalidDraft("Cite both source records using [SL-018] and [WO-1042].")
    return note


def record_review(conn, handoff_id, version, action, actor, detail=None, duration_ms=None):
    conn.execute(
        """INSERT INTO review_history
           (handoff_id, version, action, actor, created_at, detail, duration_ms)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (handoff_id, version, action, actor, now(), detail, duration_ms),
    )


def save_draft(handoff_id: str, expected_version: int, draft: str, model: str, duration_ms: int | None = None) -> None:
    draft = validate_draft(draft)
    with database() as conn:
        conn.execute("BEGIN IMMEDIATE")
        current = get_handoff(conn, handoff_id)
        if current["version"] != expected_version or current["accepted_by"]:
            raise Conflict("The handoff changed while the draft was being prepared.")
        version = expected_version + 1
        conn.execute(
            "UPDATE handoffs SET version = ?, draft = ?, digest = ?, model = ? WHERE id = ?",
            (version, draft, _review_digest(handoff_id, version, draft), model, handoff_id),
        )
        record_review(conn, handoff_id, version, "drafted", "Maintenance agent", draft, duration_ms)


def edit_draft(handoff_id: str, expected_digest: str, draft: str) -> None:
    draft = validate_draft(draft)
    with database() as conn:
        conn.execute("BEGIN IMMEDIATE")
        current = get_handoff(conn, handoff_id)
        if current["draft"] is None or current["digest"] != expected_digest:
            raise Conflict("The review changed. Reopen the current draft before editing.")
        if current["draft"] == draft:
            return
        published = conn.execute("SELECT 1 FROM work_order_notes WHERE handoff_id = ?", (handoff_id,)).fetchone()
        if published:
            raise Conflict("This handoff has been published. Start a new handoff for a correction.")
        version = current["version"] + 1
        conn.execute(
            """UPDATE handoffs SET version = ?, draft = ?, digest = ?, accepted_by = NULL, accepted_at = NULL
               WHERE id = ?""",
            (version, draft, _review_digest(handoff_id, version, draft), handoff_id),
        )
        action = "reopened" if current["accepted_at"] else "edited"
        record_review(conn, handoff_id, version, action, INCOMING, draft)


def accept(handoff_id: str, digest: str) -> None:
    with database() as conn:
        conn.execute("BEGIN IMMEDIATE")
        current = get_handoff(conn, handoff_id)
        if not current["draft"] or current["digest"] != digest:
            raise Conflict("Review the current draft before accepting the handoff.")
        if current["accepted_at"] is None:
            conn.execute(
                "UPDATE handoffs SET accepted_by = ?, accepted_at = ? WHERE id = ?",
                (INCOMING, now(), handoff_id),
            )
            record_review(conn, handoff_id, current["version"], "accepted", INCOMING)


def authorize_publication(handoff_id: str, version: int, review_digest: str, request_id: str) -> None:
    """Reserve a short-lived write for a specific, still accepted revision."""
    expires = (datetime.now(timezone.utc) + timedelta(minutes=3)).isoformat(timespec="seconds")
    with database() as conn:
        conn.execute("BEGIN IMMEDIATE")
        current = get_handoff(conn, handoff_id)
        if current["accepted_by"] != INCOMING or current["version"] != version or current["digest"] != review_digest:
            raise Conflict("The handoff changed. Accept the current revision before publishing.")
        conn.execute(
            "INSERT INTO publication_requests (request_id, handoff_id, version, expires_at) VALUES (?, ?, ?, ?)",
            (request_id, handoff_id, version, expires),
        )


def close_publication(request_id: str) -> None:
    with database() as conn:
        conn.execute("DELETE FROM publication_requests WHERE request_id = ?", (request_id,))


def append_note(work_order_id: str, handoff_id: str, review_digest: str, request_id: str) -> dict:
    """Write the exact accepted content. This handler runs only behind the MCP proxy."""
    with database() as conn:
        conn.execute("BEGIN IMMEDIATE")
        current = get_handoff(conn, handoff_id)
        if work_order_id != WORK_ORDER or current["accepted_by"] != INCOMING:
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


def save_decision(handoff_id: str, request_id: str, evidence: dict) -> None:
    with database() as conn:
        conn.execute(
            "INSERT INTO decisions VALUES (?, ?, ?, ?)",
            (request_id, handoff_id, now(), json.dumps(evidence)),
        )


def get_state(handoff_id: str) -> dict:
    with database() as conn:
        handoff = dict(get_handoff(conn, handoff_id))
        decisions = conn.execute(
            "SELECT evidence FROM decisions WHERE handoff_id = ? ORDER BY rowid",
            (handoff_id,),
        ).fetchall()
        notes = conn.execute(
            "SELECT * FROM work_order_notes WHERE handoff_id = ? ORDER BY rowid",
            (handoff_id,),
        ).fetchall()
        history = conn.execute(
            """SELECT version, action, actor, created_at, detail, duration_ms FROM review_history
               WHERE handoff_id = ? ORDER BY id""",
            (handoff_id,),
        ).fetchall()
    return {
        "handoff": handoff,
        "sources": SOURCES,
        "orders": ORDERS,
        "work_order_id": WORK_ORDER,
        "other_order_id": OTHER_ORDER,
        "incoming": INCOMING,
        "outgoing": OUTGOING,
        "decisions": [json.loads(row["evidence"]) for row in decisions],
        "notes": [dict(row) for row in notes],
        "review_history": [dict(row) for row in history],
    }
