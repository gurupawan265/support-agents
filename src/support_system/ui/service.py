"""Shared UI business/presentation orchestration used by both HTML routes and `/api` JSON routes.

Zero business rules live here: eligibility, thresholds, ownership, and FX math
stay in `support_system.rules.refund_rules` and `support_system.auth`.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
import sqlite3
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from support_system.agents.workflow import SupportWorkflow, WorkflowResult, format_transcript
from support_system.config import Settings
from support_system.rag.policy_retriever import load_policy_chunks
from support_system.rules.refund_rules import (
    ConflictError,
    RefundEvaluation,
    RefundPreview,
    apply_approver_decision,
    create_refund_preview,
)
from support_system.ui.security import CustomerUIState
from support_system.ui.templates import (
    format_brl_compact,
    format_inr_indian,
    format_short_id,
    human_reason,
)


def fmt_order_date(iso_date: str | None) -> str:
    if not iso_date:
        return "unknown date"
    try:
        d = date.fromisoformat(iso_date[:10])
        return d.strftime("%d %b %Y").lstrip("0")
    except ValueError:
        return iso_date[:10]


def order_label(order_id: str, purchase_date: str | None, order_status: str | None) -> str:
    status = str(order_status or "").replace("_", " ").capitalize() or "Unknown"
    return f"Order {format_short_id(order_id).rstrip('…')} · {fmt_order_date(purchase_date)} · {status}"


def unit_badge(refund_status: str | None) -> str | None:
    if refund_status in ("approved", "approved_without_freight"):
        return "Refunded"
    if refund_status == "pending_approval":
        return "Pending"
    if refund_status == "rejected":
        return "Rejected"
    return None


def build_order_groups(
    items: list[dict[str, Any]],
    refunds: list[dict[str, Any]],
    fx_rate: Decimal | float,
) -> list[dict[str, Any]]:
    """Group orders -> identical products (product_id, price, freight) -> individual units."""
    fx_dec = Decimal(str(fx_rate))
    status_by_item: dict[tuple[str, int], str] = {}
    for r in refunds:
        key = (str(r["order_id"]), int(r["order_item_id"]))
        status_by_item[key] = str(r["status"])

    orders_map: dict[str, dict[str, Any]] = {}
    for item in items:
        oid = str(item["order_id"])
        order_entry = orders_map.get(oid)
        if order_entry is None:
            order_entry = {
                "order_id": oid,
                "label": order_label(oid, item.get("purchase_date"), item.get("order_status")),
                "_groups_map": {},
                "groups": [],
            }
            orders_map[oid] = order_entry

        price_dec = Decimal(str(item["price"])).quantize(Decimal("0.01"))
        freight_dec = Decimal(str(item["freight_value"])).quantize(Decimal("0.01"))
        product_id = str(item.get("product_id") or "")
        gkey = (product_id, str(price_dec), str(freight_dec))

        groups_map = order_entry["_groups_map"]
        group = groups_map.get(gkey)
        if group is None:
            cat_raw = (item.get("category_en") or "").strip()
            cat = cat_raw.replace("_", " ").capitalize() if cat_raw else "No category"
            unit_inr = (price_dec * fx_dec).quantize(Decimal("0.01"))
            group = {
                "category": cat,
                "unit_inr": unit_inr,
                "units": [],
            }
            groups_map[gkey] = group
            order_entry["groups"].append(group)

        oid_item_id = int(item["order_item_id"])
        badge = unit_badge(status_by_item.get((oid, oid_item_id)))
        group["units"].append(
            {
                "unit_num": len(group["units"]) + 1,
                "order_item_id": oid_item_id,
                "order_item_key": f"{oid}|{oid_item_id}",
                "badge": badge,
                "disabled": badge is not None,
                "default_checked": False,
            }
        )

    result: list[dict[str, Any]] = []
    for order_entry in orders_map.values():
        groups_out: list[dict[str, Any]] = []
        for g in order_entry["groups"]:
            count = len(g["units"])
            unit_word = "unit" if count == 1 else "units"
            for u in g["units"]:
                if not u["disabled"]:
                    u["default_checked"] = True
                    break
            groups_out.append(
                {
                    "label": f"{g['category']} · {format_inr_indian(g['unit_inr'])} each · {count} {unit_word}",
                    "units": g["units"],
                }
            )
        result.append(
            {
                "order_id": order_entry["order_id"],
                "label": order_entry["label"],
                "groups": groups_out,
            }
        )
    return result


def load_customer_order_items(store_db_path: Path, customer_ids: tuple[str, ...]) -> list[dict[str, Any]]:
    if not customer_ids or not store_db_path.exists():
        return []
    placeholders = ", ".join("?" for _ in customer_ids)
    conn = sqlite3.connect(f"file:{store_db_path.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            f"""
            SELECT o.order_id, oi.order_item_id, oi.product_id, o.order_status,
                   substr(o.order_purchase_timestamp, 1, 10) AS purchase_date,
                   substr(o.order_delivered_customer_date, 1, 10) AS delivered_date,
                   oi.price, oi.freight_value,
                   t.product_category_name_english AS category_en
            FROM orders o
            JOIN order_items oi ON oi.order_id = o.order_id
            JOIN products p ON p.product_id = oi.product_id
            LEFT JOIN product_category_name_translation t
                ON t.product_category_name = p.product_category_name
            WHERE o.customer_id IN ({placeholders})
            ORDER BY o.order_purchase_timestamp DESC, o.order_id ASC, oi.order_item_id ASC
            LIMIT 100
            """,
            customer_ids,
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def load_customer_refunds(refunds_db_path: Path, customer_unique_id: str) -> list[dict[str, Any]]:
    if not refunds_db_path.exists():
        return []
    conn = sqlite3.connect(refunds_db_path)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT * FROM refunds WHERE customer_unique_id = ? ORDER BY created_at DESC",
            (customer_unique_id,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def load_pending_refunds(refunds_db_path: Path) -> list[dict[str, Any]]:
    if not refunds_db_path.exists():
        return []
    conn = sqlite3.connect(refunds_db_path)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT * FROM refunds WHERE status = 'pending_approval' ORDER BY created_at ASC"
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def serialize_refund_record(row: dict[str, Any], *, include_account: bool = False) -> dict[str, Any]:
    """Serialize a refund DB row for JSON responses with Python-formatted money strings."""
    req_inr = str(row.get("requested_amount_inr", "0.00"))
    app_inr = row.get("approved_amount_inr")
    status = str(row.get("status") or "")
    reason_code = str(row.get("reason_code") or "")
    rejection_reason = row.get("rejection_reason")
    out: dict[str, Any] = {
        "refund_id": str(row["refund_id"]),
        "order_id": str(row["order_id"]),
        "order_short": format_short_id(row["order_id"]),
        "order_item_id": int(row["order_item_id"]),
        "status": status,
        "status_label": human_reason(status),
        "reason_label": str(rejection_reason) if rejection_reason else human_reason(reason_code),
        "rejection_reason": str(rejection_reason) if rejection_reason else None,
        "requested_amount_inr": req_inr,
        "requested_amount_inr_fmt": format_inr_indian(req_inr),
        "approved_amount_inr": str(app_inr) if app_inr is not None else None,
        "approved_amount_inr_fmt": format_inr_indian(app_inr) if app_inr is not None else None,
        "is_damaged": bool(row.get("is_damaged")),
        "claim_freight": bool(row.get("claim_freight")),
        "can_appeal": status == "rejected",
        "created_at": str(row.get("created_at") or ""),
    }
    if include_account:
        cust_id = str(row.get("customer_unique_id") or "")
        out["customer_short"] = format_short_id(cust_id)
    return out


def build_refund_preview_card(
    outcome: RefundPreview | RefundEvaluation,
    settings: Settings,
) -> dict[str, Any]:
    """Build the single shared preview card dictionary for HTML and JSON responses."""
    if isinstance(outcome, RefundPreview):
        ev = outcome.evaluation
        fx_dec = Decimal(str(settings.brl_to_inr_rate))
        price_inr = (ev.requested_amount_brl * fx_dec).quantize(Decimal("0.01"))
        freight_inr = (ev.requested_freight_brl * fx_dec).quantize(Decimal("0.01"))
        return {
            "preview_id": outcome.preview_id,
            "title": "Refund preview (not saved yet)",
            "order_id": ev.order_id,
            "order_short": format_short_id(ev.order_id),
            "order_item_id": ev.order_item_id,
            "status": ev.status,
            "show_amounts": True,
            "price_inr": str(price_inr),
            "price_inr_fmt": format_inr_indian(price_inr),
            "freight_inr": str(freight_inr),
            "freight_inr_fmt": format_inr_indian(freight_inr),
            "total_inr": str(ev.requested_amount_inr),
            "total_inr_fmt": format_inr_indian(ev.requested_amount_inr),
            "price_brl_fmt": format_brl_compact(ev.requested_amount_brl),
            "freight_brl_fmt": format_brl_compact(ev.requested_freight_brl),
            "outcome_label": (
                "Auto-approved on confirm"
                if ev.status == "approved"
                else "Needs human review"
            ),
            "explanation": human_reason(ev.reason_code),
            "freight_note": (
                "Shipping was excluded because shipping refunds apply only to damaged items."
                if (ev.claim_freight and not ev.is_damaged)
                else None
            ),
        }
    return {
        "preview_id": None,
        "title": "Refund not eligible",
        "order_id": outcome.order_id,
        "order_short": format_short_id(outcome.order_id),
        "order_item_id": outcome.order_item_id,
        "status": outcome.status,
        "show_amounts": False,
        "outcome_label": "Not eligible",
        "explanation": human_reason(outcome.reason_code),
        "freight_note": None,
    }


def run_refund_preview(
    *,
    settings: Settings,
    refunds_db_path: Path,
    state: CustomerUIState,
    order_id: str,
    order_item_id: int,
    is_damaged: bool,
    claim_freight: bool,
) -> tuple[RefundPreview | RefundEvaluation, dict[str, Any]]:
    """Run plain-Python refund preview (0 model calls) and update session UI state."""
    outcome = create_refund_preview(
        store_db_path=settings.database_path,
        refunds_db_path=refunds_db_path,
        customer_unique_id=state.session.customer_unique_id,
        order_id=order_id,
        order_item_id=order_item_id,
        demo_today=settings.demo_today,
        brl_to_inr_rate=settings.brl_to_inr_rate,
        approval_threshold_inr=settings.refund_approval_threshold_inr,
        is_damaged=is_damaged,
        claim_freight=claim_freight,
    )
    card = build_refund_preview_card(outcome, settings)
    state.active_tab = "refund"
    state.last_preview_text = None
    state.last_preview_card = card
    if isinstance(outcome, RefundPreview):
        state.active_preview_id = outcome.preview_id
        state.last_banner = "Refund preview ready."
    else:
        state.active_preview_id = None
        state.last_banner = "Refund check finished."
    return outcome, card


async def perform_customer_appeal(
    *,
    state: CustomerUIState,
    refunds_db_path: Path,
    workflow: SupportWorkflow,
    refund_id: str,
) -> dict[str, Any]:
    """Verify rejected refund ownership and invoke A2A escalation (never exposes ESC-* codes)."""
    refunds = load_customer_refunds(refunds_db_path, state.session.customer_unique_id)
    match = next((r for r in refunds if r["refund_id"] == refund_id and r["status"] == "rejected"), None)
    if match is None:
        raise HTTPException(status_code=403, detail="Rejected refund not found for this customer.")

    esc = await workflow.escalation_client.escalate(
        customer_unique_id=state.session.customer_unique_id,
        trigger_code="ESC-02_appeal",
        message=f"Customer appealed rejected refund {refund_id}.",
        order_id=match["order_id"],
        refund_id=refund_id,
        **({"transcript": format_transcript(state.chat_history)} if state.chat_history else {}),
    )
    ok = bool(esc.ok and esc.ticket_id)
    ticket_id = esc.ticket_id if ok else None
    status = (esc.status or "open") if ok else None
    message = (
        f"Your appeal has been escalated to human support (synthetic demo ticket `{ticket_id}`, status: `{status}`)."
        if ok
        else "Our escalation service is currently unavailable. No ticket was created. Please try again shortly."
    )
    state.chat_history.append({"role": "assistant", "text": message})
    state.active_tab = "chat"
    state.last_banner = "Appeal processed."
    return {
        "ok": ok,
        "ticket_id": ticket_id,
        "status": status,
        "message": message,
    }


def perform_approver_decision(
    *,
    refunds_db_path: Path,
    refund_id: str,
    decision: str,
    reviewed_by: str,
    rejection_reason: str,
) -> dict[str, Any]:
    """Validate and apply an approver decision; raises HTTPException(400) or ConflictError."""
    if decision not in ("approve", "approve_without_freight", "reject"):
        raise HTTPException(status_code=400, detail="Invalid decision.")
    cleaned_reason = rejection_reason.strip()
    if decision == "reject" and not cleaned_reason:
        raise HTTPException(status_code=400, detail="Rejection reason is required when rejecting a refund.")

    rec = apply_approver_decision(
        refunds_db_path=refunds_db_path,
        refund_id=refund_id,
        decision=decision,  # type: ignore[arg-type]
        reviewed_by=reviewed_by,
        rejection_reason=cleaned_reason or None,
    )
    status_label = human_reason(rec.status)
    return {
        "refund_id": rec.refund_id,
        "status": rec.status,
        "status_label": status_label,
        "approved_amount_inr": str(rec.approved_amount_inr) if rec.approved_amount_inr is not None else None,
        "approved_amount_inr_fmt": (
            format_inr_indian(rec.approved_amount_inr) if rec.approved_amount_inr is not None else None
        ),
        "message": f"Updated {format_short_id(rec.refund_id)}: {status_label}.",
    }


def sanitize_chat_result(res: WorkflowResult, next_turn_id: str) -> dict[str, Any]:
    """Project `WorkflowResult` to browser-safe JSON (no traces, thoughts, raw errors, or ESC-*)."""
    safe_route = res.route if not str(res.route).upper().startswith("ESC-") else "escalate"
    return {
        "answer": res.answer,
        "route": safe_route,
        "citations": list(res.citations),
        "escalated": bool(res.escalated),
        "ticket_id": res.ticket_id,
        "preview_id": res.preview_id,
        "next_turn_id": next_turn_id,
    }


def lookup_policy_section(policies_dir: Path, citation: str) -> dict[str, Any] | None:
    """Return the exact policy chunk matching `citation`, or `None` if not found."""
    target = citation.strip()
    if not target:
        return None
    for chunk in load_policy_chunks(policies_dir):
        if chunk.citation == target:
            return {
                "citation": chunk.citation,
                "doc_id": chunk.doc_id,
                "doc_title": chunk.doc_title,
                "section": chunk.section,
                "text": chunk.text,
            }
    return None
