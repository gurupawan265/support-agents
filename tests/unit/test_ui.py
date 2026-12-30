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
    assert "₹1,600" in cust_after.text
    assert "₹1,600.00" not in cust_after.text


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
    assert "Original BRL: R$100 item · R$0 shipping" in prev.text
    assert "₹1,600" in prev.text
    assert "₹1,600.00" not in prev.text
    assert "excluded" in prev.text.lower()
    assert "damaged" in prev.text.lower()

    preview_id = re.search(r'name="preview_id"\s+value="([^"]+)"', prev.text).group(1)  # type: ignore[union-attr]
    conf = client.post("/customer/refund/confirm", data={"preview_id": preview_id, "csrf_token": csrf})
    assert conf.status_code == 200
    assert "Approved" in conf.text
    assert "₹1,600" in conf.text
    assert "Refund approved: ₹1,600 for item 1 of order ord_a1" in conf.text
    assert "(demo, no real money)" in conf.text


def test_ui_duplicate_chat_turn_id_safe_markdown_tabs_and_plain_reasons(tmp_path: Path) -> None:
    from support_system.ui.templates import format_inr_indian, format_safe_markdown, human_reason

    # Indian rupee grouping with no trailing .00.
    assert format_inr_indian("107664") == "₹1,07,664"
    assert format_inr_indian("2720.00") == "₹2,720"
    assert format_inr_indian("2720.50") == "₹2,720.50"
    assert format_inr_indian("12345678.00") == "₹1,23,45,678"

    # Safe markdown renders **bold**, `code`, Indian INR, and shortens 32-char hex IDs with hover.
    full_id = "8e8f8ef29c78c7b9c98cac70dd331ce2"
    rendered = str(
        format_safe_markdown(
            f"Use **Confirm** for `{full_id}` ₹107,664.00 <script>alert(1)</script>"
        )
    )
    assert "<strong>Confirm</strong>" in rendered
    assert f'title="{full_id}">#8E8F8EF2…</span>' in rendered
    assert f">{full_id}<" not in rendered
    assert "₹1,07,664" in rendered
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

    # Tabs, order-first label, grouped product label, disabled-on-submit button, and footer present.
    assert "Request refund" in home.text
    assert "My refunds" in home.text
    assert "Order #ORD_A1 · 5 Aug 2018 · Delivered" in home.text
    assert "Housewares · ₹1,600 each · 1 unit" in home.text
    assert "btn.disabled = true" in home.text
    assert "<footer>" in home.text

    # Submit the same turn_id twice -> only ONE user bubble is appended (no duplicate answer).
    r1 = client.post("/customer/chat", data={"message": "What is the policy?", "csrf_token": csrf, "turn_id": turn_id})
    r2 = client.post("/customer/chat", data={"message": "What is the policy?", "csrf_token": csrf, "turn_id": turn_id})
    assert r1.status_code == 200 and r2.status_code == 200
    assert r2.text.count("What is the policy?") == 1
    assert r2.text.count('class="bubble bubble-user"') == 1
    assert r2.text.count('class="bubble bubble-bot"') == 1


def test_ui_refund_grouping_unit_states_and_real_order_item_id(tmp_path: Path) -> None:
    import json
    from decimal import Decimal
    from support_system.ui.customer_app import build_order_groups

    oid = "8e8f8ef29c78c7b9c98cac70dd331ce2"
    raw = tmp_path / "raw_grp"
    raw.mkdir()
    _write_csv(
        raw / "olist_customers_dataset.csv",
        ["customer_id", "customer_unique_id", "customer_zip_code_prefix", "customer_city", "customer_state"],
        [["c1", "uid_grp", "01001", "sp", "SP"]],
    )
    _write_csv(
        raw / "olist_orders_dataset.csv",
        ["order_id", "customer_id", "order_status", "order_purchase_timestamp", "order_approved_at", "order_delivered_carrier_date", "order_delivered_customer_date", "order_estimated_delivery_date"],
        [
            [oid, "c1", "delivered", "2018-08-08 10:00:00", "2018-08-08", "2018-08-10", "2018-08-21 15:00:00", "2018-08-25"],
        ],
    )
    _write_csv(
        raw / "olist_order_items_dataset.csv",
        ["order_id", "order_item_id", "product_id", "seller_id", "shipping_limit_date", "price", "freight_value"],
        [
            # 3 identical telephony items (170 BRL * 16 = ₹2,720 each)
            [oid, 1, "p_tel", "s1", "2018-08-12", "170.00", "30.44"],
            [oid, 2, "p_tel", "s1", "2018-08-12", "170.00", "30.44"],
            [oid, 3, "p_tel", "s1", "2018-08-12", "170.00", "30.44"],
            # Same product, different freight -> separate group
            [oid, 4, "p_tel", "s1", "2018-08-12", "170.00", "10.00"],
        ],
    )
    _write_csv(raw / "olist_order_payments_dataset.csv", ["order_id", "payment_sequential", "payment_type", "payment_installments", "payment_value"], [])
    _write_csv(raw / "olist_order_reviews_dataset.csv", ["review_id", "order_id", "review_score", "review_comment_title", "review_comment_message", "review_creation_date", "review_answer_timestamp"], [])
    _write_csv(
        raw / "olist_products_dataset.csv",
        ["product_id", "product_category_name", "product_name_lenght", "product_description_lenght", "product_photos_qty", "product_weight_g", "product_length_cm", "product_height_cm", "product_width_cm"],
        [["p_tel", "telefonia", 10, 50, 1, 200, 10, 10, 10]],
    )
    _write_csv(raw / "olist_sellers_dataset.csv", ["seller_id", "seller_zip_code_prefix", "seller_city", "seller_state"], [["s1", "01001", "sp", "SP"]])
    _write_csv(raw / "product_category_name_translation.csv", ["product_category_name", "product_category_name_english"], [["telefonia", "telephony"]])

    # Pure grouping helper test (approved, pending, unused).
    groups = build_order_groups(
        [
            {"order_id": oid, "order_item_id": 1, "product_id": "p_tel", "order_status": "delivered", "purchase_date": "2018-08-08", "price": "170.00", "freight_value": "30.44", "category_en": "telephony"},
            {"order_id": oid, "order_item_id": 2, "product_id": "p_tel", "order_status": "delivered", "purchase_date": "2018-08-08", "price": "170.00", "freight_value": "30.44", "category_en": "telephony"},
            {"order_id": oid, "order_item_id": 3, "product_id": "p_tel", "order_status": "delivered", "purchase_date": "2018-08-08", "price": "170.00", "freight_value": "30.44", "category_en": "telephony"},
            {"order_id": oid, "order_item_id": 4, "product_id": "p_tel", "order_status": "delivered", "purchase_date": "2018-08-08", "price": "170.00", "freight_value": "10.00", "category_en": "telephony"},
        ],
        [
            {"order_id": oid, "order_item_id": 1, "status": "approved"},
            {"order_id": oid, "order_item_id": 2, "status": "pending_approval"},
        ],
        Decimal("16.0"),
    )
    assert len(groups) == 1
    assert groups[0]["label"] == "Order #8E8F8EF2 · 8 Aug 2018 · Delivered"
    assert len(groups[0]["groups"]) == 2
    g0 = groups[0]["groups"][0]
    assert g0["label"] == "Telephony · ₹2,720 each · 3 units"
    assert [(u["order_item_id"], u["badge"], u["disabled"], u["default_checked"]) for u in g0["units"]] == [
        (1, "Refunded", True, False),
        (2, "Pending", True, False),
        (3, None, False, True),
    ]
    assert groups[0]["groups"][1]["label"] == "Telephony · ₹2,720 each · 1 unit"

    # Full UI flow: submit real order_item_id=3 from the grouped picker, verify unit 3 becomes Refunded & disabled.
    store_db = tmp_path / "store_grp.sqlite"
    refunds_db = tmp_path / "refunds_grp.sqlite"
    build_store_db(raw, store_db)
    init_refunds_db(refunds_db)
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
    class _FakeEsc:
        async def escalate(self, **kwargs: Any) -> EscalationResult:
            return EscalationResult(ok=True, ticket_id="TKT-1", status="open")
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
    client = TestClient(app)
    home = client.post("/customer/login", data={"customer_unique_id": "uid_grp"})
    csrf = _extract_csrf(home.text)
    assert "Order #8E8F8EF2 · 8 Aug 2018 · Delivered" in home.text
    assert "Telephony · ₹2,720 each · 3 units" in home.text
    # Full 32-char ID is never shown as visible text (only inside title/value/JSON attributes).
    assert f">{oid}<" not in home.text

    # Pick unit 3 (real order_item_id=3) and confirm.
    prev = client.post(
        "/customer/refund/preview",
        data={"order_item_key": f"{oid}|3", "is_damaged": "0", "claim_freight": "0", "csrf_token": csrf},
    )
    assert prev.status_code == 200
    assert "Item 3" in prev.text
    assert "₹2,720" in prev.text
    assert "Original BRL: R$170 item · R$0 shipping" in prev.text
    preview_id = re.search(r'name="preview_id"\s+value="([^"]+)"', prev.text).group(1)  # type: ignore[union-attr]
    conf = client.post("/customer/refund/confirm", data={"preview_id": preview_id, "csrf_token": csrf})
    assert conf.status_code == 200
    assert "Item 3" in conf.text

    # After refresh, embedded orders-data JSON marks order_item_id=3 as Refunded & disabled.
    after = client.get("/customer")
    m = re.search(r'<script type="application/json" id="orders-data">(.*?)</script>', after.text, re.DOTALL)
    assert m
    parsed = json.loads(m.group(1))
    u3 = next(u for u in parsed[0]["groups"][0]["units"] if u["order_item_id"] == 3)
    assert u3["badge"] == "Refunded"
    assert u3["disabled"] is True
    assert 'data-status="approved"' in after.text
