"""Run ONLY the order query live once and print raw trace (thought vs. text), no secrets."""

from __future__ import annotations

import asyncio
import json
from dataclasses import asdict
from pathlib import Path

from support_system.agents.workflow import SupportWorkflow
from support_system.auth import login_customer
from support_system.config import load_settings

DEMO_MULTI_ORDER_UID = "c8460e4251689ba205045f3ea17884a1"
QUERY = "Check the status of my recent orders."


async def main() -> int:
    settings = load_settings()
    session = login_customer(Path(settings.database_path), DEMO_MULTI_ORDER_UID)
    workflow = SupportWorkflow(settings=settings)
    res = await workflow.handle_message(session=session, user_message=QUERY)
    print(
        json.dumps(
            {
                "primary_model": settings.openrouter_model,
                "fallback_model": settings.openrouter_fallback_model,
                "query": QUERY,
                **asdict(res),
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
