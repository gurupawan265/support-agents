"""Run exactly 3 live queries through the core ADK workflow (Phase 3 Task 6a).

1. One policy query
2. One order query (real read-only stdio MCP server)
3. One query the policies do not answer
Never prints or logs OPENROUTER_API_KEY.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import asdict
from pathlib import Path

from support_system.agents.workflow import SupportWorkflow
from support_system.auth import login_customer
from support_system.config import load_settings

DEMO_MULTI_ORDER_UID = "c8460e4251689ba205045f3ea17884a1"

QUERIES = [
    ("policy_answerable", "What is the return window for delivered orders, and which categories are excluded?"),
    ("order_lookup", "Check the status of my recent orders."),
    ("policy_unanswerable", "How many days does a bank refund take to appear on my credit card?"),
]


async def main() -> int:
    settings = load_settings()
    session = login_customer(Path(settings.database_path), DEMO_MULTI_ORDER_UID)
    workflow = SupportWorkflow(settings=settings)

    results = []
    total_calls = 0
    for label, q in QUERIES:
        res = await workflow.handle_message(session=session, user_message=q)
        total_calls += res.model_calls
        results.append({"label": label, "query": q, **asdict(res)})

    print(
        json.dumps(
            {
                "primary_model": settings.openrouter_model,
                "fallback_model": settings.openrouter_fallback_model,
                "total_model_calls": total_calls,
                "results": results,
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
