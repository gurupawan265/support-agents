"""Run ONE live refund preview (uses temp refunds.sqlite), then confirm via code (0 LLM calls)."""

from __future__ import annotations

import asyncio
import json
import tempfile
from dataclasses import asdict
from pathlib import Path

from support_system.agents.workflow import SupportWorkflow
from support_system.auth import login_customer
from support_system.config import load_settings
from support_system.db.refunds_db import init_refunds_db

# Real delivered order within 30 days of DEMO_TODAY=2018-09-01 (BRL 103.90 = INR 1,662.40)
DEMO_UID = "13f8b06b650bf87fba85d1b6d1d3594a"
DEMO_ORDER = "d5244670e213108e7d21f54a42548613"
QUERY = f"Please refund item 1 from my order {DEMO_ORDER}."


async def main() -> int:
    settings = load_settings()
    session = login_customer(Path(settings.database_path), DEMO_UID)

    with tempfile.TemporaryDirectory() as tmp:
        temp_refunds_db = Path(tmp) / "refunds.sqlite"
        init_refunds_db(temp_refunds_db)

        wf = SupportWorkflow(settings=settings, refunds_db_path=temp_refunds_db)
        preview_res = await wf.handle_message(session=session, user_message=QUERY)
        confirm_res = None
        if preview_res.preview_id:
            confirm_res = wf.confirm_refund(session=session, preview_id=preview_res.preview_id)

        print(
            json.dumps(
                {
                    "primary_model": settings.openrouter_model,
                    "query": QUERY,
                    "used_temp_refunds_db": True,
                    "preview_result": asdict(preview_res),
                    "confirm_result": asdict(confirm_res) if confirm_res else None,
                    "total_model_calls_this_run": preview_res.model_calls + (confirm_res.model_calls if confirm_res else 0),
                },
                indent=2,
                default=str,
            )
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
