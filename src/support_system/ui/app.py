"""Combined FastAPI UI application hosting `/customer` and `/approver` pages."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI
from fastapi.responses import RedirectResponse

from support_system.agents.workflow import SupportWorkflow
from support_system.config import Settings, load_settings
from support_system.db.refunds_db import DEFAULT_REFUNDS_DB_PATH, init_refunds_db
from support_system.ui.api import build_api_router
from support_system.ui.approver_app import build_approver_router
from support_system.ui.customer_app import build_customer_router
from support_system.ui.security import UISessionStore, make_mock_agent_runner


def create_ui_app(
    *,
    settings: Settings,
    refunds_db_path: Path = DEFAULT_REFUNDS_DB_PATH,
    workflow: SupportWorkflow | None = None,
    approver_username: str | None = None,
    approver_password_hash: str | None = None,
    mock_mode: bool | None = None,
) -> FastAPI:
    init_refunds_db(refunds_db_path)
    use_mock = settings.ui_mock_mode if mock_mode is None else mock_mode
    sessions = UISessionStore()

    wf = workflow or SupportWorkflow(
        settings=settings,
        refunds_db_path=refunds_db_path,
        agent_runner=make_mock_agent_runner() if use_mock else None,
        model_factory=(lambda *_: "mock-model") if use_mock else None,
    )
    eff_user = approver_username if approver_username is not None else settings.approver_username
    eff_hash = (
        approver_password_hash
        if approver_password_hash is not None
        else (
            settings.approver_password_hash.get_secret_value()
            if settings.approver_password_hash
            else None
        )
    )

    app = FastAPI(title="Customer Support UI", version="0.1.0")

    @app.get("/")
    def root() -> RedirectResponse:
        return RedirectResponse(url="/customer", status_code=303)

    app.include_router(
        build_customer_router(
            settings=settings,
            refunds_db_path=refunds_db_path,
            workflow=wf,
            sessions=sessions,
            mock_mode=use_mock,
        )
    )
    app.include_router(
        build_approver_router(
            refunds_db_path=refunds_db_path,
            sessions=sessions,
            approver_username=eff_user,
            approver_password_hash=eff_hash,
            mock_mode=use_mock,
        )
    )
    app.include_router(
        build_api_router(
            settings=settings,
            refunds_db_path=refunds_db_path,
            workflow=wf,
            sessions=sessions,
            approver_username=eff_user,
            approver_password_hash=eff_hash,
            mock_mode=use_mock,
        )
    )
    return app


def main() -> int:
    settings = load_settings()
    mock_flag = os.getenv("UI_MOCK_MODE", "").strip().lower() in ("1", "true", "yes")
    app = create_ui_app(settings=settings, mock_mode=mock_flag or settings.ui_mock_mode)
    uvicorn.run(app, host="127.0.0.1", port=8000)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
