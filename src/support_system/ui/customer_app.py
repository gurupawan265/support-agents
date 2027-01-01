"""Customer chat UI routes (server-enforced auth, CSRF, XSS-escaped templates)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from support_system.agents.workflow import SupportWorkflow
from support_system.auth import CustomerAuthError, login_customer
from support_system.config import Settings
from support_system.ui.security import CustomerUIState, UISessionStore, verify_csrf
from support_system.ui.service import (
    build_order_groups,
    load_customer_order_items,
    load_customer_refunds,
    perform_customer_appeal,
    run_refund_preview,
)
from support_system.ui.templates import render

CUSTOMER_COOKIE = "customer_session"

__all__ = ["CUSTOMER_COOKIE", "build_customer_router", "build_order_groups"]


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
        items = load_customer_order_items(settings.database_path, state.session.customer_ids)
        refunds = load_customer_refunds(refunds_db_path, state.session.customer_unique_id)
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
        if not state.consume_turn_id(turn_id):
            state.active_tab = "chat"
            return RedirectResponse(url="/customer", status_code=303)

        history = list(state.chat_history)
        state.chat_history.append({"role": "user", "text": message})
        res = await workflow.handle_message(
            session=state.session, user_message=message, history=history
        )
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
        # Picker goes STRAIGHT to plain-Python preview (0 model calls).
        state = _require_state(request, csrf_token)
        try:
            order_id, raw_item_id = order_item_key.split("|", 1)
            order_item_id = int(raw_item_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid order/item selection.") from exc

        run_refund_preview(
            settings=settings,
            refunds_db_path=refunds_db_path,
            state=state,
            order_id=order_id,
            order_item_id=order_item_id,
            is_damaged=(is_damaged == "1"),
            claim_freight=(claim_freight == "1"),
        )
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
        await perform_customer_appeal(
            state=state,
            refunds_db_path=refunds_db_path,
            workflow=workflow,
            refund_id=refund_id,
        )
        return RedirectResponse(url="/customer", status_code=303)

    return router
