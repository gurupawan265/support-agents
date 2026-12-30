"""Customer chat UI routes (server-enforced auth, CSRF, XSS-escaped templates)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
import sqlite3
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from support_system.agents.workflow import SupportWorkflow
from support_system.auth import CustomerAuthError, login_customer
from support_system.config import Settings
from support_system.rules.refund_rules import RefundPreview, create_refund_preview
from support_system.ui.security import CustomerUIState, UISessionStore, verify_csrf
from support_system.ui.templates import (
    format_brl_compact,
    format_inr_indian,
    format_short_id,
    human_reason,
    render,
)

CUSTOMER_COOKIE = "customer_session"


def _fmt_order_date(iso_date: str | None) -> str:
    if not iso_date:
        return "unknown date"
    try:
        d = date.fromisoformat(iso_date[:10])
        return d.strftime("%d %b %Y").lstrip("0")
    except ValueError:
        return iso_date[:10]


def _order_label(order_id: str, purchase_date: str | None, order_status: str | None) -> str:
    status = str(order_status or "").replace("_", " ").capitalize() or "Unknown"
    return f"Order {format_short_id(order_id).rstrip('…')} · {_fmt_order_date(purchase_date)} · {status}"


def _unit_badge(refund_status: str | None) -> str | None:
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
                "label": _order_label(oid, item.get("purchase_date"), item.get("order_status")),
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
        badge = _unit_badge(status_by_item.get((oid, oid_item_id)))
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


def _load_customer_order_items(store_db_path: Path, customer_ids: tuple[str, ...]) -> list[dict[str, Any]]:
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


def _load_customer_refunds(refunds_db_path: Path, customer_unique_id: str) -> list[dict[str, Any]]:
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


def build_customer_router(
    *,
    settings: Settings,
    refunds_db_path: Path,
    workflow: SupportWorkflow,
    sessions: UISessionStore,
    mock_mode: bool,
) -> APIRouter:
    router = APIRouter(prefix="/customer")

    def _require_state(request: Request, csrf_token: str | None = None) -> CustomerUIState:
        sid = request.cookies.get(CUSTOMER_COOKIE)
        state = sessions.get_customer(sid)
        if state is None:
            raise HTTPException(status_code=401, detail="Customer login required.")
        if csrf_token is not None and not verify_csrf(state.csrf_token, csrf_token):
            raise HTTPException(status_code=403, detail="Invalid CSRF token.")
        return state

    def _render_home(state: CustomerUIState) -> HTMLResponse:
        items = _load_customer_order_items(settings.database_path, state.session.customer_ids)
        refunds = _load_customer_refunds(refunds_db_path, state.session.customer_unique_id)
        order_groups = build_order_groups(items, refunds, settings.brl_to_inr_rate)
        html = render(
            "customer.html",
            mock_mode=mock_mode,
            demo_today=settings.demo_today.isoformat(),
            fx_rate=settings.brl_to_inr_rate,
            customer_unique_id=state.session.customer_unique_id,
            csrf_token=state.csrf_token,
            turn_id=state.next_turn_id,
            active_tab=state.active_tab,
            chat_history=state.chat_history,
            order_groups=order_groups,
            refunds=refunds,
            active_preview_id=state.active_preview_id,
            last_preview_text=state.last_preview_text,
            preview_card=state.last_preview_card,
            banner=state.last_banner,
        )
        return HTMLResponse(html)

    @router.get("", response_class=HTMLResponse)
    def customer_home(request: Request) -> HTMLResponse:
        sid = request.cookies.get(CUSTOMER_COOKIE)
        state = sessions.get_customer(sid)
        if state is None:
            return HTMLResponse(
                render(
                    "customer_login.html",
                    mock_mode=mock_mode,
                    demo_today=settings.demo_today.isoformat(),
                    fx_rate=settings.brl_to_inr_rate,
                    error=None,
                )
            )
        return _render_home(state)

    @router.post("/login")
    def customer_login(customer_unique_id: str = Form(...)) -> Any:
        try:
            cust_session = login_customer(settings.database_path, customer_unique_id)
        except CustomerAuthError as exc:
            return HTMLResponse(
                render(
                    "customer_login.html",
                    mock_mode=mock_mode,
                    demo_today=settings.demo_today.isoformat(),
                    fx_rate=settings.brl_to_inr_rate,
                    error=str(exc),
                ),
                status_code=401,
            )
        sid, _ = sessions.create_customer(cust_session)
        resp = RedirectResponse(url="/customer", status_code=303)
        resp.set_cookie(CUSTOMER_COOKIE, sid, httponly=True, samesite="lax")
        return resp

    @router.post("/logout")
    def customer_logout(request: Request, csrf_token: str = Form(...)) -> RedirectResponse:
        _require_state(request, csrf_token)
        sessions.delete_customer(request.cookies.get(CUSTOMER_COOKIE))
        resp = RedirectResponse(url="/customer", status_code=303)
        resp.delete_cookie(CUSTOMER_COOKIE)
        return resp

    @router.post("/chat")
    async def customer_chat(
        request: Request,
        message: str = Form(...),
        csrf_token: str = Form(...),
        turn_id: str = Form(""),
    ) -> RedirectResponse:
        state = _require_state(request, csrf_token)
        # Guard against double-click / browser refresh resubmissions (PRG + one-time turn_id).
        if not state.consume_turn_id(turn_id):
            state.active_tab = "chat"
            return RedirectResponse(url="/customer", status_code=303)

        state.chat_history.append({"role": "user", "text": message})
        res = await workflow.handle_message(session=state.session, user_message=message)
        state.chat_history.append({"role": "assistant", "text": res.answer})
        if res.preview_id:
            state.active_preview_id = res.preview_id
            state.last_preview_text = res.answer
            state.last_preview_card = None
        state.active_tab = "chat"
        state.last_banner = f"Answered ({res.model_calls} model call{'s' if res.model_calls != 1 else ''})."
        return RedirectResponse(url="/customer", status_code=303)

    @router.post("/refund/preview")
    def customer_refund_preview(
        request: Request,
        order_item_key: str = Form(...),
        is_damaged: str = Form("0"),
        claim_freight: str = Form("0"),
        csrf_token: str = Form(...),
    ) -> RedirectResponse:
        # Picker goes STRAIGHT to plain-Python preview (0 model calls!).
        state = _require_state(request, csrf_token)
        try:
            order_id, raw_item_id = order_item_key.split("|", 1)
            order_item_id = int(raw_item_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid order/item selection.") from exc

        outcome = create_refund_preview(
            store_db_path=settings.database_path,
            refunds_db_path=refunds_db_path,
            customer_unique_id=state.session.customer_unique_id,
            order_id=order_id,
            order_item_id=order_item_id,
            demo_today=settings.demo_today,
            brl_to_inr_rate=settings.brl_to_inr_rate,
            approval_threshold_inr=settings.refund_approval_threshold_inr,
            is_damaged=(is_damaged == "1"),
            claim_freight=(claim_freight == "1"),
        )
        state.active_tab = "refund"
        if isinstance(outcome, RefundPreview):
            ev = outcome.evaluation
            fx_dec = Decimal(str(settings.brl_to_inr_rate))
            price_inr = (ev.requested_amount_brl * fx_dec).quantize(Decimal("0.01"))
            freight_inr = (ev.requested_freight_brl * fx_dec).quantize(Decimal("0.01"))
            state.active_preview_id = outcome.preview_id
            state.last_preview_text = None
            state.last_preview_card = {
                "title": "Refund preview (not saved yet)",
                "order_id": ev.order_id,
                "order_item_id": ev.order_item_id,
                "status": ev.status,
                "show_amounts": True,
                "price_inr": str(price_inr),
                "freight_inr": str(freight_inr),
                "total_inr": str(ev.requested_amount_inr),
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
            state.last_banner = "Refund preview ready."
        else:
            state.active_preview_id = None
            state.last_preview_text = None
            state.last_preview_card = {
                "title": "Refund not eligible",
                "order_id": outcome.order_id,
                "order_item_id": outcome.order_item_id,
                "status": outcome.status,
                "show_amounts": False,
                "outcome_label": "Not eligible",
                "explanation": human_reason(outcome.reason_code),
                "freight_note": None,
            }
            state.last_banner = "Refund check finished."
        return RedirectResponse(url="/customer", status_code=303)

    @router.post("/refund/confirm")
    def customer_refund_confirm(
        request: Request,
        preview_id: str = Form(...),
        csrf_token: str = Form(...),
    ) -> RedirectResponse:
        state = _require_state(request, csrf_token)
        res = workflow.confirm_refund(session=state.session, preview_id=preview_id)
        state.active_preview_id = None
        state.last_preview_text = res.answer
        state.last_preview_card = None
        state.chat_history.append({"role": "assistant", "text": res.answer})
        state.active_tab = "history"
        state.last_banner = "Refund request confirmed."
        return RedirectResponse(url="/customer", status_code=303)

    @router.post("/appeal")
    async def customer_appeal(
        request: Request,
        refund_id: str = Form(...),
        csrf_token: str = Form(...),
    ) -> RedirectResponse:
        state = _require_state(request, csrf_token)
        refunds = _load_customer_refunds(refunds_db_path, state.session.customer_unique_id)
        match = next((r for r in refunds if r["refund_id"] == refund_id and r["status"] == "rejected"), None)
        if match is None:
            raise HTTPException(status_code=403, detail="Rejected refund not found for this customer.")

        esc = await workflow.escalation_client.escalate(
            customer_unique_id=state.session.customer_unique_id,
            trigger_code="ESC-02_appeal",
            message=f"Customer appealed rejected refund {refund_id}.",
            order_id=match["order_id"],
            refund_id=refund_id,
        )
        reply = (
            f"Your appeal has been escalated to human support (synthetic demo ticket `{esc.ticket_id}`, status: `{esc.status or 'open'}`)."
            if (esc.ok and esc.ticket_id)
            else "Our escalation service is currently unavailable. No ticket was created. Please try again shortly."
        )
        state.chat_history.append({"role": "assistant", "text": reply})
        state.active_tab = "chat"
        state.last_banner = "Appeal processed."
        return RedirectResponse(url="/customer", status_code=303)

    return router
