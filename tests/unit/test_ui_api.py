"""Mocked tests for `/api` JSON router (zero live LLM calls)."""

from __future__ import annotations

import csv
import json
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

_FORBIDDEN_SUBSTRINGS = ('"trace"', '"thought_parts"', '"errors"', "ESC-", "sk-or-v1-mock")


def _assert_no_leaks(payload_text: str) -> None:
    for forbidden in _FORBIDDEN_SUBSTRINGS:
        assert forbidden not in payload_text, f"Forbidden substring {forbidden!r} leaked in response: {payload_text}"


def _write_csv(path: Path, headers: list[str], rows: list[list[object]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(headers)
        w.writerows(rows)


def _setup_api_app(tmp_path: Path) -> tuple[TestClient, dict[str, int], list[dict[str, Any]], SupportWorkflow]:
    raw = tmp_path / "raw"
    raw.mkdir()
    _write_csv(
        raw / "olist_customers_dataset.csv",
        ["customer_id", "customer_unique_id", "customer_zip_code_prefix", "customer_city", "customer_state"],
        [["c1", "uid_alice", "01001", "sp", "SP"], ["c2", "uid_bob", "02002", "rj", "RJ"]],
    )
    _write_csv(
        raw / "olist_orders_dataset.csv",
        [
            "order_id",
            "customer_id",
            "order_status",
            "order_purchase_timestamp",
            "order_approved_at",
            "order_delivered_carrier_date",
            "order_delivered_customer_date",
            "order_estimated_delivery_date",
        ],
        [
            ["ord_a1", "c1", "delivered", "2018-08-05", "2018-08-05", "2018-08-08", "2018-08-15 10:00:00", "2018-08-20"],
            ["ord_b1", "c2", "delivered", "2018-08-05", "2018-08-05", "2018-08-08", "2018-08-15 10:00:00", "2018-08-20"],
        ],
    )
    _write_csv(
        raw / "olist_order_items_dataset.csv",
        ["order_id", "order_item_id", "product_id", "seller_id", "shipping_limit_date", "price", "freight_value"],
        [
            ["ord_a1", 1, "p_ok", "s1", "2018-08-10", "100.00", "20.00"],
            ["ord_a1", 2, "p_ok", "s1", "2018-08-10", "100.00", "20.00"],
            ["ord_b1", 1, "p_ok", "s1", "2018-08-10", "100.00", "20.00"],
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

    policies_dir = tmp_path / "policies"
    policies_dir.mkdir()
    (policies_dir / "returns.md").write_text(
        "# Returns Policy\n\n> **Label: Synthetic Demo Policy**\n\n## Return Window\n\nItems may be returned within 30 days.\n",
        encoding="utf-8",
    )

    store_db = tmp_path / "store.sqlite"
    refunds_db = tmp_path / "refunds.sqlite"
    build_store_db(raw, store_db)
    init_refunds_db(refunds_db)

    counters = {"runner_calls": 0}
    escalations: list[dict[str, Any]] = []
    base_runner = make_mock_agent_runner()

    def _counting_runner(agent: Any, prompt: str) -> str:
        counters["runner_calls"] += 1
        return base_runner(agent, prompt)

    class _FakeEsc:
        async def escalate(self, **kwargs: Any) -> EscalationResult:
            escalations.append(kwargs)
            return EscalationResult(ok=True, ticket_id="TKT-API001", status="open")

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
        policies_dir=policies_dir,
        agent_runner=_counting_runner,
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
    return TestClient(app), counters, escalations, wf


def test_api_customer_flow_csrf_double_turn_and_zero_call_refund(tmp_path: Path) -> None:
    client, counters, escalations, _ = _setup_api_app(tmp_path)

    # Unauthenticated calls return 401.
    assert client.get("/api/customer/session").status_code == 401
    assert client.get("/api/customer/orders").status_code == 401
    assert client.get("/api/customer/refunds").status_code == 401
    assert client.get("/api/policies/section", params={"citation": "returns.md § Return Window"}).status_code == 401

    # Extra unknown field rejected by ConfigDict(extra="forbid").
    assert client.post("/api/customer/login", json={"customer_unique_id": "uid_alice", "extra": 1}).status_code == 422

    # Bad login returns 401.
    assert client.post("/api/customer/login", json={"customer_unique_id": "unknown"}).status_code == 401

    # Valid login sets HttpOnly cookie and returns session + csrf_token.
    login_res = client.post("/api/customer/login", json={"customer_unique_id": "uid_alice"})
    assert login_res.status_code == 200
    _assert_no_leaks(login_res.text)
    session_data = login_res.json()
    csrf = session_data["csrf_token"]
    turn_id = session_data["turn_id"]
    assert session_data["id"] == "uid_alice"
    assert session_data["mock_mode"] is True
    assert session_data["fx_rate"] == "16.0"

    # Session GET matches.
    sess_res = client.get("/api/customer/session")
    assert sess_res.status_code == 200
    _assert_no_leaks(sess_res.text)

    # Missing CSRF on authenticated POST returns 403.
    assert client.post("/api/customer/chat", json={"message": "hello", "turn_id": turn_id}).status_code == 403
    assert client.post(
        "/api/customer/chat",
        json={"message": "hello", "turn_id": turn_id},
        headers={"X-CSRF-Token": "wrong"},
    ).status_code == 403

    # Chat works and repeated turn_id does NOT call workflow again.
    chat1 = client.post(
        "/api/customer/chat",
        json={"message": "What is the return policy?", "turn_id": turn_id},
        headers={"X-CSRF-Token": csrf},
    )
    assert chat1.status_code == 200
    _assert_no_leaks(chat1.text)
    calls_after_first = counters["runner_calls"]
    assert calls_after_first > 0
    chat1_body = chat1.json()
    assert set(chat1_body.keys()) >= {"answer", "route", "citations", "escalated", "ticket_id", "preview_id", "next_turn_id"}

    chat2 = client.post(
        "/api/customer/chat",
        json={"message": "What is the return policy?", "turn_id": turn_id},
        headers={"X-CSRF-Token": csrf},
    )
    assert chat2.status_code == 200
    _assert_no_leaks(chat2.text)
    assert counters["runner_calls"] == calls_after_first
    assert chat2.json()["duplicate"] is True

    # Policy section lookup (exact match + 404).
    pol_ok = client.get("/api/policies/section", params={"citation": "returns.md § Return Window"})
    assert pol_ok.status_code == 200
    assert "30 days" in pol_ok.json()["text"]
    _assert_no_leaks(pol_ok.text)
    assert client.get("/api/policies/section", params={"citation": "returns.md § Missing"}).status_code == 404

    # Orders endpoint returns grouped output of build_order_groups.
    orders_res = client.get("/api/customer/orders")
    assert orders_res.status_code == 200
    _assert_no_leaks(orders_res.text)
    orders = orders_res.json()["orders"]
    assert len(orders) == 1
    assert orders[0]["groups"][0]["label"] == "Housewares · ₹1,600 each · 2 units"

    # Refund preview uses 0 model calls.
    calls_before_preview = counters["runner_calls"]
    prev_res = client.post(
        "/api/customer/refund/preview",
        json={"order_id": "ord_a1", "order_item_id": 1, "is_damaged": True, "claim_freight": True},
        headers={"X-CSRF-Token": csrf},
    )
    assert prev_res.status_code == 200
    _assert_no_leaks(prev_res.text)
    assert counters["runner_calls"] == calls_before_preview
    prev_data = prev_res.json()
    preview_id = prev_data["preview_id"]
    assert prev_data["status"] == "pending_approval"
    assert prev_data["total_inr_fmt"] == "₹1,920"

    # Confirm uses 0 model calls; reusing same preview_id returns 409.
    conf_res = client.post(
        "/api/customer/refund/confirm",
        json={"preview_id": preview_id},
        headers={"X-CSRF-Token": csrf},
    )
    assert conf_res.status_code == 200
    _assert_no_leaks(conf_res.text)
    assert counters["runner_calls"] == calls_before_preview
    assert conf_res.json()["status"] == "pending_approval"

    reuse_res = client.post(
        "/api/customer/refund/confirm",
        json={"preview_id": preview_id},
        headers={"X-CSRF-Token": csrf},
    )
    assert reuse_res.status_code == 409
    _assert_no_leaks(reuse_res.text)

    # Customer refunds list shows plain-English status_label and money strings.
    refunds_res = client.get("/api/customer/refunds")
    assert refunds_res.status_code == 200
    _assert_no_leaks(refunds_res.text)
    alice_refunds = refunds_res.json()["refunds"]
    assert len(alice_refunds) == 1
    assert alice_refunds[0]["status_label"] == "Waiting for human review"
    refund_id = alice_refunds[0]["refund_id"]

    # Approver endpoints: unauth 401, login, pending, reject without reason 400, reject ok, re-decide 409.
    assert client.get("/api/approver/pending").status_code == 401
    app_login = client.post("/api/approver/login", json={"username": "admin", "password": "secret-pass"})
    assert app_login.status_code == 200
    _assert_no_leaks(app_login.text)
    app_csrf = app_login.json()["csrf_token"]

    assert client.get("/api/approver/session").status_code == 200
    pending_res = client.get("/api/approver/pending")
    assert pending_res.status_code == 200
    _assert_no_leaks(pending_res.text)
    assert len(pending_res.json()["pending"]) == 1

    # Missing CSRF rejected.
    assert client.post(
        "/api/approver/decision",
        json={"refund_id": refund_id, "decision": "reject", "rejection_reason": "no"},
    ).status_code == 403

    # Reject without reason -> 400.
    assert client.post(
        "/api/approver/decision",
        json={"refund_id": refund_id, "decision": "reject", "rejection_reason": "   "},
        headers={"X-CSRF-Token": app_csrf},
    ).status_code == 400

    # Valid reject -> 200; repeat decision -> 409.
    rej_res = client.post(
        "/api/approver/decision",
        json={"refund_id": refund_id, "decision": "reject", "rejection_reason": "Outside policy"},
        headers={"X-CSRF-Token": app_csrf},
    )
    assert rej_res.status_code == 200
    _assert_no_leaks(rej_res.text)
    assert rej_res.json()["status"] == "rejected"

    assert client.post(
        "/api/approver/decision",
        json={"refund_id": refund_id, "decision": "approve"},
        headers={"X-CSRF-Token": app_csrf},
    ).status_code == 409

    # Alice can appeal her rejected refund.
    appeal_res = client.post(
        "/api/customer/appeal",
        json={"refund_id": refund_id},
        headers={"X-CSRF-Token": csrf},
    )
    assert appeal_res.status_code == 200
    _assert_no_leaks(appeal_res.text)
    assert appeal_res.json()["ok"] is True
    assert appeal_res.json()["ticket_id"] == "TKT-API001"
    assert len(escalations) == 1

    # Cross-customer appeal as Bob returns 403.
    bob_login = client.post("/api/customer/login", json={"customer_unique_id": "uid_bob"})
    assert bob_login.status_code == 200
    bob_csrf = bob_login.json()["csrf_token"]
    cross_appeal = client.post(
        "/api/customer/appeal",
        json={"refund_id": refund_id},
        headers={"X-CSRF-Token": bob_csrf},
    )
    assert cross_appeal.status_code == 403
    _assert_no_leaks(cross_appeal.text)

    # Logout both sessions.
    assert client.post("/api/customer/logout", headers={"X-CSRF-Token": bob_csrf}).status_code == 200
    assert client.get("/api/customer/session").status_code == 401
    assert client.post("/api/approver/logout", headers={"X-CSRF-Token": app_csrf}).status_code == 200
    assert client.get("/api/approver/session").status_code == 401


def test_api_chat_workflow_exception_returns_safe_generic_error(tmp_path: Path) -> None:
    client, _, _, wf = _setup_api_app(tmp_path)
    login_res = client.post("/api/customer/login", json={"customer_unique_id": "uid_alice"})
    csrf = login_res.json()["csrf_token"]
    turn_id = login_res.json()["turn_id"]

    async def _boom(**kwargs: Any) -> Any:
        raise RuntimeError("INTERNAL_SECRET_TRACEBACK_123")

    wf.handle_message = _boom  # type: ignore[method-assign]
    resp = client.post(
        "/api/customer/chat",
        json={"message": "Hi", "turn_id": turn_id},
        headers={"X-CSRF-Token": csrf},
    )
    assert resp.status_code == 500
    assert "INTERNAL_SECRET_TRACEBACK_123" not in resp.text
    _assert_no_leaks(resp.text)
    assert json.loads(resp.text)["detail"] == "Unable to process your message right now. Please try again."
