"""Phase 3 task 1 smoke test: one ADK LlmAgent using LiteLlm + one dummy tool.

Runs a single prompt against the pinned OpenRouter `:free` model and prints
the real result plus the exact count of LiteLLM/OpenRouter API requests made.
Never prints or logs OPENROUTER_API_KEY.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from typing import Any

from google.adk.agents import LlmAgent
from google.adk.models.lite_llm import LiteLlm
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from support_system.config import load_settings


def ping_order_status(order_id: str) -> dict[str, str]:
    """Dummy read-only tool returning a fictional order status for smoke testing."""
    return {"order_id": order_id, "status": "delivered", "source": "dummy_smoke_tool"}


async def main() -> int:
    settings = load_settings()
    os.environ["OPENROUTER_API_KEY"] = settings.openrouter_api_key.get_secret_value()

    model_call_count = 0
    tool_calls_seen: list[str] = []

    def count_before_model(callback_context: Any, llm_request: Any) -> None:
        nonlocal model_call_count
        model_call_count += 1
        return None

    agent = LlmAgent(
        name="smoke_agent",
        model=LiteLlm(model=settings.openrouter_model),
        instruction=(
            "You are a smoke-test assistant. Always call `ping_order_status` "
            "for the given order ID, then reply concisely with the status."
        ),
        tools=[ping_order_status],
        before_model_callback=count_before_model,
    )

    session_service = InMemorySessionService()
    session = await session_service.create_session(
        app_name="smoke_app",
        user_id="smoke_user",
    )
    runner = Runner(
        agent=agent,
        app_name="smoke_app",
        session_service=session_service,
    )

    user_message = types.Content(
        role="user",
        parts=[types.Part(text="Check the status of order abc123456789.")],
    )

    start = time.perf_counter()
    final_text = ""
    async for event in runner.run_async(
        user_id="smoke_user",
        session_id=session.id,
        new_message=user_message,
    ):
        for fn_call in event.get_function_calls() or []:
            tool_calls_seen.append(fn_call.name)
        if event.is_final_response() and event.content and event.content.parts:
            final_text = "".join(p.text or "" for p in event.content.parts)

    latency_s = round(time.perf_counter() - start, 2)
    print(
        json.dumps(
            {
                "model": settings.openrouter_model,
                "api_requests_used": model_call_count,
                "tool_calls_seen": tool_calls_seen,
                "latency_s": latency_s,
                "final_response": final_text.strip(),
            },
            indent=2,
        )
    )
    return 0 if "ping_order_status" in tool_calls_seen else 2


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
