"""Unit tests for the data layer using small made-up fixtures (no LLM calls)."""

from __future__ import annotations

import csv
import sqlite3
from datetime import date
from pathlib import Path

import pytest

from support_system.a2a_escalation.tickets_db import init_tickets_db
from support_system.db.loader import (
    audit_categories,
    build_store_db,
    find_demo_customers,
    main as loader_main,
)
from support_system.db.refunds_db import init_refunds_db


def _write_csv(path: Path, headers: list[str], rows: list[list[object]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(headers)
        writer.writerows(rows)


def _create_fixture_raw_dir(tmp_path: Path) -> Path:
    raw = tmp_path / "raw"
    raw.mkdir()

    # Geolocation present to verify it is intentionally skipped.
    _write_csv(raw / "olist_geolocation_dataset.csv", ["zip", "lat", "lng"], [["01001", -23.5, -46.6]])

    _write_csv(
        raw / "olist_customers_dataset.csv",
        ["customer_id", "customer_unique_id", "customer_zip_code_prefix", "customer_city", "customer_state"],
        [
            ["cid_1", "uid_multi", "01001", "sp", "SP"],
            ["cid_2", "uid_multi", "01001", "sp", "SP"],
            ["cid_3", "uid_hv", "02002", "rj", "RJ"],
            ["cid_4", "uid_old", "03003", "mg", "MG"],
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
            ["ord_1", "cid_1", "delivered", "2018-08-01", "2018-08-01", "2018-08-03", "2018-08-15 10:00:00", "2018-08-20"],
            ["ord_2", "cid_2", "delivered", "2018-05-01", "2018-05-01", "2018-05-03", "2018-05-10 10:00:00", "2018-05-20"],
            ["ord_3", "cid_3", "delivered", "2018-08-10", "2018-08-10", "2018-08-12", "2018-08-25 10:00:00", "2018-08-30"],
            ["ord_4", "cid_4", "delivered", "2018-06-01", "2018-06-01", "2018-06-03", "2018-06-15 10:00:00", "2018-06-20"],
        ],
    )
    _write_csv(
        raw / "olist_order_items_dataset.csv",
        ["order_id", "order_item_id", "product_id", "seller_id", "shipping_limit_date", "price", "freight_value"],
        [
            ["ord_1", 1, "prod_ok", "sel_1", "2018-08-05", 100.0, 20.0],
            ["ord_2", 1, "prod_ok", "sel_1", "2018-05-05", 50.0, 10.0],
            ["ord_3", 1, "prod_ok", "sel_1", "2018-08-15", 400.0, 30.0],
            ["ord_4", 1, "prod_nocat", "sel_1", "2018-06-05", 80.0, 10.0],
        ],
    )
    _write_csv(
        raw / "olist_order_payments_dataset.csv",
        ["order_id", "payment_sequential", "payment_type", "payment_installments", "payment_value"],
        [["ord_1", 1, "credit_card", 1, 120.0]],
    )
    _write_csv(
        raw / "olist_order_reviews_dataset.csv",
        ["review_id", "order_id", "review_score", "review_comment_title", "review_comment_message", "review_creation_date", "review_answer_timestamp"],
        [["rev_1", "ord_1", 5, "", "great", "2018-08-16", "2018-08-17"]],
    )
    _write_csv(
        raw / "olist_products_dataset.csv",
        [
            "product_id", "product_category_name", "product_name_lenght",
            "product_description_lenght", "product_photos_qty", "product_weight_g",
            "product_length_cm", "product_height_cm", "product_width_cm",
        ],
        [
            ["prod_ok", "beleza_saude", 10, 100, 1, 200, 10, 10, 10],
            ["prod_nocat", "", 10, 100, 1, 200, 10, 10, 10],
        ],
    )
    _write_csv(
        raw / "olist_sellers_dataset.csv",
        ["seller_id", "seller_zip_code_prefix", "seller_city", "seller_state"],
        [["sel_1", "01001", "sp", "SP"]],
    )
    _write_csv(
        raw / "product_category_name_translation.csv",
        ["product_category_name", "product_category_name_english"],
        [
            ["beleza_saude", "health_beauty"],
            ["perfumaria", "perfumery"],
            ["alimentos_bebidas", "food_drink"],
            ["relogios_presentes", "watches_gifts"],
        ],
    )
    return raw


def test_loader_is_idempotent_and_skips_geolocation(tmp_path: Path) -> None:
    raw = _create_fixture_raw_dir(tmp_path)
    db_path = tmp_path / "processed" / "store.sqlite"

    first = build_store_db(raw, db_path)
    second = build_store_db(raw, db_path)

    assert first == second
    assert first["customers"] == 4
    assert first["orders"] == 4
    assert first["order_items"] == 4
    assert "geolocation" not in first

    conn = sqlite3.connect(db_path)
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert "geolocation" not in tables
        assert conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 4
    finally:
        conn.close()


def test_category_audit_and_missing_categories(tmp_path: Path) -> None:
    raw = _create_fixture_raw_dir(tmp_path)
    db_path = tmp_path / "store.sqlite"
    build_store_db(raw, db_path)

    audit = audit_categories(db_path)
    assert audit["missing_excluded_categories"] == []
    assert all(audit["excluded_category_matches"].values())
    assert audit["total_products"] == 2
    assert audit["products_without_category"] == 1


def test_find_demo_customers(tmp_path: Path) -> None:
    raw = _create_fixture_raw_dir(tmp_path)
    db_path = tmp_path / "store.sqlite"
    build_store_db(raw, db_path)

    result = find_demo_customers(
        db_path,
        demo_today=date(2018, 9, 1),
        brl_to_inr_rate=16.0,
        approval_threshold_inr=5000.0,
        window_days=30,
    )
    assert result["delivered_orders_in_window"] == 2
    assert result["multi_order_customers_in_window"][0]["customer_unique_id"] == "uid_multi"
    assert result["high_value_orders_above_threshold"][0]["customer_unique_id"] == "uid_hv"
    assert result["high_value_orders_above_threshold"][0]["items_inr"] == 6400.0
    assert result["standard_orders_within_threshold"][0]["order_id"] == "ord_1"


def test_refunds_db_schema_constraints_and_idempotency(tmp_path: Path) -> None:
    db_path = tmp_path / "refunds.sqlite"
    init_refunds_db(db_path)
    init_refunds_db(db_path)  # idempotent rerun

    conn = sqlite3.connect(db_path)
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert {"refunds", "refund_previews"}.issubset(tables)

        # Valid approved_without_freight row succeeds.
        conn.execute(
            """
            INSERT INTO refunds (
                refund_id, order_id, order_item_id, customer_unique_id,
                requested_amount_brl, requested_freight_brl, requested_amount_inr,
                approved_amount_brl, approved_freight_brl, approved_amount_inr,
                fx_rate_used, demo_today_used, status, approval_type, created_at
            ) VALUES ('r1', 'ord_1', 1, 'uid_1', 100.0, 20.0, 1920.0, 100.0, 0.0, 1600.0, 16.0, '2018-09-01', 'approved_without_freight', 'human', '2018-09-01T00:00:00Z')
            """
        )
        # Non-synthetic record must be rejected by CHECK constraint.
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO refunds (
                    refund_id, order_id, order_item_id, customer_unique_id,
                    requested_amount_brl, requested_freight_brl, requested_amount_inr,
                    fx_rate_used, demo_today_used, status, approval_type, is_synthetic, created_at
                ) VALUES ('r2', 'ord_2', 1, 'uid_2', 10.0, 0.0, 160.0, 16.0, '2018-09-01', 'pending_approval', 'human', 0, '2018-09-01T00:00:00Z')
                """
            )
    finally:
        conn.close()


def test_tickets_db_schema_constraints_and_idempotency(tmp_path: Path) -> None:
    db_path = tmp_path / "tickets.sqlite"
    init_tickets_db(db_path)
    init_tickets_db(db_path)  # idempotent rerun

    conn = sqlite3.connect(db_path)
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert "tickets" in tables

        conn.execute(
            """
            INSERT INTO tickets (ticket_id, customer_unique_id, trigger_code, summary, created_at)
            VALUES ('TKT-1', 'uid_1', 'ESC-01', 'Needs human help', '2018-09-01T00:00:00Z')
            """
        )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO tickets (ticket_id, customer_unique_id, trigger_code, summary, is_synthetic, created_at)
                VALUES ('TKT-2', 'uid_2', 'ESC-01', 'Bad row', 0, '2018-09-01T00:00:00Z')
                """
            )
    finally:
        conn.close()


def test_tickets_db_migrates_legacy_schema_without_idempotency_key(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy_tickets.sqlite"
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE tickets (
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
            INSERT INTO tickets (ticket_id, customer_unique_id, trigger_code, summary, created_at)
            VALUES ('TKT-LEGACY-1', 'uid_legacy', 'ESC-01', 'Existing ticket', '2018-08-31T00:00:00Z');
            """
        )
        conn.commit()
    finally:
        conn.close()

    init_tickets_db(db_path)
    init_tickets_db(db_path)  # idempotent rerun after migration

    conn = sqlite3.connect(db_path)
    try:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(tickets)").fetchall()}
        assert "idempotency_key" in cols

        indexes = {r[1]: r[2] for r in conn.execute("PRAGMA index_list(tickets)").fetchall()}
        assert indexes.get("idx_tickets_idempotency") == 1
        idx_cols = [r[2] for r in conn.execute("PRAGMA index_info(idx_tickets_idempotency)").fetchall()]
        assert idx_cols == ["idempotency_key"]

        preserved = conn.execute(
            "SELECT ticket_id, customer_unique_id, summary, idempotency_key FROM tickets WHERE ticket_id = 'TKT-LEGACY-1'"
        ).fetchone()
        assert preserved == ("TKT-LEGACY-1", "uid_legacy", "Existing ticket", None)

        conn.execute(
            """
            INSERT INTO tickets (ticket_id, idempotency_key, customer_unique_id, trigger_code, summary, created_at)
            VALUES ('TKT-NEW-1', 'idem-1', 'uid_1', 'ESC-01', 'First', '2018-09-01T00:00:00Z')
            """
        )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO tickets (ticket_id, idempotency_key, customer_unique_id, trigger_code, summary, created_at)
                VALUES ('TKT-NEW-2', 'idem-1', 'uid_1', 'ESC-01', 'Dup', '2018-09-01T00:00:00Z')
                """
            )
    finally:
        conn.close()


def test_loader_main_runs_without_openrouter_api_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    _create_fixture_raw_dir(data_dir)
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "processed" / "store.sqlite"))
    monkeypatch.setenv("DEMO_TODAY", "2018-09-01")
    monkeypatch.setenv("BRL_TO_INR_RATE", "16.0")
    monkeypatch.setenv("REFUND_APPROVAL_THRESHOLD_INR", "5000")

    rc = loader_main()
    assert rc == 0
    assert (tmp_path / "processed" / "store.sqlite").exists()
    out = capsys.readouterr().out
    assert '"customers": 4' in out
