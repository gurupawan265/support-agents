"""Real A2A client using ADK's `RemoteA2aAgent` (with `a2a-sdk==1.4.1`)."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass

import httpx
from google.adk.agents.remote_a2a_agent import (
    AGENT_CARD_WELL_KNOWN_PATH,
    RemoteA2aAgent,
)
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types


@dataclass(frozen=True)
class EscalationResult:
    ok: bool
    ticket_id: str | None = None
    status: str | None = None
    duplicate: bool = False
    summary: str | None = None
    summary_source: str | None = None
    model_calls: int = 0
    customer_message: str = ""
    a2a_method: str = "RemoteA2aAgent -> A2A message/send"
    error_code: str | None = None
    error: str | None = None


def new_idempotency_key() -> str:
    """Generate a unique per-escalation request key so genuine later complaints are distinct."""
    return f"esc_{uuid.uuid4().hex}"


class A2AEscalationClient:
    """Calls the standalone A2A Escalation service via ADK `RemoteA2aAgent`."""

    def __init__(
        self,
        *,
        base_url: str,
        s2s_token: str,
        timeout_s: float = 30.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.s2s_token = s2s_token
        self.timeout_s = timeout_s

    async def escalate(
        self,
        *,
        customer_unique_id: str,
        trigger_code: str,
        message: str,
        order_id: str | None = None,
        refund_id: str | None = None,
        idempotency_key: str | None = None,
        transcript: str | None = None,
    ) -> EscalationResult:
        # Caller may supply a fixed `idempotency_key` when retrying the same request;
        # new complaints get a fresh key so they are never swallowed as duplicates.
        key = idempotency_key or new_idempotency_key()
        payload = {
            "customer_unique_id": customer_unique_id,
            "trigger_code": trigger_code,
            "message": message[:2000],
            "idempotency_key": key,
            "order_id": order_id,
            "refund_id": refund_id,
            "transcript": transcript[-4000:] if transcript else None,
        }
        headers = {"Authorization": f"Bearer {self.s2s_token}"}
        agent_card_url = f"{self.base_url}{AGENT_CARD_WELL_KNOWN_PATH}"

        try:
            async with httpx.AsyncClient(headers=headers, timeout=self.timeout_s) as httpx_client:
                remote = RemoteA2aAgent(
                    name="escalation_agent",
                    agent_card=agent_card_url,
                    httpx_client=httpx_client,
                    timeout=self.timeout_s,
                )
                session_service = InMemorySessionService()
                session = await session_service.create_session(
                    app_name="a2a_client_app", user_id=customer_unique_id
                )
                runner = Runner(
                    agent=remote,
                    app_name="a2a_client_app",
                    session_service=session_service,
                )
                msg = types.Content(
                    role="user",
                    parts=[types.Part(text=json.dumps(payload))],
                )
                raw_reply = ""
                async for event in runner.run_async(
                    user_id=customer_unique_id,
                    session_id=session.id,
                    new_message=msg,
                ):
                    if event.is_final_response() and event.content and event.content.parts:
                        raw_reply = "".join(p.text or "" for p in event.content.parts).strip()

            data = json.loads(raw_reply)
            if not data.get("ok"):
                return EscalationResult(
                    ok=False,
                    error_code=data.get("error_code"),
                    error=data.get("error", "Escalation rejected."),
                    customer_message=(
                        "We could not create an escalation ticket for that request. "
                        "**No ticket was created.**"
                    ),
                )
            return EscalationResult(
                ok=True,
                ticket_id=data.get("ticket_id"),
                status=data.get("status", "open"),
                duplicate=bool(data.get("duplicate", False)),
                summary=data.get("summary"),
                summary_source=data.get("summary_source"),
                model_calls=int(data.get("model_calls", 0)),
                customer_message=data.get("customer_message", ""),
            )
        except Exception as exc:  # noqa: BLE001 — surface clear service-down message
            return EscalationResult(
                ok=False,
                error=f"{type(exc).__name__}: {exc}",
                customer_message=(
                    "Our escalation service is currently unavailable. "
                    "**No ticket was created.** Please try again shortly."
                ),
            )
