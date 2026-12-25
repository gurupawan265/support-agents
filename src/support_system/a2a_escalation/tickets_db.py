"""A2A Escalation Service writable database schema for synthetic `tickets`."""

from __future__ import annotations

import sqlite3
from pathlib import Path

DEFAULT_TICKETS_DB_PATH = Path("data/processed/tickets.sqlite")

TICKETS_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS tickets (
    ticket_id TEXT PRIMARY KEY,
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
"""


def init_tickets_db(db_path: Path = DEFAULT_TICKETS_DB_PATH) -> Path:
    """Create `tickets.sqlite` table and indexes idempotently."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(TICKETS_SCHEMA_SQL)
        conn.commit()
    finally:
        conn.close()
    return db_path
