"""Read-only MCP order server over stdio (`mcp==2.4.1`).

Security invariants:
- No identity arguments (`customer_id`, `customer_ids`, `customer_unique_id`) exist
  in ANY LLM-visible tool schema.
- Trusted host process supplies `MCP_CUSTOMER_UNIQUE_ID` out-of-band via environment
  when spawning the stdio server; server resolves `customer_id[]` once via `login_customer`.
- SQLite is opened strictly in read-only URI mode (`mode=ro`), so writes fail at engine level.
"""

from __future__ import annotations

import asyncio
import os
import sqlite3
from decimal import Decimal
from pathlib import Path
from typing import Any

from mcp.server import MCPServer

from support_system.auth import CustomerSession, login_customer
from support_system.rules.refund_rules import brl_to_inr

FORBIDDEN_IDENTITY_PARAMS = frozenset(
    {"customer_id", "customer_ids", "customer_unique_id"}
)


def open_store_readonly(store_db_path: Path) -> sqlite3.Connection:
    """Open Olist `store.sqlite` strictly in read-only URI mode."""
    conn = sqlite3.connect(f"file:{store_db_path.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _verify_order_ownership(
    conn: sqlite3.Connection,
    session: CustomerSession,
    order_id: str,
) -> sqlite3.Row | None:
    placeholders = ", ".join("?" for _ in session.customer_ids)
    return conn.execute(
        f"""
        SELECT order_id, customer_id, order_status,
               order_purchase_timestamp, order_approved_at,
               order_delivered_carrier_date, order_delivered_customer_date,
               order_estimated_delivery_date
        FROM orders
        WHERE order_id = ? AND customer_id IN ({placeholders})
        """,
        (order_id, *session.customer_ids),
    ).fetchone()


def build_order_mcp_server(
    *,
    store_db_path: Path,
    session: CustomerSession,
    brl_to_inr_rate: Decimal | float | str = Decimal("16.0"),
) -> MCPServer:
    """Create a read-only `MCPServer` scoped to `session.customer_ids`."""
    fx_rate = Decimal(str(brl_to_inr_rate))
    server = MCPServer(
        name="olist-orders-ro",
        instructions=(
            "Read-only order lookup tools scoped to the logged-in customer. "
            "Never claim access to other customers' orders."
        ),
    )

    @server.tool()
    def list_customer_orders(limit: int = 10) -> list[dict[str, Any]]:
        """List recent orders belonging to the logged-in customer."""
        safe_limit = max(1, min(int(limit), 50))
        placeholders = ", ".join("?" for _ in session.customer_ids)
        conn = open_store_readonly(store_db_path)
        try:
            rows = conn.execute(
                f"""
                SELECT order_id, order_status,
                       order_purchase_timestamp, order_delivered_customer_date
                FROM orders
                WHERE customer_id IN ({placeholders})
                ORDER BY order_purchase_timestamp DESC
                LIMIT ?
                """,
                (*session.customer_ids, safe_limit),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    @server.tool()
    def get_order_details(order_id: str) -> dict[str, Any]:
        """Get status and timestamps for an order owned by the logged-in customer."""
        conn = open_store_readonly(store_db_path)
        try:
            row = _verify_order_ownership(conn, session, order_id)
            if row is None:
                return {"error": "not_found", "message": "Order not found for the logged-in customer."}
            return {
                "order_id": row["order_id"],
                "order_status": row["order_status"],
                "purchase_ts": row["order_purchase_timestamp"],
                "approved_ts": row["order_approved_at"],
                "delivered_carrier_ts": row["order_delivered_carrier_date"],
                "delivered_ts": row["order_delivered_customer_date"],
                "estimated_ts": row["order_estimated_delivery_date"],
            }
        finally:
            conn.close()

    @server.tool()
    def get_order_items(order_id: str) -> dict[str, Any]:
        """Get items (with BRL and converted INR prices) for an order owned by the logged-in customer."""
        conn = open_store_readonly(store_db_path)
        try:
            if _verify_order_ownership(conn, session, order_id) is None:
                return {"error": "not_found", "message": "Order not found for the logged-in customer."}
            rows = conn.execute(
                """
                SELECT oi.order_item_id, oi.product_id,
                       t.product_category_name_english AS category_en,
                       oi.price AS price_brl,
                       oi.freight_value AS freight_brl
                FROM order_items oi
                JOIN products p ON p.product_id = oi.product_id
                LEFT JOIN product_category_name_translation t
                    ON t.product_category_name = p.product_category_name
                WHERE oi.order_id = ?
                ORDER BY oi.order_item_id
                """,
                (order_id,),
            ).fetchall()
            items = []
            for r in rows:
                price_inr = float(brl_to_inr(r["price_brl"], fx_rate))
                freight_inr = float(brl_to_inr(r["freight_brl"], fx_rate))
                items.append(
                    {
                        "order_item_id": r["order_item_id"],
                        "product_id": r["product_id"],
                        "category_en": r["category_en"],
                        "price_brl": r["price_brl"],
                        "freight_brl": r["freight_brl"],
                        "price_inr": price_inr,
                        "freight_inr": freight_inr,
                    }
                )
            return {"order_id": order_id, "items": items}
        finally:
            conn.close()

    @server.tool()
    def get_order_payments(order_id: str) -> dict[str, Any]:
        """Get payment records for an order owned by the logged-in customer."""
        conn = open_store_readonly(store_db_path)
        try:
            if _verify_order_ownership(conn, session, order_id) is None:
                return {"error": "not_found", "message": "Order not found for the logged-in customer."}
            rows = conn.execute(
                """
                SELECT payment_sequential, payment_type,
                       payment_installments, payment_value AS payment_value_brl
                FROM order_payments
                WHERE order_id = ?
                ORDER BY payment_sequential
                """,
                (order_id,),
            ).fetchall()
            return {"order_id": order_id, "payments": [dict(r) for r in rows]}
        finally:
            conn.close()

    return server


def main() -> int:
    store_db_path = Path(os.getenv("DATABASE_PATH", "data/processed/store.sqlite"))
    customer_unique_id = os.getenv("MCP_CUSTOMER_UNIQUE_ID", "")
    fx_rate = os.getenv("BRL_TO_INR_RATE", "16.0")

    session = login_customer(store_db_path, customer_unique_id)
    server = build_order_mcp_server(
        store_db_path=store_db_path,
        session=session,
        brl_to_inr_rate=fx_rate,
    )
    asyncio.run(server.run_stdio_async())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
