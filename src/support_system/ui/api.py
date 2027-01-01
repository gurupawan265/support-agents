"""JSON API router (`/api`) mirroring the Jinja UI using shared session, CSRF, and service logic."""

from __future__ import annotations

import hmac
import logging
import os
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from support_system.a2a_escalation.tickets_client import TicketServiceClient, TicketServiceError
from support_system.agents.workflow import SupportWorkflow
from support_system.auth import CustomerAuthError, login_customer
from support_system.config import Settings
from support_system.rules.refund_rules import ConflictError
from support_system.ui.approver_app import APPROVER_COOKIE
from support_system.ui.customer_app import CUSTOMER_COOKIE
from support_system.ui.security import (
    ApproverUIState,
    CustomerUIState,
    UISessionStore,
    verify_csrf,
    verify_password,
)
from support_system.ui.service import (
    build_order_groups,
    load_customer_order_items,
    load_customer_refunds,
    load_pending_refunds,
    lookup_policy_section,
    perform_approver_decision,
    perform_customer_appeal,
    run_refund_preview,
    sanitize_chat_result,
    serialize_refund_record,
)
from support_system.ui.templates import format_short_id, human_reason

logger = logging.getLogger(__name__)


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CustomerLoginRequest(_StrictModel):
    customer_unique_id: str = Field(..., min_length=1, max_length=128)


class ChatRequest(_StrictModel):
    message: str = Field(..., min_length=1, max_length=2000)
    turn_id: str = Field("", max_length=128)


class RefundPreviewRequest(_StrictModel):
    order_id: str = Field(..., min_length=1, max_length=128)
    order_item_id: int = Field(..., ge=1)
    is_damaged: bool = False
    claim_freight: bool = False


class RefundConfirmRequest(_StrictModel):
    preview_id: str = Field(..., min_length=1, max_length=128)


class AppealRequest(_StrictModel):
    refund_id: str = Field(..., min_length=1, max_length=128)


class ApproverLoginRequest(_StrictModel):
    username: str = Field(..., min_length=1, max_length=128)
    password: str = Field(..., min_length=1, max_length=256)


class ApproverDecisionRequest(_StrictModel):
    refund_id: str = Field(..., min_length=1, max_length=128)
    decision: str = Field(..., min_length=1, max_length=64)
    rejection_reason: str = Field("", max_length=500)


class CloseTicketPayload(_StrictModel):
    resolution_note: str = Field(..., min_length=1, max_length=500)


_TRIGGER_LABELS: dict[str, str] = {
    "ESC-01": "Customer escalation",
    "ESC-02": "Refund appeal",
    "ESC-06": "Policy question not covered",
    "ESC-07": "Response needed review",
    "ESC-08": "Assistant error",
}


def _sanitize_ticket(row: dict[str, Any]) -> dict[str, Any]:
    """Strip internal `ESC-*` trigger codes before sending ticket rows to the browser."""
    raw_trigger = str(row.get("trigger_code") or "")
    prefix = raw_trigger.split("_", 1)[0].upper()
    label = _TRIGGER_LABELS.get(prefix, "Escalated request")
    cleaned = {k: v for k, v in row.items() if k != "trigger_code"}
    cleaned["trigger_label"] = label
    return cleaned


def _csrf_header(request: Request) -> str | None:
    return request.headers.get("X-CSRF-Token")


def _customer_session_payload(
    state: CustomerUIState,
    settings: Settings,
    mock_mode: bool,
) -> dict[str, Any]:
    cid = state.session.customer_unique_id
    return {
        "id": cid,
        "id_short": format_short_id(cid),
        "csrf_token": state.csrf_token,
        "turn_id": state.next_turn_id,
        "demo_today": settings.demo_today.isoformat(),
        "fx_rate": str(settings.brl_to_inr_rate),
        "mock_mode": mock_mode,
        "chat_history": list(state.chat_history),
        "active_preview_id": state.active_preview_id,
        "active_preview": state.last_preview_card if state.active_preview_id else None,
    }


def _approver_session_payload(state: ApproverUIState, mock_mode: bool) -> dict[str, Any]:
    return {
        "username": state.username,
        "csrf_token": state.csrf_token,
        "demo_today": os.getenv("DEMO_TODAY", "2018-09-01"),
        "fx_rate": os.getenv("BRL_TO_INR_RATE", "16.0"),
        "mock_mode": mock_mode,
    }


def build_api_router(
    *,
    settings: Settings,
    refunds_db_path: Path,
    workflow: SupportWorkflow,
    sessions: UISessionStore,
    approver_username: str | None,
    approver_password_hash: str | None,
    mock_mode: bool,
    tickets: TicketServiceClient | None = None,
) -> APIRouter:
    ticket_client = tickets or TicketServiceClient(
        base_url=settings.escalation_a2a_url,
        s2s_token=settings.internal_s2s_token.get_secret_value(),
    )
    router = APIRouter(prefix="/api")

    def _require_customer(request: Request, *, check_csrf: bool = False) -> CustomerUIState:
        state = sessions.get_customer(request.cookies.get(CUSTOMER_COOKIE))
        if state is None:
            raise HTTPException(status_code=401, detail="Customer login required.")
        if check_csrf and not verify_csrf(state.csrf_token, _csrf_header(request)):
            raise HTTPException(status_code=403, detail="Invalid CSRF token.")
        return state

    def _require_approver(request: Request, *, check_csrf: bool = False) -> ApproverUIState:
        state = sessions.get_approver(request.cookies.get(APPROVER_COOKIE))
        if state is None:
            raise HTTPException(status_code=401, detail="Approver login required.")
        if check_csrf and not verify_csrf(state.csrf_token, _csrf_header(request)):
            raise HTTPException(status_code=403, detail="Invalid CSRF token.")
        return state

    def _require_any_session(request: Request) -> None:
        if sessions.get_customer(request.cookies.get(CUSTOMER_COOKIE)) is not None:
            return
        if sessions.get_approver(request.cookies.get(APPROVER_COOKIE)) is not None:
            return
        raise HTTPException(status_code=401, detail="Login required.")

    # ── Customer endpoints ────────────────────────────────────────────────────

    @router.post("/customer/login")
    def api_customer_login(payload: CustomerLoginRequest, response: Response) -> dict[str, Any]:
        cid = payload.customer_unique_id.strip()
        if not cid:
            raise HTTPException(status_code=400, detail="Account ID is required.")
        try:
            cust_session = login_customer(settings.database_path, cid)
        except CustomerAuthError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        sid, state = sessions.create_customer(cust_session)
        response.set_cookie(CUSTOMER_COOKIE, sid, httponly=True, samesite="lax")
        return _customer_session_payload(state, settings, mock_mode)

    @router.post("/customer/logout")
    def api_customer_logout(request: Request, response: Response) -> dict[str, Any]:
        _require_customer(request, check_csrf=True)
        sessions.delete_customer(request.cookies.get(CUSTOMER_COOKIE))
        response.delete_cookie(CUSTOMER_COOKIE)
        return {"ok": True}

    @router.get("/customer/session")
    def api_customer_session(request: Request) -> dict[str, Any]:
        state = _require_customer(request)
        return _customer_session_payload(state, settings, mock_mode)

    @router.post("/customer/chat")
    async def api_customer_chat(request: Request, payload: ChatRequest) -> dict[str, Any]:
        state = _require_customer(request, check_csrf=True)
        message = payload.message.strip()
        if not message:
            raise HTTPException(status_code=400, detail="Message cannot be empty.")
        turn_id = payload.turn_id.strip()
        if not state.consume_turn_id(turn_id):
            cached = state.chat_turn_cache.get(turn_id)
            if cached is not None:
                return {**cached, "next_turn_id": state.next_turn_id, "duplicate": True}
            return {
                "answer": "",
                "route": "duplicate",
                "citations": [],
                "escalated": False,
                "ticket_id": None,
                "preview_id": None,
                "next_turn_id": state.next_turn_id,
                "duplicate": True,
            }

        history = list(state.chat_history)
        state.chat_history.append({"role": "user", "text": message})
        try:
            res = await workflow.handle_message(
                session=state.session, user_message=message, history=history
            )
        except Exception:  # noqa: BLE001 — never leak raw exceptions or traces
            logger.exception("Customer chat workflow failed")
            return JSONResponse(
                status_code=500,
                content={"detail": "Unable to process your message right now. Please try again."},
            )  # type: ignore[return-value]

        out = sanitize_chat_result(res, state.next_turn_id)
        state.chat_history.append(
            {
                "role": "assistant",
                "text": res.answer,
                "citations": out["citations"],
                "escalated": out["escalated"],
                "ticket_id": out["ticket_id"],
                "preview_id": out["preview_id"],
            }
        )
        if res.preview_id:
            state.active_preview_id = res.preview_id
            state.last_preview_text = res.answer
            state.last_preview_card = None
        state.active_tab = "chat"
        if turn_id:
            state.chat_turn_cache[turn_id] = out
        return out

    @router.get("/customer/orders")
    def api_customer_orders(request: Request) -> dict[str, Any]:
        state = _require_customer(request)
        items = load_customer_order_items(settings.database_path, state.session.customer_ids)
        refunds = load_customer_refunds(refunds_db_path, state.session.customer_unique_id)
        return {"orders": build_order_groups(items, refunds, settings.brl_to_inr_rate)}

    @router.post("/customer/refund/preview")
    def api_customer_refund_preview(request: Request, payload: RefundPreviewRequest) -> dict[str, Any]:
        state = _require_customer(request, check_csrf=True)
        order_id = payload.order_id.strip()
        if not order_id:
            raise HTTPException(status_code=400, detail="Order ID is required.")
        _, card = run_refund_preview(
            settings=settings,
            refunds_db_path=refunds_db_path,
            state=state,
            order_id=order_id,
            order_item_id=payload.order_item_id,
            is_damaged=payload.is_damaged,
            claim_freight=payload.claim_freight,
        )
        return card

    @router.post("/customer/refund/confirm")
    def api_customer_refund_confirm(request: Request, payload: RefundConfirmRequest) -> dict[str, Any]:
        state = _require_customer(request, check_csrf=True)
        preview_id = payload.preview_id.strip()
        if not preview_id:
            raise HTTPException(status_code=400, detail="Preview ID is required.")
        res = workflow.confirm_refund(session=state.session, preview_id=preview_id)
        if res.errors:
            code = res.reason_code or ""
            if code == "unauthorized":
                raise HTTPException(status_code=403, detail=human_reason(code))
            if code in (
                "preview_expired",
                "preview_already_used",
                "duplicate_refund",
                "already_rejected_appeal_only",
            ):
                raise HTTPException(status_code=409, detail=res.answer)
            if code == "preview_not_found":
                raise HTTPException(status_code=404, detail=res.answer)
            raise HTTPException(status_code=400, detail=res.answer)

        state.active_preview_id = None
        state.last_preview_text = res.answer
        state.last_preview_card = None
        state.chat_history.append({"role": "assistant", "text": res.answer})
        state.active_tab = "history"
        state.last_banner = "Refund request confirmed."
        return {
            "ok": True,
            "status": res.refund_status,
            "status_label": human_reason(res.refund_status),
            "message": res.answer,
        }

    @router.get("/customer/refunds")
    def api_customer_refunds(request: Request) -> dict[str, Any]:
        state = _require_customer(request)
        rows = load_customer_refunds(refunds_db_path, state.session.customer_unique_id)
        return {"refunds": [serialize_refund_record(r) for r in rows]}

    @router.post("/customer/appeal")
    async def api_customer_appeal(request: Request, payload: AppealRequest) -> dict[str, Any]:
        state = _require_customer(request, check_csrf=True)
        refund_id = payload.refund_id.strip()
        if not refund_id:
            raise HTTPException(status_code=400, detail="Refund ID is required.")
        return await perform_customer_appeal(
            state=state,
            refunds_db_path=refunds_db_path,
            workflow=workflow,
            refund_id=refund_id,
        )

    @router.get("/policies/section")
    def api_policy_section(
        request: Request,
        citation: str = Query(..., min_length=1, max_length=256),
    ) -> dict[str, Any]:
        _require_any_session(request)
        chunk = lookup_policy_section(workflow.policies_dir, citation)
        if chunk is None:
            raise HTTPException(status_code=404, detail="Policy section not found.")
        return chunk

    # ── Approver endpoints ────────────────────────────────────────────────────

    @router.post("/approver/login")
    def api_approver_login(payload: ApproverLoginRequest, response: Response) -> dict[str, Any]:
        if not approver_username or not approver_password_hash:
            raise HTTPException(status_code=401, detail="Approver credentials are not configured.")
        user_ok = hmac.compare_digest(payload.username.strip(), approver_username)
        pass_ok = verify_password(payload.password, approver_password_hash)
        if not (user_ok and pass_ok):
            raise HTTPException(status_code=401, detail="Invalid username or password.")
        sid, state = sessions.create_approver(payload.username.strip())
        response.set_cookie(APPROVER_COOKIE, sid, httponly=True, samesite="lax")
        return _approver_session_payload(state, mock_mode)

    @router.post("/approver/logout")
    def api_approver_logout(request: Request, response: Response) -> dict[str, Any]:
        _require_approver(request, check_csrf=True)
        sessions.delete_approver(request.cookies.get(APPROVER_COOKIE))
        response.delete_cookie(APPROVER_COOKIE)
        return {"ok": True}

    @router.get("/approver/session")
    def api_approver_session(request: Request) -> dict[str, Any]:
        state = _require_approver(request)
        return _approver_session_payload(state, mock_mode)

    @router.get("/approver/pending")
    def api_approver_pending(request: Request) -> dict[str, Any]:
        _require_approver(request)
        rows = load_pending_refunds(refunds_db_path)
        return {"pending": [serialize_refund_record(r, include_account=True) for r in rows]}

    @router.post("/approver/decision")
    def api_approver_decision(request: Request, payload: ApproverDecisionRequest) -> dict[str, Any]:
        state = _require_approver(request, check_csrf=True)
        try:
            return perform_approver_decision(
                refunds_db_path=refunds_db_path,
                refund_id=payload.refund_id.strip(),
                decision=payload.decision.strip(),
                reviewed_by=state.username,
                rejection_reason=payload.rejection_reason,
            )
        except ConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @router.get("/approver/tickets")
    async def api_approver_tickets(
        request: Request, status: str = Query("open", pattern="^(open|closed)$")
    ) -> dict[str, Any]:
        _require_approver(request)
        try:
            rows = await ticket_client.list_tickets(status)
            return {"tickets": [_sanitize_ticket(r) for r in rows]}
        except TicketServiceError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    @router.post("/approver/tickets/{ticket_id}/close")
    async def api_approver_close_ticket(
        request: Request, ticket_id: str, payload: CloseTicketPayload
    ) -> dict[str, Any]:
        state = _require_approver(request, check_csrf=True)
        try:
            return await ticket_client.close_ticket(
                ticket_id, closed_by=state.username, resolution_note=payload.resolution_note
            )
        except TicketServiceError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    return router
