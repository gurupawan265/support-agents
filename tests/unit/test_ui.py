"""Mocked UI tests for Customer Chat and Approver Approval pages (zero LLM calls)."""

from __future__ import annotations

import csv
import re
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from support_system.a2a_escalation.client import EscalationResult
from support_system.agents.workflow import SupportWorkflow
from support_system.config import load_settings
from support_system.db.loader import build_store_db
from support_system.db.refunds_db import init_refunds_db
from support_system.ui.app import create_ui_app
from support_system.ui.security import hash_password, make_mock_agent_runner


def _write_csv(path: Path, headers: list[str], rows: list[list[object]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(headers)
        w.writerows(rows)


def _extract_csrf(html: str) -> str:
    m = re.search(r'name="csrf_token"\s+value="([^"]+)"', html)
    assert m, "CSRF token input not found in HTML"
    return m.group(1)


def _setup_app(tmp_path: Path) -> tuple[TestClient, Path, list[dict[str, Any]]]:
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
            ["ord_a1", "c1", "delivered", "2018-08-05", "2018-08-05", "2018-08-08", "2018-08-15 10:00:00", "2018-08-20"],
        ],
    )
    _write_csv(
        raw / "olist_order_items_dataset.csv",
        ["order_id", "order_item_id", "product_id", "seller_id", "shipping_limit_date", "price", "freight_value"],
        [
            # Item 1: 100 BRL = 1600 INR (auto-approve; or damage-freight -> pending)
            ["ord_a1", 1, "p_ok", "s1", "2018-08-10", "100.00", "20.00"],
            # Item 2: 600 BRL = 9600 INR (pending_approval)
            ["ord_a1", 2, "p_ok", "s1", "2018-08-10", "600.00", "20.00"],
        ],
    )
    _write_csv(raw / "olist_order_payments_dataset.csv", ["order_id", "payment_sequential", "payment_type", "payment_installments", "payment_value"], [])
    _write_csv(raw / "olist_order_reviews_dataset.csv", ["review_id", "order_id", "review_score", "review_comment_title", "review_comment_message", "review_creation_date", "review_answer_timestamp"], [])
    _write_csv(
        raw / "olist_products_dataset.csv",
        ["product_id", "product_category_name", "product_name_lenght", "product_description_lenght", "product_photos_qty", "product_weight_g", "product_length_cm", "product_height_cm", "product_width_cm"],
        [["p_ok", "utilidades_domesticas", 10, 50, 1, 200, 10, 10, 10]],
    )
    _write_csv(raw / "olist_sellers_dataset.csv", ["seller_id", "seller_zip_code_prefix", "seller_city", "seller_state"], [["s1", "01001", "sp", "SP"]])
    _write_csv(raw / "product_category_name_translation.csv", ["product_category_name", "product_category_name_english"], [["utilidades_domesticas", "housewares"]])

    store_db = tmp_path / "store.sqlite"
    refunds_db = tmp_path / "refunds.sqlite"
    build_store_db(raw, store_db)
    init_refunds_db(refunds_db)

    escalations: list[dict[str, Any]] = []

    class _FakeEsc:
        async def escalate(self, **kwargs: Any) -> EscalationResult:
            escalations.append(kwargs)
            return EscalationResult(ok=True, ticket_id="TKT-APPEAL01", status="open")

    settings = load_settings(
        {
            "OPENROUTER_API_KEY": "sk-or-v1-mock",
            "DATABASE_PATH": str(store_db),
            "DEMO_TODAY": "2018-09-01",
            "BRL_TO_INR_RATE": "16.0",
            "REFUND_APPROVAL_THRESHOLD_INR": "5000",
            "UI_MOCK_MODE": "true",
        },
        env_file=None,
    )
    wf = SupportWorkflow(
        settings=settings,
        refunds_db_path=refunds_db,
        escalation_client=_FakeEsc(),
        agent_runner=make_mock_agent_runner(),
        model_factory=lambda *_: "mock-model",
    )
    app = create_ui_app(
        settings=settings,
        refunds_db_path=refunds_db,
        workflow=wf,
        approver_username="admin",
        approver_password_hash=hash_password("secret-pass"),
        mock_mode=True,
    )
    return TestClient(app), refunds_db, escalations


def test_customer_auth_csrf_xss_picker_confirm_and_appeal(tmp_path: Path) -> None:
    client, _, escalations = _setup_app(tmp_path)

    # Unauthenticated POST rejected.
    assert client.post("/customer/chat", data={"message": "hi", "csrf_token": "x"}).status_code == 401

    # Login page shows MOCK MODEL MODE & clean footer.
    login_page = client.get("/customer")
    assert login_page.status_code == 200
    assert "MOCK MODEL MODE" in login_page.text
    assert "Demo date 1 Sep 2018 · 1 BRL = ₹16" in login_page.text

    # Bad login fails with 401.
    assert client.post("/customer/login", data={"customer_unique_id": "nope"}).status_code == 401

    # Valid login sets cookie & renders customer page.
    home = client.post("/customer/login", data={"customer_unique_id": "uid_alice"})
    assert home.status_code == 200
    csrf = _extract_csrf(home.text)

    # Bad CSRF token rejected with 403.
    assert client.post("/customer/chat", data={"message": "hi", "csrf_token": "bad"}).status_code == 403

    # XSS payload in chat is HTML-escaped.
    chat_resp = client.post(
        "/customer/chat",
        data={"message": "<script>alert('xss')</script>", "csrf_token": csrf},
    )
    assert chat_resp.status_code == 200
    assert "<script>alert('xss')</script>" not in chat_resp.text
    assert "&lt;script&gt;alert(&#39;xss&#39;)&lt;/script&gt;" in chat_resp.text

    # Order/item picker creates preview with 0 model calls (damage + freight -> pending_approval).
    prev_resp = client.post(
        "/customer/refund/preview",
        data={
            "order_item_key": "ord_a1|1",
            "is_damaged": "1",
            "claim_freight": "1",
            "csrf_token": csrf,
        },
    )
    assert prev_resp.status_code == 200
    assert "0 model calls" not in prev_resp.text
    assert "Refund preview ready." in prev_resp.text
    m = re.search(r'name="preview_id"\s+value="([^"]+)"', prev_resp.text)
    assert m
    preview_id = m.group(1)

    # Confirm writes pending_approval refund directly.
    conf_resp = client.post(
        "/customer/refund/confirm",
        data={"preview_id": preview_id, "csrf_token": csrf},
    )
    assert conf_resp.status_code == 200
    assert "Waiting for human review" in conf_resp.text
    assert "Refund submitted for human review:" in conf_resp.text
    assert "0 model calls" not in conf_resp.text

    # Now log in on approver page with separate credentials.
    assert client.post("/approver/decision", data={"refund_id": "x", "decision": "approve", "csrf_token": "x"}).status_code == 401
    assert client.post("/approver/login", data={"username": "admin", "password": "wrong"}).status_code == 401

    app_home = client.post("/approver/login", data={"username": "admin", "password": "secret-pass"})
    assert app_home.status_code == 200
    assert "MOCK MODEL MODE" in app_home.text
    app_csrf = _extract_csrf(app_home.text)

    # Bad approver CSRF rejected.
    assert client.post("/approver/decision", data={"refund_id": "x", "decision": "approve", "csrf_token": "bad"}).status_code == 403

    rm = re.search(r'name="refund_id"\s+value="([^"]+)"', app_home.text)
    assert rm
    refund_id = rm.group(1)

    # Reject without reason returns 400.
    bad_rej = client.post(
        "/approver/decision",
        data={"refund_id": refund_id, "decision": "reject", "rejection_reason": "   ", "csrf_token": app_csrf},
    )
    assert bad_rej.status_code == 400

    # Reject WITH XSS payload in reason stores & escapes it cleanly.
    ok_rej = client.post(
        "/approver/decision",
        data={
            "refund_id": refund_id,
            "decision": "reject",
            "rejection_reason": "<b>no</b> <script>bad()</script>",
            "csrf_token": app_csrf,
        },
    )
    assert ok_rej.status_code == 200
    assert "Rejected" in ok_rej.text

    # Second decision on finalized refund returns 409 Conflict.
    dup_dec = client.post(
        "/approver/decision",
        data={"refund_id": refund_id, "decision": "approve", "csrf_token": app_csrf},
    )
    assert dup_dec.status_code == 409

    # Customer sees escaped rejection reason and Appeal button works.
    cust_after = client.get("/customer")
    assert "<script>bad()</script>" not in cust_after.text
    assert "&lt;script&gt;bad()&lt;/script&gt;" in cust_after.text
    assert "Appeal Rejected Refund" in cust_after.text

    appeal_resp = client.post(
        "/customer/appeal",
        data={"refund_id": refund_id, "csrf_token": csrf},
    )
    assert appeal_resp.status_code == 200
    assert "TKT-APPEAL01" in appeal_resp.text
    appeals = [e for e in escalations if e["trigger_code"] == "ESC-02_appeal"]
    assert len(appeals) == 1
    assert appeals[0]["refund_id"] == refund_id


def test_approver_approve_without_freight(tmp_path: Path) -> None:
    client, _, _ = _setup_app(tmp_path)
    home = client.post("/customer/login", data={"customer_unique_id": "uid_alice"})
    csrf = _extract_csrf(home.text)

    prev = client.post(
        "/customer/refund/preview",
        data={"order_item_key": "ord_a1|1", "is_damaged": "1", "claim_freight": "1", "csrf_token": csrf},
    )
    preview_id = re.search(r'name="preview_id"\s+value="([^"]+)"', prev.text).group(1)  # type: ignore[union-attr]
    client.post("/customer/refund/confirm", data={"preview_id": preview_id, "csrf_token": csrf})

    app_home = client.post("/approver/login", data={"username": "admin", "password": "secret-pass"})
    app_csrf = _extract_csrf(app_home.text)
    refund_id = re.search(r'name="refund_id"\s+value="([^"]+)"', app_home.text).group(1)  # type: ignore[union-attr]

    dec = client.post(
        "/approver/decision",
        data={"refund_id": refund_id, "decision": "approve_without_freight", "csrf_token": app_csrf},
    )
    assert dec.status_code == 200
    assert "Approved (item price only, shipping excluded)" in dec.text

    cust_after = client.get("/customer")
    assert "Approved (item price only, shipping excluded)" in cust_after.text
    assert "₹1,600.00" in cust_after.text


def test_ui_picker_excludes_freight_when_not_damaged(tmp_path: Path) -> None:
    client, _, _ = _setup_app(tmp_path)
    home = client.post("/customer/login", data={"customer_unique_id": "uid_alice"})
    csrf = _extract_csrf(home.text)

    prev = client.post(
        "/customer/refund/preview",
        data={
            "order_item_key": "ord_a1|1",
            "is_damaged": "0",
            "claim_freight": "1",
            "csrf_token": csrf,
        },
    )
    assert prev.status_code == 200
    assert "R$0.00" in prev.text
    assert "₹1,600.00" in prev.text
    assert "excluded" in prev.text.lower()
    assert "damaged" in prev.text.lower()

    preview_id = re.search(r'name="preview_id"\s+value="([^"]+)"', prev.text).group(1)  # type: ignore[union-attr]
    conf = client.post("/customer/refund/confirm", data={"preview_id": preview_id, "csrf_token": csrf})
    assert conf.status_code == 200
    assert "Approved" in conf.text
    assert "₹1,600.00" in conf.text
    assert "Refund approved: ₹1,600.00 for item 1 of order ord_a1" in conf.text
    assert "(demo, no real money)" in conf.text


def test_ui_duplicate_chat_turn_id_safe_markdown_tabs_and_plain_reasons(tmp_path: Path) -> None:
    from support_system.ui.templates import format_safe_markdown, human_reason

    # Safe markdown renders **bold** and `code` while escaping raw HTML.
    rendered = str(format_safe_markdown("Use **Confirm** for `ord_1` <script>alert(1)</script>"))
    assert "<strong>Confirm</strong>" in rendered
    assert "<code>ord_1</code>" in rendered
    assert "<script>alert(1)</script>" not in rendered
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in rendered

    # Plain-English reason mapping replaces internal codes.
    assert "already approved" in human_reason("duplicate_refund").lower()
    assert "_" not in human_reason("duplicate_refund")

    client, _, _ = _setup_app(tmp_path)
    home = client.post("/customer/login", data={"customer_unique_id": "uid_alice"})
    csrf = _extract_csrf(home.text)
    turn_m = re.search(r'name="turn_id"\s+value="([^"]+)"', home.text)
    assert turn_m
    turn_id = turn_m.group(1)

    # Tabs, short order label, disabled-on-submit button, and footer present.
    assert "Request refund" in home.text
    assert "My refunds" in home.text
    assert "Order ord_a1… · Housewares · R$100 · delivered 15 Aug" in home.text
    assert "btn.disabled = true" in home.text
    assert "<footer>" in home.text

    # Submit the same turn_id twice -> only ONE user bubble is appended (no duplicate answer).
    r1 = client.post("/customer/chat", data={"message": "What is the policy?", "csrf_token": csrf, "turn_id": turn_id})
    r2 = client.post("/customer/chat", data={"message": "What is the policy?", "csrf_token": csrf, "turn_id": turn_id})
    assert r1.status_code == 200 and r2.status_code == 200
    assert r2.text.count("What is the policy?") == 1
    assert r2.text.count('class="bubble bubble-user"') == 1
    assert r2.text.count('class="bubble bubble-bot"') == 1
