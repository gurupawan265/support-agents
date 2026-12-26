"""Customer chat UI routes (server-enforced auth, CSRF, XSS-escaped templates)."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from support_system.agents.refund import (
    format_refund_denied_message,
    format_refund_preview_message,
)
from support_system.agents.workflow import SupportWorkflow
from support_system.auth import CustomerAuthError, login_customer
from support_system.config import Settings
from support_system.rules.refund_rules import RefundPreview, create_refund_preview
from support_system.ui.security import CustomerUIState, UISessionStore, verify_csrf
from support_system.ui.templates import render

CUSTOMER_COOKIE = "customer_session"


def _load_customer_order_items(store_db_path: Path, customer_ids: tuple[str, ...]) -> list[dict[str, Any]]:
    if not customer_ids or not store_db_path.exists():
        return []
    placeholders = ", ".join("?" for _ in customer_ids)
    conn = sqlite3.connect(f"file:{store_db_path.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            f"""
            SELECT o.order_id, oi.order_item_id, o.order_status,
                   substr(o.order_delivered_customer_date, 1, 10) AS delivered_date,
                   oi.price, oi.freight_value,
                   t.product_category_name_english AS category_en
            FROM orders o
            JOIN order_items oi ON oi.order_id = o.order_id
            JOIN products p ON p.product_id = oi.product_id
            LEFT JOIN product_category_name_translation t
                ON t.product_category_name = p.product_category_name
            WHERE o.customer_id IN ({placeholders})
            ORDER BY o.order_purchase_timestamp DESC, oi.order_item_id ASC
            LIMIT 30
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
        html = render(
            "customer.html",
            mock_mode=mock_mode,
            demo_today=settings.demo_today.isoformat(),
            fx_rate=settings.brl_to_inr_rate,
            customer_unique_id=state.session.customer_unique_id,
            csrf_token=state.csrf_token,
            chat_history=state.chat_history,
            order_items=items,
            refunds=refunds,
            active_preview_id=state.active_preview_id,
            last_preview_text=state.last_preview_text,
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

    @router.post("/chat", response_class=HTMLResponse)
    async def customer_chat(
        request: Request,
        message: str = Form(...),
        csrf_token: str = Form(...),
    ) -> HTMLResponse:
        state = _require_state(request, csrf_token)
        state.chat_history.append({"role": "user", "text": message})
        res = await workflow.handle_message(session=state.session, user_message=message)
        state.chat_history.append({"role": "assistant", "text": res.answer})
        if res.preview_id:
            state.active_preview_id = res.preview_id
            state.last_preview_text = res.answer
        state.last_banner = f"Route: {res.route} · Model calls: {res.model_calls}"
        return _render_home(state)

    @router.post("/refund/preview", response_class=HTMLResponse)
    def customer_refund_preview(
        request: Request,
        order_item_key: str = Form(...),
        is_damaged: str = Form("0"),
        claim_freight: str = Form("0"),
        csrf_token: str = Form(...),
    ) -> HTMLResponse:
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
        if isinstance(outcome, RefundPreview):
            state.active_preview_id = outcome.preview_id
            state.last_preview_text = format_refund_preview_message(outcome)
            state.last_banner = "Refund preview created via picker (0 model calls)."
        else:
            state.active_preview_id = None
            state.last_preview_text = format_refund_denied_message(outcome)
            state.last_banner = f"Refund denied ({outcome.reason_code}, 0 model calls)."
        return _render_home(state)

    @router.post("/refund/confirm", response_class=HTMLResponse)
    def customer_refund_confirm(
        request: Request,
        preview_id: str = Form(...),
        csrf_token: str = Form(...),
    ) -> HTMLResponse:
        state = _require_state(request, csrf_token)
        res = workflow.confirm_refund(session=state.session, preview_id=preview_id)
        state.active_preview_id = None
        state.last_preview_text = res.answer
        state.chat_history.append({"role": "assistant", "text": res.answer})
        state.last_banner = "Refund confirm processed directly (0 model calls)."
        return _render_home(state)

    @router.post("/appeal", response_class=HTMLResponse)
    async def customer_appeal(
        request: Request,
        refund_id: str = Form(...),
        csrf_token: str = Form(...),
    ) -> HTMLResponse:
        state = _require_state(request, csrf_token)
        # Verify refund belongs to this customer before appealing.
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
        state.last_banner = "Appeal processed."
        return _render_home(state)

    return router
