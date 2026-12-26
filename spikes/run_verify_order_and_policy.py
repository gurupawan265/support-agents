"""Run order query live once; if it passes, run the answerable policy query once.

Prints exact answers, model call counts, latency per model call, and raw trace.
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
ORDER_QUERY = "Check the status of my recent orders."
POLICY_QUERY = "What is the return window for delivered orders, and which categories are excluded?"


async def main() -> int:
    settings = load_settings()
    session = login_customer(Path(settings.database_path), DEMO_MULTI_ORDER_UID)
    workflow = SupportWorkflow(settings=settings)

    order_res = await workflow.handle_message(session=session, user_message=ORDER_QUERY)
    output = {
        "primary_model": settings.openrouter_model,
        "fallback_model": settings.openrouter_fallback_model,
        "order_result": asdict(order_res),
        "policy_result": None,
        "requests_used_this_run": order_res.model_calls,
    }

    if order_res.review_approved and not order_res.escalated:
        policy_res = await workflow.handle_message(session=session, user_message=POLICY_QUERY)
        output["policy_result"] = asdict(policy_res)
        output["requests_used_this_run"] += policy_res.model_calls

    print(json.dumps(output, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
