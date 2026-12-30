"""Unit & concurrency tests for deterministic refund rules (no LLM calls)."""

from __future__ import annotations

import csv
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from support_system.db.loader import build_store_db
from support_system.db.refunds_db import init_refunds_db
from support_system.rules.refund_rules import (
    ConflictError,
    PreviewError,
    RefundError,
    RefundEvaluation,
    RefundPreview,
    apply_approver_decision,
    brl_to_inr,
    confirm_refund_preview,
    create_refund_preview,
)

DEMO_TODAY = date(2018, 9, 1)
FX = Decimal("16.0")
NOW = datetime(2018, 9, 1, 12, 0, 0, tzinfo=timezone.utc)


def _write_csv(path: Path, headers: list[str], rows: list[list[object]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(headers)
        w.writerows(rows)


def _setup_dbs(tmp_path: Path) -> tuple[Path, Path]:
    raw = tmp_path / "raw"
    raw.mkdir()

    _write_csv(
        raw / "olist_customers_dataset.csv",
        ["customer_id", "customer_unique_id", "customer_zip_code_prefix", "customer_city", "customer_state"],
        [
            ["c1", "alice", "01001", "sp", "SP"],
            ["c2", "bob", "02002", "rj", "RJ"],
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
            # Exactly day 30 before 2018-09-01 -> 2018-08-02
            ["ord_d30", "c1", "delivered", "2018-07-25", "2018-07-25", "2018-07-28", "2018-08-02 10:00:00", "2018-08-10"],
            # Exactly day 31 before 2018-09-01 -> 2018-08-01
            ["ord_d31", "c1", "delivered", "2018-07-24", "2018-07-24", "2018-07-27", "2018-08-01 10:00:00", "2018-08-10"],
            # Multi-item order for threshold, cumulative, missing-cat, excluded-cat, damage-freight
            ["ord_main", "c1", "delivered", "2018-08-10", "2018-08-10", "2018-08-12", "2018-08-20 10:00:00", "2018-08-25"],
            # Another customer's order
            ["ord_bob", "c2", "delivered", "2018-08-10", "2018-08-10", "2018-08-12", "2018-08-20 10:00:00", "2018-08-25"],
        ],
    )
    _write_csv(
        raw / "olist_order_items_dataset.csv",
        ["order_id", "order_item_id", "product_id", "seller_id", "shipping_limit_date", "price", "freight_value"],
        [
            ["ord_d30", 1, "p_ok", "s1", "2018-08-01", "100.00", "10.00"],
            ["ord_d31", 1, "p_ok", "s1", "2018-08-01", "100.00", "10.00"],
            # Item 1: 312.50 BRL * 16 = EXACTLY 5000.00 INR
            ["ord_main", 1, "p_ok", "s1", "2018-08-15", "312.50", "25.00"],
            # Item 2: 312.50 BRL + 0.01? Use 312.51 * 16 = 5000.16 INR (just above 5000)
            ["ord_main", 2, "p_ok", "s1", "2018-08-15", "312.51", "25.00"],
            # Item 3: 100.00 BRL (1600 INR) normal item
            ["ord_main", 3, "p_ok", "s1", "2018-08-15", "100.00", "20.00"],
            # Item 4: 250.00 BRL (4000 INR) normal item (cumulative 1600 + 4000 = 5600 > 5000)
            ["ord_main", 4, "p_ok", "s1", "2018-08-15", "250.00", "20.00"],
            # Item 5: excluded category
            ["ord_main", 5, "p_excl", "s1", "2018-08-15", "50.00", "10.00"],
            # Item 6: missing category -> pending_approval
            ["ord_main", 6, "p_nocat", "s1", "2018-08-15", "50.00", "10.00"],
            # Bob's order item
            ["ord_bob", 1, "p_ok", "s1", "2018-08-15", "50.00", "10.00"],
        ],
    )
    _write_csv(
        raw / "olist_order_payments_dataset.csv",
        ["order_id", "payment_sequential", "payment_type", "payment_installments", "payment_value"],
        [["ord_main", 1, "credit_card", 1, "1000.00"]],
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
        [
            ["p_ok", "utilidades_domesticas", 10, 50, 1, 200, 10, 10, 10],
            ["p_excl", "beleza_saude", 10, 50, 1, 200, 10, 10, 10],
            ["p_nocat", "", 10, 50, 1, 200, 10, 10, 10],
        ],
    )
    _write_csv(
        raw / "olist_sellers_dataset.csv",
        ["seller_id", "seller_zip_code_prefix", "seller_city", "seller_state"],
        [["s1", "01001", "sp", "SP"]],
    )
    _write_csv(
        raw / "product_category_name_translation.csv",
        ["product_category_name", "product_category_name_english"],
        [
            ["utilidades_domesticas", "housewares"],
            ["beleza_saude", "health_beauty"],
        ],
    )

    store_db = tmp_path / "store.sqlite"
    refunds_db = tmp_path / "refunds.sqlite"
    build_store_db(raw, store_db)
    init_refunds_db(refunds_db)
    return store_db, refunds_db


def test_decimal_fx_conversion() -> None:
    assert brl_to_inr("312.50", "16.0") == Decimal("5000.00")
    assert brl_to_inr("312.51", "16.0") == Decimal("5000.16")


def test_day_30_allowed_and_day_31_denied(tmp_path: Path) -> None:
    store_db, refunds_db = _setup_dbs(tmp_path)

    ok = create_refund_preview(
        store_db_path=store_db, refunds_db_path=refunds_db,
        customer_unique_id="alice", order_id="ord_d30", order_item_id=1,
        demo_today=DEMO_TODAY, brl_to_inr_rate=FX, now=NOW,
    )
    assert isinstance(ok, RefundPreview)
    assert ok.evaluation.status == "approved"

    bad = create_refund_preview(
        store_db_path=store_db, refunds_db_path=refunds_db,
        customer_unique_id="alice", order_id="ord_d31", order_item_id=1,
        demo_today=DEMO_TODAY, brl_to_inr_rate=FX, now=NOW,
    )
    assert isinstance(bad, RefundEvaluation)
    assert not bad.allowed
    assert bad.reason_code == "outside_return_window"


def test_exact_5000_auto_approved_and_just_above_pending(tmp_path: Path) -> None:
    store_db, refunds_db = _setup_dbs(tmp_path)

    exact = create_refund_preview(
        store_db_path=store_db, refunds_db_path=refunds_db,
        customer_unique_id="alice", order_id="ord_main", order_item_id=1,
        demo_today=DEMO_TODAY, brl_to_inr_rate=FX, now=NOW,
    )
    assert isinstance(exact, RefundPreview)
    assert exact.evaluation.requested_amount_inr == Decimal("5000.00")
    assert exact.evaluation.status == "approved"

    above = create_refund_preview(
        store_db_path=store_db, refunds_db_path=refunds_db,
        customer_unique_id="alice", order_id="ord_main", order_item_id=2,
        demo_today=DEMO_TODAY, brl_to_inr_rate=FX, now=NOW,
    )
    assert isinstance(above, RefundPreview)
    assert above.evaluation.requested_amount_inr == Decimal("5000.16")
    assert above.evaluation.status == "pending_approval"
    assert above.evaluation.reason_code == "above_threshold"


def test_cumulative_totals_trigger_pending_approval(tmp_path: Path) -> None:
    store_db, refunds_db = _setup_dbs(tmp_path)

    p1 = create_refund_preview(
        store_db_path=store_db, refunds_db_path=refunds_db,
        customer_unique_id="alice", order_id="ord_main", order_item_id=3,
        demo_today=DEMO_TODAY, brl_to_inr_rate=FX, now=NOW,
    )
    assert isinstance(p1, RefundPreview)
    r1 = confirm_refund_preview(
        store_db_path=store_db, refunds_db_path=refunds_db,
        preview_id=p1.preview_id, customer_unique_id="alice", now=NOW,
    )
    assert r1.status == "approved"
    assert r1.approved_amount_inr == Decimal("1600.00")

    p2 = create_refund_preview(
        store_db_path=store_db, refunds_db_path=refunds_db,
        customer_unique_id="alice", order_id="ord_main", order_item_id=4,
        demo_today=DEMO_TODAY, brl_to_inr_rate=FX, now=NOW,
    )
    assert isinstance(p2, RefundPreview)
    assert p2.evaluation.cumulative_order_refund_inr == Decimal("5600.00")
    r2 = confirm_refund_preview(
        store_db_path=store_db, refunds_db_path=refunds_db,
        preview_id=p2.preview_id, customer_unique_id="alice", now=NOW,
    )
    assert r2.status == "pending_approval"
    assert r2.reason_code == "above_threshold"
    assert r2.approved_amount_inr is None


def test_damage_freight_pending_and_approve_without_freight(tmp_path: Path) -> None:
    store_db, refunds_db = _setup_dbs(tmp_path)

    prev = create_refund_preview(
        store_db_path=store_db, refunds_db_path=refunds_db,
        customer_unique_id="alice", order_id="ord_main", order_item_id=3,
        demo_today=DEMO_TODAY, brl_to_inr_rate=FX,
        is_damaged=True, claim_freight=True, now=NOW,
    )
    assert isinstance(prev, RefundPreview)
    # 100.00 + 20.00 freight = 120.00 BRL * 16 = 1920.00 INR
    assert prev.evaluation.requested_freight_brl == Decimal("20.00")
    assert prev.evaluation.requested_amount_inr == Decimal("1920.00")
    assert prev.evaluation.status == "pending_approval"
    assert prev.evaluation.reason_code == "damage_freight_claim"

    rec = confirm_refund_preview(
        store_db_path=store_db, refunds_db_path=refunds_db,
        preview_id=prev.preview_id, customer_unique_id="alice", now=NOW,
    )
    assert rec.status == "pending_approval"

    final = apply_approver_decision(
        refunds_db_path=refunds_db,
        refund_id=rec.refund_id,
        decision="approve_without_freight",
        reviewed_by="approver_1",
        now=NOW,
    )
    assert final.status == "approved_without_freight"
    assert final.requested_amount_inr == Decimal("1920.00")
    assert final.approved_freight_brl == Decimal("0.00")
    assert final.approved_amount_inr == Decimal("1600.00")

    # Cannot finalize again.
    with pytest.raises(ConflictError):
        apply_approver_decision(
            refunds_db_path=refunds_db,
            refund_id=rec.refund_id,
            decision="reject",
            reviewed_by="approver_1",
            rejection_reason="too late",
            now=NOW,
        )


def test_excluded_category_denied_and_missing_category_pending(tmp_path: Path) -> None:
    store_db, refunds_db = _setup_dbs(tmp_path)

    excl = create_refund_preview(
        store_db_path=store_db, refunds_db_path=refunds_db,
        customer_unique_id="alice", order_id="ord_main", order_item_id=5,
        demo_today=DEMO_TODAY, brl_to_inr_rate=FX, now=NOW,
    )
    assert isinstance(excl, RefundEvaluation)
    assert not excl.allowed
    assert excl.reason_code == "excluded_category"

    missing = create_refund_preview(
        store_db_path=store_db, refunds_db_path=refunds_db,
        customer_unique_id="alice", order_id="ord_main", order_item_id=6,
        demo_today=DEMO_TODAY, brl_to_inr_rate=FX, now=NOW,
    )
    assert isinstance(missing, RefundPreview)
    assert missing.evaluation.status == "pending_approval"
    assert missing.evaluation.reason_code == "missing_category"


def test_rejected_item_cannot_be_requested_again(tmp_path: Path) -> None:
    store_db, refunds_db = _setup_dbs(tmp_path)

    prev = create_refund_preview(
        store_db_path=store_db, refunds_db_path=refunds_db,
        customer_unique_id="alice", order_id="ord_main", order_item_id=2,
        demo_today=DEMO_TODAY, brl_to_inr_rate=FX, now=NOW,
    )
    assert isinstance(prev, RefundPreview)
    rec = confirm_refund_preview(
        store_db_path=store_db, refunds_db_path=refunds_db,
        preview_id=prev.preview_id, customer_unique_id="alice", now=NOW,
    )
    rej = apply_approver_decision(
        refunds_db_path=refunds_db,
        refund_id=rec.refund_id,
        decision="reject",
        reviewed_by="approver_1",
        rejection_reason="policy exception denied",
        now=NOW,
    )
    assert rej.status == "rejected"

    retry = create_refund_preview(
        store_db_path=store_db, refunds_db_path=refunds_db,
        customer_unique_id="alice", order_id="ord_main", order_item_id=2,
        demo_today=DEMO_TODAY, brl_to_inr_rate=FX, now=NOW,
    )
    assert isinstance(retry, RefundEvaluation)
    assert not retry.allowed
    assert retry.reason_code == "already_rejected_appeal_only"


def test_another_customers_order_denied(tmp_path: Path) -> None:
    store_db, refunds_db = _setup_dbs(tmp_path)

    res = create_refund_preview(
        store_db_path=store_db, refunds_db_path=refunds_db,
        customer_unique_id="alice", order_id="ord_bob", order_item_id=1,
        demo_today=DEMO_TODAY, brl_to_inr_rate=FX, now=NOW,
    )
    assert isinstance(res, RefundEvaluation)
    assert not res.allowed
    assert res.reason_code == "unauthorized"


def test_expired_and_reused_preview_rejected(tmp_path: Path) -> None:
    store_db, refunds_db = _setup_dbs(tmp_path)

    prev_exp = create_refund_preview(
        store_db_path=store_db, refunds_db_path=refunds_db,
        customer_unique_id="alice", order_id="ord_d30", order_item_id=1,
        demo_today=DEMO_TODAY, brl_to_inr_rate=FX, ttl_seconds=60, now=NOW,
    )
    assert isinstance(prev_exp, RefundPreview)
    with pytest.raises(PreviewError) as exc_exp:
        confirm_refund_preview(
            store_db_path=store_db, refunds_db_path=refunds_db,
            preview_id=prev_exp.preview_id, customer_unique_id="alice",
            now=NOW + timedelta(seconds=61),
        )
    assert exc_exp.value.reason_code == "preview_expired"

    prev_ok = create_refund_preview(
        store_db_path=store_db, refunds_db_path=refunds_db,
        customer_unique_id="alice", order_id="ord_d30", order_item_id=1,
        demo_today=DEMO_TODAY, brl_to_inr_rate=FX, now=NOW,
    )
    assert isinstance(prev_ok, RefundPreview)
    confirm_refund_preview(
        store_db_path=store_db, refunds_db_path=refunds_db,
        preview_id=prev_ok.preview_id, customer_unique_id="alice", now=NOW,
    )
    with pytest.raises(PreviewError) as exc_reuse:
        confirm_refund_preview(
            store_db_path=store_db, refunds_db_path=refunds_db,
            preview_id=prev_ok.preview_id, customer_unique_id="alice", now=NOW,
        )
    assert exc_reuse.value.reason_code == "preview_already_used"


def test_two_concurrent_confirms_for_same_item_only_one_succeeds(tmp_path: Path) -> None:
    store_db, refunds_db = _setup_dbs(tmp_path)

    p1 = create_refund_preview(
        store_db_path=store_db, refunds_db_path=refunds_db,
        customer_unique_id="alice", order_id="ord_main", order_item_id=3,
        demo_today=DEMO_TODAY, brl_to_inr_rate=FX, now=NOW,
    )
    p2 = create_refund_preview(
        store_db_path=store_db, refunds_db_path=refunds_db,
        customer_unique_id="alice", order_id="ord_main", order_item_id=3,
        demo_today=DEMO_TODAY, brl_to_inr_rate=FX, now=NOW,
    )
    assert isinstance(p1, RefundPreview) and isinstance(p2, RefundPreview)

    def _confirm(pid: str) -> str:
        try:
            rec = confirm_refund_preview(
                store_db_path=store_db, refunds_db_path=refunds_db,
                preview_id=pid, customer_unique_id="alice", now=NOW,
            )
            return f"ok:{rec.status}"
        except RefundError as exc:
            return f"err:{exc.reason_code}"

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(_confirm, [p1.preview_id, p2.preview_id]))

    assert sorted(outcomes) == ["err:duplicate_refund", "ok:approved"]


def test_two_concurrent_confirms_cumulative_threshold(tmp_path: Path) -> None:
    store_db, refunds_db = _setup_dbs(tmp_path)

    # Item 3 = 1600 INR, Item 4 = 4000 INR (sum = 5600 > 5000)
    p3 = create_refund_preview(
        store_db_path=store_db, refunds_db_path=refunds_db,
        customer_unique_id="alice", order_id="ord_main", order_item_id=3,
        demo_today=DEMO_TODAY, brl_to_inr_rate=FX, now=NOW,
    )
    p4 = create_refund_preview(
        store_db_path=store_db, refunds_db_path=refunds_db,
        customer_unique_id="alice", order_id="ord_main", order_item_id=4,
        demo_today=DEMO_TODAY, brl_to_inr_rate=FX, now=NOW,
    )
    assert isinstance(p3, RefundPreview) and isinstance(p4, RefundPreview)

    def _confirm(pid: str) -> str:
        return confirm_refund_preview(
            store_db_path=store_db, refunds_db_path=refunds_db,
            preview_id=pid, customer_unique_id="alice", now=NOW,
        ).status

    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(pool.map(_confirm, [p3.preview_id, p4.preview_id]))

    assert sorted(statuses) == ["approved", "pending_approval"]


@pytest.mark.parametrize(
    ("is_damaged", "claim_freight", "expect_freight", "expect_status", "expect_reason"),
    [
        (False, False, Decimal("0.00"), "approved", "auto_approved"),
        (False, True, Decimal("0.00"), "approved", "auto_approved"),
        (True, False, Decimal("0.00"), "approved", "auto_approved"),
        (True, True, Decimal("25.00"), "pending_approval", "damage_freight_claim"),
    ],
)
def test_freight_only_included_when_damaged_and_claimed_all_four_combos(
    tmp_path: Path,
    is_damaged: bool,
    claim_freight: bool,
    expect_freight: Decimal,
    expect_status: str,
    expect_reason: str,
) -> None:
    from support_system.agents.refund import format_refund_preview_message
    import sqlite3

    store_db, refunds_db = _setup_dbs(tmp_path)
    prev = create_refund_preview(
        store_db_path=store_db,
        refunds_db_path=refunds_db,
        customer_unique_id="alice",
        order_id="ord_main",
        order_item_id=1,
        demo_today=DEMO_TODAY,
        brl_to_inr_rate=FX,
        is_damaged=is_damaged,
        claim_freight=claim_freight,
        now=NOW,
    )
    assert isinstance(prev, RefundPreview)
    assert prev.evaluation.requested_freight_brl == expect_freight
    assert prev.evaluation.status == expect_status
    assert prev.evaluation.reason_code == expect_reason
    msg = format_refund_preview_message(prev)
    if claim_freight and not is_damaged:
        assert "excluded" in prev.evaluation.message.lower()
        assert "damaged" in prev.evaluation.message.lower()
        assert "excluded" in msg.lower()
        assert "damaged" in msg.lower()
    else:
        assert "freight was excluded" not in prev.evaluation.message.lower()

    # Also test confirm write directly (even if a stale/tampered preview row had freight stored).
    if claim_freight and not is_damaged:
        conn = sqlite3.connect(refunds_db)
        conn.execute(
            "UPDATE refund_previews SET requested_freight_brl = 20.0 WHERE preview_id = ?",
            (prev.preview_id,),
        )
        conn.commit()
        conn.close()

    rec = confirm_refund_preview(
        store_db_path=store_db,
        refunds_db_path=refunds_db,
        preview_id=prev.preview_id,
        customer_unique_id="alice",
        now=NOW,
    )
    assert rec.requested_freight_brl == expect_freight
    assert rec.status == expect_status
    assert rec.reason_code == expect_reason
    if expect_status == "approved":
        assert rec.approved_freight_brl == Decimal("0.00")
