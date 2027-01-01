"""A2A Escalation Service writable database for synthetic `tickets` (with idempotency)."""

from __future__ import annotations

import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_TICKETS_DB_PATH = Path("data/processed/tickets.sqlite")

TICKETS_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS tickets (
    ticket_id TEXT PRIMARY KEY,
    idempotency_key TEXT UNIQUE,
    customer_unique_id TEXT NOT NULL,
    order_id TEXT,
    refund_id TEXT,
    trigger_code TEXT NOT NULL,
    summary TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closed')),
    is_synthetic INTEGER NOT NULL DEFAULT 1 CHECK (is_synthetic = 1),
    source TEXT NOT NULL DEFAULT 'synthetic' CHECK (source = 'synthetic'),
    created_at TEXT NOT NULL,
    transcript TEXT,
    resolution_note TEXT,
    closed_by TEXT,
    closed_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_tickets_customer ON tickets (customer_unique_id);
"""


@dataclass(frozen=True)
class TicketRecord:
    ticket_id: str
    idempotency_key: str | None
    customer_unique_id: str
    order_id: str | None
    refund_id: str | None
    trigger_code: str
    summary: str
    status: str
    is_synthetic: bool
    source: str
    created_at: str
    duplicate: bool = False


def init_tickets_db(db_path: Path = DEFAULT_TICKETS_DB_PATH) -> Path:
    """Create `tickets.sqlite` table and indexes idempotently (migrates older schema if needed)."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(TICKETS_SCHEMA_SQL)
        cols = {r[1] for r in conn.execute("PRAGMA table_info(tickets)").fetchall()}
        if "idempotency_key" not in cols:
            conn.execute("ALTER TABLE tickets ADD COLUMN idempotency_key TEXT")
        for column in ("transcript", "resolution_note", "closed_by", "closed_at"):
            if column not in cols:
                conn.execute(f"ALTER TABLE tickets ADD COLUMN {column} TEXT")
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_tickets_idempotency ON tickets (idempotency_key)"
        )
        conn.commit()
    finally:
        conn.close()
    return db_path


def _row_to_ticket(row: sqlite3.Row, *, duplicate: bool = False) -> TicketRecord:
    return TicketRecord(
        ticket_id=row["ticket_id"],
        idempotency_key=row["idempotency_key"],
        customer_unique_id=row["customer_unique_id"],
        order_id=row["order_id"],
        refund_id=row["refund_id"],
        trigger_code=row["trigger_code"],
        summary=row["summary"],
        status=row["status"],
        is_synthetic=bool(row["is_synthetic"]),
        source=row["source"],
        created_at=row["created_at"],
        duplicate=duplicate,
    )


def create_ticket_idempotent(
    *,
    db_path: Path,
    idempotency_key: str,
    customer_unique_id: str,
    trigger_code: str,
    summary: str,
    order_id: str | None = None,
    refund_id: str | None = None,
    now: datetime | None = None,
    transcript: str | None = None,
) -> TicketRecord:
    """Atomically create a ticket, or return the existing one if `idempotency_key` was already used."""
    created_at = (now or datetime.now(timezone.utc)).isoformat()
    ticket_id = f"TKT-{uuid.uuid4().hex[:12].upper()}"

    conn = sqlite3.connect(db_path, timeout=10.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("BEGIN IMMEDIATE")
        existing = conn.execute(
            "SELECT * FROM tickets WHERE idempotency_key = ?",
            (idempotency_key,),
        ).fetchone()
        if existing is not None:
            conn.execute("COMMIT")
            return _row_to_ticket(existing, duplicate=True)

        conn.execute(
            """
            INSERT INTO tickets (
                ticket_id, idempotency_key, customer_unique_id, order_id, refund_id,
                trigger_code, summary, status, is_synthetic, source, created_at, transcript
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'open', 1, 'synthetic', ?, ?)
            """,
            (
                ticket_id,
                idempotency_key,
                customer_unique_id,
                order_id,
                refund_id,
                trigger_code,
                summary.strip()[:1000],
                created_at,
                transcript,
            ),
        )
        row = conn.execute("SELECT * FROM tickets WHERE ticket_id = ?", (ticket_id,)).fetchone()
        conn.execute("COMMIT")
        return _row_to_ticket(row, duplicate=False)
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def list_tickets(db_path: Path, *, status: str = "open", limit: int = 100) -> list[dict[str, object]]:
    """Return tickets for the staff queue, oldest first."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            """
            SELECT ticket_id, order_id, refund_id, trigger_code, summary, status, created_at,
                   transcript, resolution_note, closed_by, closed_at
            FROM tickets WHERE status = ? ORDER BY created_at ASC LIMIT ?
            """,
            (status, limit),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def close_ticket(db_path: Path, *, ticket_id: str, closed_by: str, resolution_note: str) -> bool:
    """Close an open ticket once; return `False` if it is missing or already closed."""
    conn = sqlite3.connect(db_path, timeout=10.0)
    try:
        with conn:
            cur = conn.execute(
                """
                UPDATE tickets SET status = 'closed', closed_by = ?, resolution_note = ?, closed_at = ?
                WHERE ticket_id = ? AND status = 'open'
                """,
                (closed_by, resolution_note, datetime.now(timezone.utc).isoformat(), ticket_id),
            )
        return cur.rowcount == 1
    finally:
        conn.close()
