"""Mocked tests for real A2A Escalation service (`to_a2a` + `RemoteA2aAgent`, zero LLM calls)."""

from __future__ import annotations

import asyncio
import csv
import socket
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

import httpx
import uvicorn

from support_system.a2a_escalation.client import A2AEscalationClient
from support_system.a2a_escalation.server import create_a2a_app
from support_system.agents.workflow import SupportWorkflow
from support_system.auth import CustomerSession
from support_system.config import load_settings
from support_system.db.loader import build_store_db
from support_system.db.refunds_db import init_refunds_db

TOKEN = "test-s2s-secret"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _write_csv(path: Path, headers: list[str], rows: list[list[object]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(headers)
        w.writerows(rows)


def _setup(tmp_path: Path) -> tuple[Any, Path, Path, Path]:
    raw = tmp_path / "raw"
    raw.mkdir()
    _write_csv(
        raw / "olist_customers_dataset.csv",
        ["customer_id", "customer_unique_id", "customer_zip_code_prefix", "customer_city", "customer_state"],
        [["c1", "uid_alice", "01001", "sp", "SP"], ["c2", "uid_bob", "02002", "rj", "RJ"]],
    )
    _write_csv(
        raw / "olist_orders_dataset.csv",
        ["order_id", "customer_id", "order_status", "order_purchase_timestamp", "order_approved_at", "order_delivered_carrier_date", "order_delivered_customer_date", "order_estimated_delivery_date"],
        [
            ["ord_alice", "c1", "delivered", "2018-08-10", "2018-08-10", "2018-08-12", "2018-08-20", "2018-08-25"],
            ["ord_bob", "c2", "delivered", "2018-08-10", "2018-08-10", "2018-08-12", "2018-08-20", "2018-08-25"],
        ],
    )
    _write_csv(raw / "olist_order_items_dataset.csv", ["order_id", "order_item_id", "product_id", "seller_id", "shipping_limit_date", "price", "freight_value"], [])
    _write_csv(raw / "olist_order_payments_dataset.csv", ["order_id", "payment_sequential", "payment_type", "payment_installments", "payment_value"], [])
    _write_csv(raw / "olist_order_reviews_dataset.csv", ["review_id", "order_id", "review_score", "review_comment_title", "review_comment_message", "review_creation_date", "review_answer_timestamp"], [])
    _write_csv(raw / "olist_products_dataset.csv", ["product_id", "product_category_name", "product_name_lenght", "product_description_lenght", "product_photos_qty", "product_weight_g", "product_length_cm", "product_height_cm", "product_width_cm"], [])
    _write_csv(raw / "olist_sellers_dataset.csv", ["seller_id", "seller_zip_code_prefix", "seller_city", "seller_state"], [])
    _write_csv(raw / "product_category_name_translation.csv", ["product_category_name", "product_category_name_english"], [])

    store_db = tmp_path / "store.sqlite"
    refunds_db = tmp_path / "refunds.sqlite"
    tickets_db = tmp_path / "tickets.sqlite"
    build_store_db(raw, store_db)
    init_refunds_db(refunds_db)

    conn = sqlite3.connect(refunds_db)
    conn.execute(
        """
        INSERT INTO refunds (
            refund_id, order_id, order_item_id, customer_unique_id,
            requested_amount_brl, requested_freight_brl, requested_amount_inr,
            fx_rate_used, demo_today_used, status, approval_type, created_at
        ) VALUES ('ref_bob', 'ord_bob', 1, 'uid_bob', 100.0, 0.0, 1600.0, 16.0, '2018-09-01', 'rejected', 'human', '2018-09-01T00:00:00Z')
        """
    )
    conn.commit()
    conn.close()

    settings = load_settings(
        {
            "OPENROUTER_API_KEY": "sk-or-v1-mock",
            "DATABASE_PATH": str(store_db),
            "INTERNAL_S2S_TOKEN": TOKEN,
        },
        env_file=None,
    )
    return settings, store_db, refunds_db, tickets_db


@contextmanager
def _run_a2a_server(app: Any, port: int) -> Iterator[str]:
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(50):
        if server.started:
            break
        time.sleep(0.05)
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def test_real_a2a_card_auth_retry_and_distinct_later_complaint(tmp_path: Path) -> None:
    settings, store_db, refunds_db, tickets_db = _setup(tmp_path)
    port = _free_port()
    app = create_a2a_app(
        settings=settings,
        host="127.0.0.1",
        port=port,
        tickets_db_path=tickets_db,
        store_db_path=store_db,
        refunds_db_path=refunds_db,
        s2s_token=TOKEN,
        summarizer=lambda req: "Customer requested human support.",
    )
    with _run_a2a_server(app, port) as base_url:
        # 1. Standard A2A agent card discovery works.
        card_resp = httpx.get(f"{base_url}/.well-known/agent-card.json", timeout=5.0)
        assert card_resp.status_code == 200
        assert card_resp.json()["name"] == "escalation_agent"

        # 2. Missing/invalid bearer token returns 401 on A2A RPC endpoint.
        rpc_resp = httpx.post(f"{base_url}/", json={"jsonrpc": "2.0", "id": "1", "method": "message/send", "params": {}}, timeout=5.0)
        assert rpc_resp.status_code == 401
        bad_resp = httpx.post(
            f"{base_url}/",
            json={"jsonrpc": "2.0", "id": "1", "method": "message/send", "params": {}},
            headers={"Authorization": "Bearer wrong"},
            timeout=5.0,
        )
        assert bad_resp.status_code == 401

        client = A2AEscalationClient(base_url=base_url, s2s_token=TOKEN)

        # 3. Real RemoteA2aAgent send + retry with same idempotency_key deduplicates.
        r1 = asyncio.run(
            client.escalate(
                customer_unique_id="uid_alice",
                trigger_code="ESC-01",
                message="Need a human agent",
                order_id="ord_alice",
                idempotency_key="retry-key-1",
            )
        )
        r2 = asyncio.run(
            client.escalate(
                customer_unique_id="uid_alice",
                trigger_code="ESC-01",
                message="Need a human agent",
                order_id="ord_alice",
                idempotency_key="retry-key-1",
            )
        )
        assert r1.ok and r2.ok
        assert r1.duplicate is False
        assert r2.duplicate is True
        assert r1.ticket_id == r2.ticket_id
        # Customer reply hides trigger code / reason!
        assert "ESC-01" not in r1.customer_message
        assert r1.ticket_id in r1.customer_message

        # 4. Genuine later complaint with IDENTICAL message text creates a SECOND ticket.
        r3 = asyncio.run(
            client.escalate(
                customer_unique_id="uid_alice",
                trigger_code="ESC-01",
                message="Need a human agent",
                order_id="ord_alice",
            )
        )
        assert r3.ok
        assert r3.duplicate is False
        assert r3.ticket_id != r1.ticket_id

        conn = sqlite3.connect(tickets_db)
        rows = conn.execute("SELECT ticket_id, trigger_code FROM tickets").fetchall()
        conn.close()
        assert len(rows) == 2
        assert all(r[1] == "ESC-01" for r in rows)


def test_cross_customer_and_llm_fallback_over_real_a2a(tmp_path: Path) -> None:
    settings, store_db, refunds_db, tickets_db = _setup(tmp_path)
    port = _free_port()

    def broken_llm(req: Any) -> str:
        raise RuntimeError("HTTP 429 rate limited")

    app = create_a2a_app(
        settings=settings,
        host="127.0.0.1",
        port=port,
        tickets_db_path=tickets_db,
        store_db_path=store_db,
        refunds_db_path=refunds_db,
        s2s_token=TOKEN,
        summarizer=broken_llm,
    )
    with _run_a2a_server(app, port) as base_url:
        client = A2AEscalationClient(base_url=base_url, s2s_token=TOKEN)

        bad_ord = asyncio.run(
            client.escalate(
                customer_unique_id="uid_alice",
                trigger_code="ESC-01",
                message="Check bob's order",
                order_id="ord_bob",
            )
        )
        assert not bad_ord.ok
        assert bad_ord.error_code == "forbidden"

        bad_ref = asyncio.run(
            client.escalate(
                customer_unique_id="uid_alice",
                trigger_code="ESC-02_appeal",
                message="Appeal bob's refund",
                refund_id="ref_bob",
            )
        )
        assert not bad_ref.ok
        assert bad_ref.error_code == "forbidden"

        # LLM failure still saves ticket with deterministic template summary.
        ok_fb = asyncio.run(
            client.escalate(
                customer_unique_id="uid_alice",
                trigger_code="ESC-01",
                message="Call me back please",
            )
        )
        assert ok_fb.ok
        assert ok_fb.summary_source == "template_fallback"
        assert "[ESC-01]" in (ok_fb.summary or "")


def test_service_down_tells_customer_no_ticket_created(tmp_path: Path) -> None:
    settings, _, _, _ = _setup(tmp_path)
    down_client = A2AEscalationClient(base_url="http://127.0.0.1:9", s2s_token=TOKEN, timeout_s=1.0)

    def fake_runner(agent: Any, prompt: str) -> str:
        return '{"intent": "appeal", "confidence": 0.95, "reason": "appeal rejected refund"}'

    wf = SupportWorkflow(
        settings=settings,
        escalation_client=down_client,
        agent_runner=fake_runner,
        model_factory=lambda *_: "mock",
    )
    res = asyncio.run(
        wf.handle_message(
            session=CustomerSession(customer_unique_id="uid_alice", customer_ids=("c1",)),
            user_message="I want to appeal my rejected refund",
        )
    )
    assert res.route == "appeal"
    assert res.escalated is False
    assert res.ticket_id is None
    assert "No ticket was created" in res.answer
    assert "ESC-" not in res.answer
