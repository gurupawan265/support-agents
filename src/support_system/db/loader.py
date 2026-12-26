"""Idempotent loader for Olist CSV datasets into a read-only SQLite store (`store.sqlite`).

Skips `olist_geolocation_dataset.csv` by design. Builds into a temporary SQLite
file and atomically replaces the target so reruns are always safe and duplicate-free.
"""

from __future__ import annotations

import csv
import json
import os
import sqlite3
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from dotenv import dotenv_values

EXCLUDED_CATEGORIES = (
    "health_beauty",
    "perfumery",
    "food_drink",
    "watches_gifts",
)

# (table_name, csv_filename) — geolocation intentionally excluded.
OLIST_TABLES: tuple[tuple[str, str], ...] = (
    ("customers", "olist_customers_dataset.csv"),
    ("orders", "olist_orders_dataset.csv"),
    ("order_items", "olist_order_items_dataset.csv"),
    ("order_payments", "olist_order_payments_dataset.csv"),
    ("order_reviews", "olist_order_reviews_dataset.csv"),
    ("products", "olist_products_dataset.csv"),
    ("sellers", "olist_sellers_dataset.csv"),
    ("product_category_name_translation", "product_category_name_translation.csv"),
)

SCHEMA_SQL = """
CREATE TABLE customers (
    customer_id TEXT PRIMARY KEY,
    customer_unique_id TEXT NOT NULL,
    customer_zip_code_prefix TEXT,
    customer_city TEXT,
    customer_state TEXT
);
CREATE INDEX idx_customers_unique_id ON customers (customer_unique_id);

CREATE TABLE orders (
    order_id TEXT PRIMARY KEY,
    customer_id TEXT NOT NULL,
    order_status TEXT NOT NULL,
    order_purchase_timestamp TEXT,
    order_approved_at TEXT,
    order_delivered_carrier_date TEXT,
    order_delivered_customer_date TEXT,
    order_estimated_delivery_date TEXT
);
CREATE INDEX idx_orders_customer_id ON orders (customer_id);
CREATE INDEX idx_orders_status ON orders (order_status);

CREATE TABLE order_items (
    order_id TEXT NOT NULL,
    order_item_id INTEGER NOT NULL,
    product_id TEXT NOT NULL,
    seller_id TEXT NOT NULL,
    shipping_limit_date TEXT,
    price REAL NOT NULL,
    freight_value REAL NOT NULL,
    PRIMARY KEY (order_id, order_item_id)
);
CREATE INDEX idx_order_items_product_id ON order_items (product_id);

CREATE TABLE order_payments (
    order_id TEXT NOT NULL,
    payment_sequential INTEGER NOT NULL,
    payment_type TEXT,
    payment_installments INTEGER,
    payment_value REAL,
    PRIMARY KEY (order_id, payment_sequential)
);

CREATE TABLE order_reviews (
    review_id TEXT NOT NULL,
    order_id TEXT NOT NULL,
    review_score INTEGER,
    review_comment_title TEXT,
    review_comment_message TEXT,
    review_creation_date TEXT,
    review_answer_timestamp TEXT
);
CREATE INDEX idx_order_reviews_order_id ON order_reviews (order_id);

CREATE TABLE products (
    product_id TEXT PRIMARY KEY,
    product_category_name TEXT,
    product_name_lenght INTEGER,
    product_description_lenght INTEGER,
    product_photos_qty INTEGER,
    product_weight_g INTEGER,
    product_length_cm INTEGER,
    product_height_cm INTEGER,
    product_width_cm INTEGER
);

CREATE TABLE sellers (
    seller_id TEXT PRIMARY KEY,
    seller_zip_code_prefix TEXT,
    seller_city TEXT,
    seller_state TEXT
);

CREATE TABLE product_category_name_translation (
    product_category_name TEXT PRIMARY KEY,
    product_category_name_english TEXT NOT NULL
);
"""

INT_COLUMNS = {
    "order_item_id",
    "payment_sequential",
    "payment_installments",
    "review_score",
    "product_name_lenght",
    "product_description_lenght",
    "product_photos_qty",
    "product_weight_g",
    "product_length_cm",
    "product_height_cm",
    "product_width_cm",
}
FLOAT_COLUMNS = {"price", "freight_value", "payment_value"}


def _coerce(col: str, val: str | None) -> Any:
    if val is None:
        return None
    text = val.strip()
    if text == "":
        return None
    if col in INT_COLUMNS:
        return int(float(text))
    if col in FLOAT_COLUMNS:
        return float(text)
    return text


def _load_csv_into_table(conn: sqlite3.Connection, table: str, csv_path: Path) -> int:
    with csv_path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        if not reader.fieldnames:
            return 0
        cols = [c.strip() for c in reader.fieldnames]
        placeholders = ", ".join("?" for _ in cols)
        col_list = ", ".join(cols)
        sql = f"INSERT INTO {table} ({col_list}) VALUES ({placeholders})"

        batch: list[tuple[Any, ...]] = []
        total = 0
        for row in reader:
            batch.append(tuple(_coerce(c, row.get(c)) for c in cols))
            if len(batch) >= 5000:
                conn.executemany(sql, batch)
                total += len(batch)
                batch.clear()
        if batch:
            conn.executemany(sql, batch)
            total += len(batch)
        return total


def build_store_db(raw_dir: Path, db_path: Path) -> dict[str, int]:
    """Build `store.sqlite` atomically from Olist CSVs in `raw_dir`. Safe to rerun."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = db_path.with_suffix(db_path.suffix + ".tmp")
    if tmp_path.exists():
        tmp_path.unlink()

    counts: dict[str, int] = {}
    conn = sqlite3.connect(tmp_path)
    try:
        conn.executescript(SCHEMA_SQL)
        with conn:
            for table, filename in OLIST_TABLES:
                csv_path = raw_dir / filename
                if not csv_path.exists():
                    raise FileNotFoundError(f"Missing required Olist CSV: {csv_path}")
                counts[table] = _load_csv_into_table(conn, table, csv_path)
    finally:
        conn.close()

    os.replace(tmp_path, db_path)
    return counts


def audit_categories(db_path: Path) -> dict[str, Any]:
    """Verify excluded category spellings and count products with no category."""
    conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    try:
        eng_rows = conn.execute(
            "SELECT product_category_name_english FROM product_category_name_translation"
        ).fetchall()
        eng_set = {r[0] for r in eng_rows}

        excluded_status = {cat: (cat in eng_set) for cat in EXCLUDED_CATEGORIES}
        missing_categories = [cat for cat, ok in excluded_status.items() if not ok]

        products_no_cat = conn.execute(
            "SELECT COUNT(*) FROM products "
            "WHERE product_category_name IS NULL OR TRIM(product_category_name) = ''"
        ).fetchone()[0]
        total_products = conn.execute("SELECT COUNT(*) FROM products").fetchone()[0]

        return {
            "total_english_categories": len(eng_set),
            "excluded_category_matches": excluded_status,
            "missing_excluded_categories": missing_categories,
            "total_products": total_products,
            "products_without_category": products_no_cat,
        }
    finally:
        conn.close()


def find_demo_customers(
    db_path: Path,
    *,
    demo_today: date,
    brl_to_inr_rate: float,
    approval_threshold_inr: float,
    window_days: int = 30,
) -> dict[str, Any]:
    """Find demo customers with delivered orders within `window_days` before `demo_today`."""
    start_date = (demo_today - timedelta(days=window_days)).isoformat()
    end_date = demo_today.isoformat()
    threshold_brl = approval_threshold_inr / brl_to_inr_rate

    conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        recent_count = conn.execute(
            """
            SELECT COUNT(*) FROM orders
            WHERE order_status = 'delivered'
              AND order_delivered_customer_date IS NOT NULL
              AND substr(order_delivered_customer_date, 1, 10) >= ?
              AND substr(order_delivered_customer_date, 1, 10) <= ?
            """,
            (start_date, end_date),
        ).fetchone()[0]

        multi_order = conn.execute(
            """
            SELECT c.customer_unique_id,
                   COUNT(DISTINCT o.order_id) AS total_orders,
                   COUNT(DISTINCT CASE
                       WHEN o.order_status = 'delivered'
                        AND o.order_delivered_customer_date IS NOT NULL
                        AND substr(o.order_delivered_customer_date, 1, 10) BETWEEN ? AND ?
                       THEN o.order_id END) AS recent_delivered_orders
            FROM customers c
            JOIN orders o ON o.customer_id = c.customer_id
            GROUP BY c.customer_unique_id
            HAVING recent_delivered_orders >= 1 AND total_orders >= 2
            ORDER BY recent_delivered_orders DESC, total_orders DESC
            LIMIT 5
            """,
            (start_date, end_date),
        ).fetchall()

        high_value = conn.execute(
            """
            SELECT c.customer_unique_id,
                   o.order_id,
                   substr(o.order_delivered_customer_date, 1, 10) AS delivered_date,
                   ROUND(SUM(oi.price), 2) AS items_brl,
                   ROUND(SUM(oi.freight_value), 2) AS freight_brl,
                   ROUND(SUM(oi.price + oi.freight_value), 2) AS total_brl
            FROM customers c
            JOIN orders o ON o.customer_id = c.customer_id
            JOIN order_items oi ON oi.order_id = o.order_id
            WHERE o.order_status = 'delivered'
              AND o.order_delivered_customer_date IS NOT NULL
              AND substr(o.order_delivered_customer_date, 1, 10) BETWEEN ? AND ?
            GROUP BY o.order_id
            HAVING items_brl > ?
            ORDER BY items_brl DESC
            LIMIT 5
            """,
            (start_date, end_date, threshold_brl),
        ).fetchall()

        sample_standard = conn.execute(
            """
            SELECT c.customer_unique_id,
                   o.order_id,
                   substr(o.order_delivered_customer_date, 1, 10) AS delivered_date,
                   ROUND(SUM(oi.price), 2) AS items_brl
            FROM customers c
            JOIN orders o ON o.customer_id = c.customer_id
            JOIN order_items oi ON oi.order_id = o.order_id
            WHERE o.order_status = 'delivered'
              AND o.order_delivered_customer_date IS NOT NULL
              AND substr(o.order_delivered_customer_date, 1, 10) BETWEEN ? AND ?
            GROUP BY o.order_id
            HAVING items_brl <= ?
            ORDER BY delivered_date DESC
            LIMIT 5
            """,
            (start_date, end_date, threshold_brl),
        ).fetchall()

        def _fmt_hv(row: sqlite3.Row) -> dict[str, Any]:
            d = dict(row)
            d["items_inr"] = round(d["items_brl"] * brl_to_inr_rate, 2)
            d["total_inr"] = round(d["total_brl"] * brl_to_inr_rate, 2)
            return d

        def _fmt_std(row: sqlite3.Row) -> dict[str, Any]:
            d = dict(row)
            d["items_inr"] = round(d["items_brl"] * brl_to_inr_rate, 2)
            return d

        return {
            "window": {"start": start_date, "end": end_date, "demo_today": end_date},
            "brl_to_inr_rate": brl_to_inr_rate,
            "approval_threshold_inr": approval_threshold_inr,
            "delivered_orders_in_window": recent_count,
            "multi_order_customers_in_window": [dict(r) for r in multi_order],
            "high_value_orders_above_threshold": [_fmt_hv(r) for r in high_value],
            "standard_orders_within_threshold": [_fmt_std(r) for r in sample_standard],
        }
    finally:
        conn.close()


def _load_loader_config() -> tuple[Path, date, float, float]:
    """Read only DB/demo settings so `db.loader` never requires `OPENROUTER_API_KEY`."""
    file_vals = {k: v for k, v in dotenv_values(".env").items() if v is not None}
    merged = {**file_vals, **os.environ}
    db_path = Path(merged.get("DATABASE_PATH") or "data/processed/store.sqlite")
    demo_today = date.fromisoformat(merged.get("DEMO_TODAY") or "2018-09-01")
    brl_to_inr_rate = float(merged.get("BRL_TO_INR_RATE") or "16.0")
    threshold_inr = float(merged.get("REFUND_APPROVAL_THRESHOLD_INR") or "5000")
    return db_path, demo_today, brl_to_inr_rate, threshold_inr


def main() -> int:
    db_path, demo_today, brl_to_inr_rate, threshold_inr = _load_loader_config()
    raw_dir = Path("data/raw")

    counts = build_store_db(raw_dir, db_path)
    cat_audit = audit_categories(db_path)
    demo = find_demo_customers(
        db_path,
        demo_today=demo_today,
        brl_to_inr_rate=brl_to_inr_rate,
        approval_threshold_inr=threshold_inr,
    )
    print(json.dumps({"row_counts": counts, "category_audit": cat_audit, "demo_customers": demo}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
