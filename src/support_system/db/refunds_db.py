"""Main App writable database schema for synthetic `refunds` and `refund_previews`."""

from __future__ import annotations

import sqlite3
from pathlib import Path

DEFAULT_REFUNDS_DB_PATH = Path("data/processed/refunds.sqlite")

REFUNDS_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS refunds (
    refund_id TEXT PRIMARY KEY,
    order_id TEXT NOT NULL,
    order_item_id INTEGER NOT NULL,
    customer_unique_id TEXT NOT NULL,
    requested_amount_brl REAL NOT NULL,
    requested_freight_brl REAL NOT NULL DEFAULT 0.0,
    requested_amount_inr REAL NOT NULL,
    approved_amount_brl REAL,
    approved_freight_brl REAL,
    approved_amount_inr REAL,
    fx_rate_used REAL NOT NULL,
    demo_today_used TEXT NOT NULL,
    is_damaged INTEGER NOT NULL DEFAULT 0 CHECK (is_damaged IN (0, 1)),
    claim_freight INTEGER NOT NULL DEFAULT 0 CHECK (claim_freight IN (0, 1)),
    status TEXT NOT NULL CHECK (
        status IN ('approved', 'approved_without_freight', 'pending_approval', 'rejected')
    ),
    approval_type TEXT NOT NULL CHECK (approval_type IN ('auto', 'human')),
    reason_code TEXT,
    rejection_reason TEXT,
    reviewed_by TEXT,
    reviewed_at TEXT,
    is_synthetic INTEGER NOT NULL DEFAULT 1 CHECK (is_synthetic = 1),
    source TEXT NOT NULL DEFAULT 'synthetic' CHECK (source = 'synthetic'),
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_refunds_order ON refunds (order_id);
CREATE INDEX IF NOT EXISTS idx_refunds_item ON refunds (order_id, order_item_id);

CREATE TABLE IF NOT EXISTS refund_previews (
    preview_id TEXT PRIMARY KEY,
    customer_unique_id TEXT NOT NULL,
    order_id TEXT NOT NULL,
    order_item_id INTEGER NOT NULL,
    requested_amount_brl REAL NOT NULL,
    requested_freight_brl REAL NOT NULL DEFAULT 0.0,
    requested_amount_inr REAL NOT NULL,
    fx_rate_used REAL NOT NULL,
    demo_today_used TEXT NOT NULL,
    is_damaged INTEGER NOT NULL DEFAULT 0 CHECK (is_damaged IN (0, 1)),
    claim_freight INTEGER NOT NULL DEFAULT 0 CHECK (claim_freight IN (0, 1)),
    expires_at TEXT NOT NULL,
    consumed INTEGER NOT NULL DEFAULT 0 CHECK (consumed IN (0, 1)),
    created_at TEXT NOT NULL
);
"""


def init_refunds_db(db_path: Path = DEFAULT_REFUNDS_DB_PATH) -> Path:
    """Create `refunds.sqlite` tables and indexes idempotently."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(REFUNDS_SCHEMA_SQL)
        conn.commit()
    finally:
        conn.close()
    return db_path
