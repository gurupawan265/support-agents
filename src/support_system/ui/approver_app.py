"""Human approver login and refund approval screen routes (server-enforced auth & CSRF)."""

from __future__ import annotations

import hmac
import os
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from support_system.rules.refund_rules import ConflictError
from support_system.ui.security import ApproverUIState, UISessionStore, verify_csrf, verify_password
from support_system.ui.service import load_pending_refunds, perform_approver_decision
from support_system.ui.templates import render

APPROVER_COOKIE = "approver_session"


def build_approver_router(
    *,
    refunds_db_path: Path,
    sessions: UISessionStore,
    approver_username: str | None,
    approver_password_hash: str | None,
    mock_mode: bool,
) -> APIRouter:
    router = APIRouter(prefix="/approver")

    def _require_state(request: Request, csrf_token: str | None = None) -> ApproverUIState:
        sid = request.cookies.get(APPROVER_COOKIE)
        state = sessions.get_approver(sid)
        if state is None:
            raise HTTPException(status_code=401, detail="Approver login required.")
        if csrf_token is not None and not verify_csrf(state.csrf_token, csrf_token):
            raise HTTPException(status_code=403, detail="Invalid CSRF token.")
        return state

    def _render_dashboard(
        state: ApproverUIState,
        *,
        banner: str | None = None,
        error: str | None = None,
        status_code: int = 200,
    ) -> HTMLResponse:
        pending = load_pending_refunds(refunds_db_path)
        return HTMLResponse(
            render(
                "approver.html",
                mock_mode=mock_mode,
                demo_today=os.getenv("DEMO_TODAY", "2018-09-01"),
                fx_rate=os.getenv("BRL_TO_INR_RATE", "16.0"),
                username=state.username,
                csrf_token=state.csrf_token,
                pending=pending,
                banner=banner,
                error=error,
            ),
            status_code=status_code,
        )

    @router.get("", response_class=HTMLResponse)
    def approver_home(request: Request) -> HTMLResponse:
        sid = request.cookies.get(APPROVER_COOKIE)
        state = sessions.get_approver(sid)
        if state is None:
            return HTMLResponse(render("approver_login.html", mock_mode=mock_mode, error=None))
        return _render_dashboard(state)

    @router.post("/login")
    def approver_login(username: str = Form(...), password: str = Form(...)) -> Any:
        if not approver_username or not approver_password_hash:
            return HTMLResponse(
                render(
                    "approver_login.html",
                    mock_mode=mock_mode,
                    error="Approver credentials are not configured on the server.",
                ),
                status_code=401,
            )
        user_ok = hmac.compare_digest(username.strip(), approver_username)
        pass_ok = verify_password(password, approver_password_hash)
        if not (user_ok and pass_ok):
            return HTMLResponse(
                render("approver_login.html", mock_mode=mock_mode, error="Invalid username or password."),
                status_code=401,
            )
        sid, _ = sessions.create_approver(username.strip())
        resp = RedirectResponse(url="/approver", status_code=303)
        resp.set_cookie(APPROVER_COOKIE, sid, httponly=True, samesite="lax")
        return resp

    @router.post("/logout")
    def approver_logout(request: Request, csrf_token: str = Form(...)) -> RedirectResponse:
        _require_state(request, csrf_token)
        sessions.delete_approver(request.cookies.get(APPROVER_COOKIE))
        resp = RedirectResponse(url="/approver", status_code=303)
        resp.delete_cookie(APPROVER_COOKIE)
        return resp

    @router.post("/decision", response_class=HTMLResponse)
    def approver_decision(
        request: Request,
        refund_id: str = Form(...),
        decision: str = Form(...),
        rejection_reason: str = Form(""),
        csrf_token: str = Form(...),
    ) -> HTMLResponse:
        state = _require_state(request, csrf_token)
        try:
            result = perform_approver_decision(
                refunds_db_path=refunds_db_path,
                refund_id=refund_id,
                decision=decision,
                reviewed_by=state.username,
                rejection_reason=rejection_reason,
            )
            return _render_dashboard(state, banner=result["message"])
        except HTTPException as exc:
            if exc.status_code == 400 and decision == "reject":
                return _render_dashboard(state, error=str(exc.detail), status_code=400)
            raise
        except ConflictError as exc:
            return _render_dashboard(state, error=str(exc), status_code=409)

    return router
