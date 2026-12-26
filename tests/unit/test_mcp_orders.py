"""Tests for customer session auth and read-only MCP order server (no LLM calls)."""

from __future__ import annotations

import asyncio
import csv
import json
import os
import sqlite3
import sys
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from support_system.auth import (
    CustomerAuthError,
    login_customer,
    sign_session_identity,
    verify_session_identity,
)
from support_system.db.loader import build_store_db
from support_system.mcp_server.order_server import (
    FORBIDDEN_IDENTITY_PARAMS,
    build_order_mcp_server,
    open_store_readonly,
)


def _write_csv(path: Path, headers: list[str], rows: list[list[object]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(headers)
        w.writerows(rows)


def _setup_store(tmp_path: Path) -> Path:
    raw = tmp_path / "raw"
    raw.mkdir()

    _write_csv(
        raw / "olist_customers_dataset.csv",
        ["customer_id", "customer_unique_id", "customer_zip_code_prefix", "customer_city", "customer_state"],
        [
            ["c_alice_1", "uid_alice", "01001", "sp", "SP"],
            ["c_alice_2", "uid_alice", "01001", "sp", "SP"],
            ["c_bob_1", "uid_bob", "02002", "rj", "RJ"],
        ],
    )
    _write_csv(
        raw / "olist_orders_dataset.csv",
        [
            "order_id", "customer_id", "order_status",
            "order_purchase_timestamp", "order_approved_at",
            "order_delivered_carrier_date", "order_delivered_customer_date",
            "order_estimated_delivery_date",
        ],
        [
            ["ord_a1", "c_alice_1", "delivered", "2018-08-10 10:00:00", "2018-08-10", "2018-08-12", "2018-08-15", "2018-08-20"],
            ["ord_a2", "c_alice_2", "shipped", "2018-08-20 10:00:00", "2018-08-20", "2018-08-22", "", "2018-08-30"],
            ["ord_b1", "c_bob_1", "delivered", "2018-08-18 10:00:00", "2018-08-18", "2018-08-19", "2018-08-25", "2018-08-30"],
        ],
    )
    _write_csv(
        raw / "olist_order_items_dataset.csv",
        ["order_id", "order_item_id", "product_id", "seller_id", "shipping_limit_date", "price", "freight_value"],
        [
            ["ord_a1", 1, "p1", "s1", "2018-08-12", "100.00", "20.00"],
            ["ord_b1", 1, "p1", "s1", "2018-08-19", "50.00", "10.00"],
        ],
    )
    _write_csv(
        raw / "olist_order_payments_dataset.csv",
        ["order_id", "payment_sequential", "payment_type", "payment_installments", "payment_value"],
        [
            ["ord_a1", 1, "credit_card", 2, "120.00"],
            ["ord_b1", 1, "boleto", 1, "60.00"],
        ],
    )
    _write_csv(
        raw / "olist_order_reviews_dataset.csv",
        ["review_id", "order_id", "review_score", "review_comment_title", "review_comment_message", "review_creation_date", "review_answer_timestamp"],
        [],
    )
    _write_csv(
        raw / "olist_products_dataset.csv",
        [
            "product_id", "product_category_name", "product_name_lenght",
            "product_description_lenght", "product_photos_qty", "product_weight_g",
            "product_length_cm", "product_height_cm", "product_width_cm",
        ],
        [["p1", "utilidades_domesticas", 10, 50, 1, 200, 10, 10, 10]],
    )
    _write_csv(
        raw / "olist_sellers_dataset.csv",
        ["seller_id", "seller_zip_code_prefix", "seller_city", "seller_state"],
        [["s1", "01001", "sp", "SP"]],
    )
    _write_csv(
        raw / "product_category_name_translation.csv",
        ["product_category_name", "product_category_name_english"],
        [["utilidades_domesticas", "housewares"]],
    )

    store_db = tmp_path / "store.sqlite"
    build_store_db(raw, store_db)
    return store_db


def test_login_maps_multi_order_customer_unique_id(tmp_path: Path) -> None:
    store_db = _setup_store(tmp_path)
    session = login_customer(store_db, "uid_alice")
    assert session.customer_unique_id == "uid_alice"
    assert session.customer_ids == ("c_alice_1", "c_alice_2")

    with pytest.raises(CustomerAuthError):
        login_customer(store_db, "uid_unknown")

    with pytest.raises(CustomerAuthError):
        login_customer(store_db, "   ")


def test_hmac_session_identity_sign_verify_tamper_and_expiry() -> None:
    token = sign_session_identity("uid_alice", "test-secret", ttl_seconds=60, now=1000)
    assert verify_session_identity(token, "test-secret", now=1059) == "uid_alice"

    with pytest.raises(CustomerAuthError):
        verify_session_identity(token, "wrong-secret", now=1010)

    with pytest.raises(CustomerAuthError):
        verify_session_identity(token, "test-secret", now=1060)

    with pytest.raises(CustomerAuthError):
        verify_session_identity(token[:-1] + ("0" if token[-1] != "0" else "1"), "test-secret", now=1010)


def test_readonly_sqlite_blocks_writes(tmp_path: Path) -> None:
    store_db = _setup_store(tmp_path)
    conn = open_store_readonly(store_db)
    try:
        for sql in (
            "DELETE FROM orders WHERE order_id = 'ord_a1'",
            "UPDATE orders SET order_status = 'canceled' WHERE order_id = 'ord_a1'",
            "DROP TABLE orders",
        ):
            with pytest.raises(sqlite3.OperationalError, match="readonly"):
                conn.execute(sql)
    finally:
        conn.close()


def test_no_identity_args_in_tool_schemas(tmp_path: Path) -> None:
    store_db = _setup_store(tmp_path)
    session = login_customer(store_db, "uid_alice")
    server = build_order_mcp_server(store_db_path=store_db, session=session)

    tools = asyncio.run(server.list_tools())
    names = {t.name for t in tools}
    assert names == {
        "list_customer_orders",
        "get_order_details",
        "get_order_items",
        "get_order_payments",
    }
    for tool in tools:
        schema = tool.parameters if hasattr(tool, "parameters") else getattr(tool, "inputSchema", {})
        props = set((schema or {}).get("properties", {}).keys())
        assert props.isdisjoint(FORBIDDEN_IDENTITY_PARAMS), f"{tool.name} leaked identity arg: {props}"


def test_stdio_mcp_multi_order_and_cross_customer_denial(tmp_path: Path) -> None:
    store_db = _setup_store(tmp_path)

    async def _run() -> None:
        env = {
            **os.environ,
            "DATABASE_PATH": str(store_db),
            "MCP_CUSTOMER_UNIQUE_ID": "uid_alice",
            "BRL_TO_INR_RATE": "16.0",
        }
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "support_system.mcp_server.order_server"],
            env=env,
        )
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as client:
                await client.initialize()

                listed = await client.list_tools()
                for tool in listed.tools:
                    props = set((tool.input_schema or {}).get("properties", {}).keys())
                    assert props.isdisjoint(FORBIDDEN_IDENTITY_PARAMS)

                orders_res = await client.call_tool("list_customer_orders", {"limit": 10})
                orders_data = [json.loads(c.text) for c in orders_res.content if getattr(c, "text", None)]
                # MCP may wrap list items or return a single JSON list text block.
                parsed_orders = orders_data[0] if (len(orders_data) == 1 and isinstance(orders_data[0], list)) else orders_data
                order_ids = {o["order_id"] for o in parsed_orders}
                assert order_ids == {"ord_a1", "ord_a2"}

                # Own order items succeed with INR conversion.
                items_res = await client.call_tool("get_order_items", {"order_id": "ord_a1"})
                items_payload = json.loads(items_res.content[0].text)
                assert items_payload["items"][0]["price_inr"] == 1600.0

                # Cross-customer access denied across all single-order tools.
                for tool_name in ("get_order_details", "get_order_items", "get_order_payments"):
                    denied = await client.call_tool(tool_name, {"order_id": "ord_b1"})
                    denied_payload = json.loads(denied.content[0].text)
                    assert denied_payload.get("error") == "not_found"
                    assert "boleto" not in json.dumps(denied_payload)

    asyncio.run(_run())
