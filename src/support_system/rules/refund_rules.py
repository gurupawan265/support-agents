"""Deterministic plain-Python refund eligibility rules, preview, and atomic write.

No LLM calls. All money calculations use `Decimal` rounded with `ROUND_HALF_UP`.
"""

from __future__ import annotations

import sqlite3
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Literal

EXCLUDED_CATEGORIES = frozenset(
    {
        "health_beauty",
        "perfumery",
        "food_drink",
        "watches_gifts",
    }
)

ACTIVE_OR_FINAL_STATUSES = (
    "approved",
    "approved_without_freight",
    "pending_approval",
    "rejected",
)
CUMULATIVE_STATUSES = (
    "approved",
    "approved_without_freight",
    "pending_approval",
)

TWO_DP = Decimal("0.01")


class RefundError(Exception):
    """Base error for deterministic refund rule violations."""

    def __init__(self, reason_code: str, message: str) -> None:
        super().__init__(message)
        self.reason_code = reason_code


class PreviewError(RefundError):
    """Raised when a preview is missing, expired, reused, or belongs to another customer."""


class ConflictError(RefundError):
    """Raised when a refund record cannot transition from its current state."""


def _q2(value: Decimal) -> Decimal:
    return value.quantize(TWO_DP, rounding=ROUND_HALF_UP)


def _to_decimal(value: object) -> Decimal:
    if isinstance(value, Decimal):
        return _q2(value)
    return _q2(Decimal(str(value)))


def brl_to_inr(amount_brl: Decimal | float | str, fx_rate: Decimal | float | str) -> Decimal:
    """Convert BRL to INR using `Decimal` arithmetic rounded to 2 decimal places."""
    return _q2(_to_decimal(amount_brl) * Decimal(str(fx_rate)))


def _utc_now(now: datetime | None = None) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    if now.tzinfo is None:
        return now.replace(tzinfo=timezone.utc)
    return now.astimezone(timezone.utc)


def _parse_date(ts: str | None) -> date | None:
    if not ts:
        return None
    return date.fromisoformat(ts.strip()[:10])


@dataclass(frozen=True)
class RefundEvaluation:
    """Outcome of pure refund eligibility evaluation."""

    allowed: bool
    status: Literal["approved", "pending_approval", "denied"]
    reason_code: str
    message: str
    order_id: str
    order_item_id: int
    customer_unique_id: str
    requested_amount_brl: Decimal = Decimal("0.00")
    requested_freight_brl: Decimal = Decimal("0.00")
    requested_amount_inr: Decimal = Decimal("0.00")
    cumulative_order_refund_inr: Decimal = Decimal("0.00")
    fx_rate_used: Decimal = Decimal("0.00")
    demo_today_used: date | None = None
    is_damaged: bool = False
    claim_freight: bool = False


@dataclass(frozen=True)
class RefundPreview:
    """Server-side one-time refund preview persisted in `refund_previews`."""

    preview_id: str
    evaluation: RefundEvaluation
    expires_at: datetime


@dataclass(frozen=True)
class RefundRecord:
    """Persisted row from `refunds` table."""

    refund_id: str
    order_id: str
    order_item_id: int
    customer_unique_id: str
    requested_amount_brl: Decimal
    requested_freight_brl: Decimal
    requested_amount_inr: Decimal
    approved_amount_brl: Decimal | None
    approved_freight_brl: Decimal | None
    approved_amount_inr: Decimal | None
    fx_rate_used: Decimal
    demo_today_used: str
    is_damaged: bool
    claim_freight: bool
    status: str
    approval_type: str
    reason_code: str | None
    rejection_reason: str | None
    reviewed_by: str | None
    reviewed_at: str | None
    is_synthetic: bool
    source: str
    created_at: str


def _row_to_record(row: sqlite3.Row) -> RefundRecord:
    return RefundRecord(
        refund_id=row["refund_id"],
        order_id=row["order_id"],
        order_item_id=row["order_item_id"],
        customer_unique_id=row["customer_unique_id"],
        requested_amount_brl=_to_decimal(row["requested_amount_brl"]),
        requested_freight_brl=_to_decimal(row["requested_freight_brl"]),
        requested_amount_inr=_to_decimal(row["requested_amount_inr"]),
        approved_amount_brl=_to_decimal(row["approved_amount_brl"]) if row["approved_amount_brl"] is not None else None,
        approved_freight_brl=_to_decimal(row["approved_freight_brl"]) if row["approved_freight_brl"] is not None else None,
        approved_amount_inr=_to_decimal(row["approved_amount_inr"]) if row["approved_amount_inr"] is not None else None,
        fx_rate_used=Decimal(str(row["fx_rate_used"])),
        demo_today_used=row["demo_today_used"],
        is_damaged=bool(row["is_damaged"]),
        claim_freight=bool(row["claim_freight"]),
        status=row["status"],
        approval_type=row["approval_type"],
        reason_code=row["reason_code"],
        rejection_reason=row["rejection_reason"],
        reviewed_by=row["reviewed_by"],
        reviewed_at=row["reviewed_at"],
        is_synthetic=bool(row["is_synthetic"]),
        source=row["source"],
        created_at=row["created_at"],
    )


def _open_store_ro(store_db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{store_db_path.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _open_refunds_rw(refunds_db_path: Path) -> sqlite3.Connection:
    # isolation_level=None lets us manage explicit BEGIN IMMEDIATE / COMMIT / ROLLBACK.
    conn = sqlite3.connect(refunds_db_path, timeout=10.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    return conn


def _check_existing_and_cumulative(
    refunds_conn: sqlite3.Connection,
    order_id: str,
    order_item_id: int,
    new_requested_inr: Decimal,
) -> tuple[str | None, Decimal]:
    """Return `(deny_reason_or_none, cumulative_order_refund_inr)` inside current connection."""
    existing = refunds_conn.execute(
        """
        SELECT status FROM refunds
        WHERE order_id = ? AND order_item_id = ?
          AND status IN ('approved', 'approved_without_freight', 'pending_approval', 'rejected')
        LIMIT 1
        """,
        (order_id, order_item_id),
    ).fetchone()
    if existing is not None:
        if existing["status"] == "rejected":
            return "already_rejected_appeal_only", Decimal("0.00")
        return "duplicate_refund", Decimal("0.00")

    rows = refunds_conn.execute(
        """
        SELECT approved_amount_inr, requested_amount_inr
        FROM refunds
        WHERE order_id = ?
          AND status IN ('approved', 'approved_without_freight', 'pending_approval')
        """,
        (order_id,),
    ).fetchall()
    existing_sum = sum(
        (
            _to_decimal(r["approved_amount_inr"])
            if r["approved_amount_inr"] is not None
            else _to_decimal(r["requested_amount_inr"])
        )
        for r in rows
    )
    return None, _q2(existing_sum + new_requested_inr)


def _decide_outcome(
    *,
    missing_category: bool,
    is_damaged: bool,
    claim_freight: bool,
    cumulative_inr: Decimal,
    approval_threshold_inr: Decimal,
) -> tuple[Literal["approved", "pending_approval"], str, str]:
    if missing_category:
        return (
            "pending_approval",
            "missing_category",
            "Product has no category; human approval is required.",
        )
    if is_damaged and claim_freight:
        return (
            "pending_approval",
            "damage_freight_claim",
            "Damage claim requesting freight requires human approval.",
        )
    if cumulative_inr > approval_threshold_inr:
        return (
            "pending_approval",
            "above_threshold",
            f"Cumulative order refund (INR {cumulative_inr}) exceeds INR {approval_threshold_inr}; human approval is required.",
        )
    return (
        "approved",
        "auto_approved",
        f"Eligible for auto-approval (cumulative order refund INR {cumulative_inr} <= INR {approval_threshold_inr}).",
    )


def evaluate_refund_eligibility(
    *,
    store_db_path: Path,
    refunds_db_path: Path,
    customer_unique_id: str,
    order_id: str,
    order_item_id: int,
    demo_today: date,
    brl_to_inr_rate: Decimal | float | str,
    approval_threshold_inr: Decimal | float | str = Decimal("5000.00"),
    is_damaged: bool = False,
    claim_freight: bool = False,
    return_window_days: int = 30,
) -> tuple[RefundEvaluation, bool]:
    """Evaluate all refund rules in plain Python. Returns `(evaluation, missing_category)`."""
    fx_rate = Decimal(str(brl_to_inr_rate))
    threshold = _to_decimal(approval_threshold_inr)

    def _deny(code: str, msg: str) -> tuple[RefundEvaluation, bool]:
        return (
            RefundEvaluation(
                allowed=False,
                status="denied",
                reason_code=code,
                message=msg,
                order_id=order_id,
                order_item_id=order_item_id,
                customer_unique_id=customer_unique_id,
                fx_rate_used=fx_rate,
                demo_today_used=demo_today,
                is_damaged=is_damaged,
                claim_freight=claim_freight,
            ),
            False,
        )

    store_conn = _open_store_ro(store_db_path)
    try:
        order = store_conn.execute(
            """
            SELECT o.order_id, o.order_status, o.order_delivered_customer_date,
                   c.customer_unique_id
            FROM orders o
            JOIN customers c ON c.customer_id = o.customer_id
            WHERE o.order_id = ?
            """,
            (order_id,),
        ).fetchone()
        if order is None or order["customer_unique_id"] != customer_unique_id:
            return _deny("unauthorized", "Order not found for the logged-in customer.")

        if order["order_status"] != "delivered":
            return _deny(
                "ineligible_status",
                f"Order status '{order['order_status']}' is not eligible for automated refund (only 'delivered').",
            )

        delivered_date = _parse_date(order["order_delivered_customer_date"])
        if delivered_date is None:
            return _deny("missing_delivery_date", "Order has no recorded delivery date.")

        days_since_delivery = (demo_today - delivered_date).days
        if days_since_delivery < 0:
            return _deny(
                "invalid_reference_date",
                f"DEMO_TODAY ({demo_today}) is before order delivery date ({delivered_date}).",
            )
        if days_since_delivery > return_window_days:
            return _deny(
                "outside_return_window",
                f"Order was delivered {days_since_delivery} days before {demo_today} (limit: {return_window_days} days).",
            )

        item = store_conn.execute(
            """
            SELECT oi.order_item_id, oi.price, oi.freight_value,
                   p.product_category_name,
                   t.product_category_name_english
            FROM order_items oi
            JOIN products p ON p.product_id = oi.product_id
            LEFT JOIN product_category_name_translation t
                ON t.product_category_name = p.product_category_name
            WHERE oi.order_id = ? AND oi.order_item_id = ?
            """,
            (order_id, order_item_id),
        ).fetchone()
        if item is None:
            return _deny("item_not_found", f"Item {order_item_id} not found on order {order_id}.")

        raw_cat = (item["product_category_name"] or "").strip()
        eng_cat = (item["product_category_name_english"] or "").strip()
        if eng_cat in EXCLUDED_CATEGORIES:
            return _deny(
                "excluded_category",
                f"Category '{eng_cat}' is excluded from returns and refunds.",
            )
        missing_category = (raw_cat == "" or eng_cat == "")

        req_price_brl = _to_decimal(item["price"])
        freight_allowed = is_damaged and claim_freight
        req_freight_brl = _to_decimal(item["freight_value"]) if freight_allowed else Decimal("0.00")
        req_inr = brl_to_inr(req_price_brl + req_freight_brl, fx_rate)
    finally:
        store_conn.close()

    refunds_conn = _open_refunds_rw(refunds_db_path)
    try:
        deny_code, cumulative_inr = _check_existing_and_cumulative(
            refunds_conn, order_id, order_item_id, req_inr
        )
    finally:
        refunds_conn.close()

    if deny_code == "already_rejected_appeal_only":
        return _deny(
            "already_rejected_appeal_only",
            "This item's refund was previously rejected and cannot be requested again. You may appeal via escalation.",
        )
    if deny_code == "duplicate_refund":
        return _deny(
            "duplicate_refund",
            "A refund for this item is already approved or pending approval.",
        )

    status, reason_code, message = _decide_outcome(
        missing_category=missing_category,
        is_damaged=is_damaged,
        claim_freight=claim_freight,
        cumulative_inr=cumulative_inr,
        approval_threshold_inr=threshold,
    )
    if claim_freight and not is_damaged:
        message = f"{message} Freight was excluded because freight can only be claimed for damaged items."
    return (
        RefundEvaluation(
            allowed=True,
            status=status,
            reason_code=reason_code,
            message=message,
            order_id=order_id,
            order_item_id=order_item_id,
            customer_unique_id=customer_unique_id,
            requested_amount_brl=req_price_brl,
            requested_freight_brl=req_freight_brl,
            requested_amount_inr=req_inr,
            cumulative_order_refund_inr=cumulative_inr,
            fx_rate_used=fx_rate,
            demo_today_used=demo_today,
            is_damaged=is_damaged,
            claim_freight=claim_freight,
        ),
        missing_category,
    )


def create_refund_preview(
    *,
    store_db_path: Path,
    refunds_db_path: Path,
    customer_unique_id: str,
    order_id: str,
    order_item_id: int,
    demo_today: date,
    brl_to_inr_rate: Decimal | float | str,
    approval_threshold_inr: Decimal | float | str = Decimal("5000.00"),
    is_damaged: bool = False,
    claim_freight: bool = False,
    ttl_seconds: int = 600,
    now: datetime | None = None,
) -> RefundPreview | RefundEvaluation:
    """Evaluate eligibility and, if allowed, store a one-time expiring preview server-side."""
    evaluation, _ = evaluate_refund_eligibility(
        store_db_path=store_db_path,
        refunds_db_path=refunds_db_path,
        customer_unique_id=customer_unique_id,
        order_id=order_id,
        order_item_id=order_item_id,
        demo_today=demo_today,
        brl_to_inr_rate=brl_to_inr_rate,
        approval_threshold_inr=approval_threshold_inr,
        is_damaged=is_damaged,
        claim_freight=claim_freight,
    )
    if not evaluation.allowed:
        return evaluation

    current = _utc_now(now)
    expires_at = current + timedelta(seconds=ttl_seconds)
    preview_id = f"prv_{uuid.uuid4().hex}"

    conn = _open_refunds_rw(refunds_db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            """
            INSERT INTO refund_previews (
                preview_id, customer_unique_id, order_id, order_item_id,
                requested_amount_brl, requested_freight_brl, requested_amount_inr,
                fx_rate_used, demo_today_used, is_damaged, claim_freight,
                expires_at, consumed, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
            """,
            (
                preview_id,
                evaluation.customer_unique_id,
                evaluation.order_id,
                evaluation.order_item_id,
                float(evaluation.requested_amount_brl),
                float(evaluation.requested_freight_brl),
                float(evaluation.requested_amount_inr),
                float(evaluation.fx_rate_used),
                evaluation.demo_today_used.isoformat() if evaluation.demo_today_used else "",
                int(evaluation.is_damaged),
                int(evaluation.claim_freight),
                expires_at.isoformat(),
                current.isoformat(),
            ),
        )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()

    return RefundPreview(preview_id=preview_id, evaluation=evaluation, expires_at=expires_at)


def confirm_refund_preview(
    *,
    store_db_path: Path,
    refunds_db_path: Path,
    preview_id: str,
    customer_unique_id: str,
    approval_threshold_inr: Decimal | float | str = Decimal("5000.00"),
    now: datetime | None = None,
) -> RefundRecord:
    """Atomically verify preview, re-check duplicate/cumulative rules, and persist refund."""
    current = _utc_now(now)
    threshold = _to_decimal(approval_threshold_inr)

    # First verify category status read-only (outside write lock).
    conn = _open_refunds_rw(refunds_db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        preview = conn.execute(
            "SELECT * FROM refund_previews WHERE preview_id = ?",
            (preview_id,),
        ).fetchone()
        if preview is None:
            conn.execute("ROLLBACK")
            raise PreviewError("preview_not_found", "Refund preview not found.")
        if preview["customer_unique_id"] != customer_unique_id:
            conn.execute("ROLLBACK")
            raise PreviewError("unauthorized", "Refund preview does not belong to this customer.")
        if preview["consumed"]:
            conn.execute("ROLLBACK")
            raise PreviewError("preview_already_used", "Refund preview has already been confirmed.")

        expires_at = datetime.fromisoformat(preview["expires_at"])
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if current >= expires_at:
            conn.execute("ROLLBACK")
            raise PreviewError("preview_expired", "Refund preview has expired. Please request a new preview.")

        updated = conn.execute(
            "UPDATE refund_previews SET consumed = 1 WHERE preview_id = ? AND consumed = 0",
            (preview_id,),
        )
        if updated.rowcount != 1:
            conn.execute("ROLLBACK")
            raise PreviewError("preview_already_used", "Refund preview has already been confirmed.")

        order_id = preview["order_id"]
        order_item_id = int(preview["order_item_id"])
        is_damaged = bool(preview["is_damaged"])
        claim_freight = bool(preview["claim_freight"])
        fx_rate = Decimal(str(preview["fx_rate_used"]))
        req_price_brl = _to_decimal(preview["requested_amount_brl"])
        req_freight_brl = (
            _to_decimal(preview["requested_freight_brl"])
            if (is_damaged and claim_freight)
            else Decimal("0.00")
        )
        req_inr = brl_to_inr(req_price_brl + req_freight_brl, fx_rate)

        # Check product category read-only so missing category always goes to human approval.
        store_conn = _open_store_ro(store_db_path)
        try:
            item_cat = store_conn.execute(
                """
                SELECT p.product_category_name, t.product_category_name_english
                FROM order_items oi
                JOIN products p ON p.product_id = oi.product_id
                LEFT JOIN product_category_name_translation t
                    ON t.product_category_name = p.product_category_name
                WHERE oi.order_id = ? AND oi.order_item_id = ?
                """,
                (order_id, order_item_id),
            ).fetchone()
        finally:
            store_conn.close()

        raw_cat = (item_cat["product_category_name"] or "").strip() if item_cat else ""
        eng_cat = (item_cat["product_category_name_english"] or "").strip() if item_cat else ""
        missing_category = (raw_cat == "" or eng_cat == "")

        deny_code, cumulative_inr = _check_existing_and_cumulative(
            conn, order_id, order_item_id, req_inr
        )
        if deny_code is not None:
            conn.execute("ROLLBACK")
            raise RefundError(deny_code, f"Refund blocked atomically: {deny_code}.")

        status, reason_code, _ = _decide_outcome(
            missing_category=missing_category,
            is_damaged=is_damaged,
            claim_freight=claim_freight,
            cumulative_inr=cumulative_inr,
            approval_threshold_inr=threshold,
        )
        approval_type = "auto" if status == "approved" else "human"
        app_brl = float(req_price_brl) if status == "approved" else None
        app_freight_brl = float(req_freight_brl) if status == "approved" else None
        app_inr = float(req_inr) if status == "approved" else None
        refund_id = f"ref_{uuid.uuid4().hex[:16]}"

        conn.execute(
            """
            INSERT INTO refunds (
                refund_id, order_id, order_item_id, customer_unique_id,
                requested_amount_brl, requested_freight_brl, requested_amount_inr,
                approved_amount_brl, approved_freight_brl, approved_amount_inr,
                fx_rate_used, demo_today_used, is_damaged, claim_freight,
                status, approval_type, reason_code, is_synthetic, source, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 'synthetic', ?)
            """,
            (
                refund_id,
                order_id,
                order_item_id,
                customer_unique_id,
                float(req_price_brl),
                float(req_freight_brl),
                float(req_inr),
                app_brl,
                app_freight_brl,
                app_inr,
                float(fx_rate),
                preview["demo_today_used"],
                int(is_damaged),
                int(claim_freight),
                status,
                approval_type,
                reason_code,
                current.isoformat(),
            ),
        )
        row = conn.execute("SELECT * FROM refunds WHERE refund_id = ?", (refund_id,)).fetchone()
        conn.execute("COMMIT")
        return _row_to_record(row)
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def apply_approver_decision(
    *,
    refunds_db_path: Path,
    refund_id: str,
    decision: Literal["approve", "approve_without_freight", "reject"],
    reviewed_by: str,
    rejection_reason: str | None = None,
    now: datetime | None = None,
) -> RefundRecord:
    """Apply an approver decision conditionally ONLY when `status = 'pending_approval'`."""
    if decision == "reject" and not (rejection_reason and rejection_reason.strip()):
        raise ValueError("rejection_reason is required when rejecting a refund.")

    current = _utc_now(now).isoformat()
    conn = _open_refunds_rw(refunds_db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        existing = conn.execute(
            "SELECT * FROM refunds WHERE refund_id = ?",
            (refund_id,),
        ).fetchone()
        if existing is None:
            conn.execute("ROLLBACK")
            raise ConflictError("refund_not_found", f"Refund {refund_id} not found.")

        fx_rate = Decimal(str(existing["fx_rate_used"]))
        req_price_brl = _to_decimal(existing["requested_amount_brl"])
        req_freight_brl = _to_decimal(existing["requested_freight_brl"])

        if decision == "approve":
            new_status = "approved"
            app_brl: float | None = float(req_price_brl)
            app_freight_brl: float | None = float(req_freight_brl)
            app_inr: float | None = float(brl_to_inr(req_price_brl + req_freight_brl, fx_rate))
            reason: str | None = None
        elif decision == "approve_without_freight":
            new_status = "approved_without_freight"
            app_brl = float(req_price_brl)
            app_freight_brl = 0.0
            app_inr = float(brl_to_inr(req_price_brl, fx_rate))
            reason = None
        else:
            new_status = "rejected"
            app_brl = None
            app_freight_brl = None
            app_inr = None
            reason = rejection_reason.strip() if rejection_reason else None

        updated = conn.execute(
            """
            UPDATE refunds
            SET status = ?,
                approved_amount_brl = ?,
                approved_freight_brl = ?,
                approved_amount_inr = ?,
                rejection_reason = ?,
                reviewed_by = ?,
                reviewed_at = ?
            WHERE refund_id = ? AND status = 'pending_approval'
            """,
            (
                new_status,
                app_brl,
                app_freight_brl,
                app_inr,
                reason,
                reviewed_by,
                current,
                refund_id,
            ),
        )
        if updated.rowcount != 1:
            conn.execute("ROLLBACK")
            raise ConflictError(
                "already_finalized",
                f"Refund {refund_id} is no longer pending_approval.",
            )

        row = conn.execute("SELECT * FROM refunds WHERE refund_id = ?", (refund_id,)).fetchone()
        conn.execute("COMMIT")
        return _row_to_record(row)
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()
