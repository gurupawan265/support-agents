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
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_tickets_customer ON tickets (customer_unique_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_tickets_idempotency ON tickets (idempotency_key);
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
                trigger_code, summary, status, is_synthetic, source, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'open', 1, 'synthetic', ?)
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
