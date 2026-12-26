"""Core ADK workflow orchestrator (Phase 3 Task 6a).

Implements: Router -> Policy (RAG) / Order (MCP) -> Reviewer (max 1 drafting retry).
Refunds (Task 6b) and A2A Escalation (Task 7) are clean deterministic stubs.
"""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types
from pydantic import BaseModel

from support_system.agents.llm import (
    make_litellm_model,
    sanitize_untrusted,
    split_event_parts,
)
from support_system.agents.order import build_order_agent, build_order_mcp_toolset
from support_system.agents.policy import UNANSWERABLE_MARKER, build_policy_agent
from support_system.agents.reviewer import (
    ReviewerOutputSchema,
    build_reviewer_agent,
    parse_review_decision,
)
from support_system.agents.router import (
    RouteDecision,
    RouterOutputSchema,
    build_router_agent,
    parse_router_decision,
)
from support_system.auth import CustomerSession
from support_system.config import Settings
from support_system.rag.policy_retriever import EmbeddingRetriever, load_policy_chunks

MAX_DRAFT_RETRIES = 1

FIXED_ESCALATION_TEMPLATE = (
    "I can't answer or resolve this directly with our automated tools. "
    "I've prepared this request for human escalation (A2A Escalation service — "
    "Task 7 stub; trigger: {trigger})."
)

REFUND_STUB_MESSAGE = (
    "Refund workflow requests will be handled here in Phase 3 Task 6b "
    "(deterministic preview + customer confirmation + atomic write)."
)


@dataclass(frozen=True)
class AgentTraceEntry:
    """Non-secret diagnostic record separating `thought` vs. `text` parts + call latency."""

    agent: str
    thought_parts: tuple[str, ...]
    text_parts: tuple[str, ...]
    latency_s: float = 0.0
    tool_results: tuple[dict[str, Any], ...] = ()


@dataclass(frozen=True)
class WorkflowResult:
    route: str
    answer: str
    model_calls: int
    latency_s: float
    citations: tuple[str, ...] = ()
    escalated: bool = False
    review_approved: bool | None = None
    retries_used: int = 0
    errors: tuple[str, ...] = field(default_factory=tuple)
    trace: tuple[AgentTraceEntry, ...] = field(default_factory=tuple)


class SupportWorkflow:
    """Core multi-agent customer support workflow with injectable runner for mocked tests."""

    def __init__(
        self,
        *,
        settings: Settings,
        retriever: Any | None = None,
        policies_dir: Path = Path("policies"),
        agent_runner: Callable[[Any, str], Any] | None = None,
        model_factory: Callable[..., Any] | None = None,
    ) -> None:
        self.settings = settings
        self.policies_dir = policies_dir
        self._retriever = retriever
        self._agent_runner = agent_runner
        self._model_factory = model_factory or (
            lambda use_fb, schema=None: make_litellm_model(
                settings,
                use_fallback=use_fb,
                response_schema=schema,
                disable_reasoning_output=True,
            )
        )

    def _get_retriever(self) -> Any:
        if self._retriever is None:
            chunks = load_policy_chunks(self.policies_dir)
            self._retriever = EmbeddingRetriever(chunks, min_score=0.62, top_k=5)
        return self._retriever

    async def _run_adk_agent(
        self, agent: Any, prompt: str
    ) -> tuple[str, list[str], list[str], list[dict[str, Any]]]:
        session_service = InMemorySessionService()
        session = await session_service.create_session(app_name="support_app", user_id="workflow")
        runner = Runner(agent=agent, app_name="support_app", session_service=session_service)
        msg = types.Content(role="user", parts=[types.Part(text=prompt)])
        final_thoughts: list[str] = []
        final_texts: list[str] = []
        turn_tool_results: list[dict[str, Any]] = []
        async for event in runner.run_async(
            user_id="workflow",
            session_id=session.id,
            new_message=msg,
        ):
            # Collect ONLY this turn's tool response payloads (for reviewer grounding).
            for fn_resp in event.get_function_responses() or []:
                resp_payload = getattr(fn_resp, "response", None)
                turn_tool_results.append(
                    {
                        "name": getattr(fn_resp, "name", "unknown_tool"),
                        "response": resp_payload,
                    }
                )
            if event.is_final_response():
                t_parts, x_parts = split_event_parts(event)
                final_thoughts.extend(t_parts)
                final_texts.extend(x_parts)
        return "".join(final_texts).strip(), final_thoughts, final_texts, turn_tool_results

    async def _invoke(
        self,
        agent_builder: Callable[[Any, Any], Any],
        prompt: str,
        call_counter: dict[str, int],
        errors: list[str],
        trace: list[AgentTraceEntry],
        *,
        response_schema: type[BaseModel] | None = None,
    ) -> tuple[str, list[dict[str, Any]]]:
        def _count(callback_context: Any, llm_request: Any) -> None:
            call_counter["count"] += 1
            return None

        if self._agent_runner is not None:
            t0 = time.perf_counter()
            agent = agent_builder(self._model_factory(False, response_schema), _count)
            call_counter["count"] += 1
            res = self._agent_runner(agent, prompt)
            raw = await res if asyncio.iscoroutine(res) else res
            call_lat = round(time.perf_counter() - t0, 3)
            tool_results: list[dict[str, Any]] = []
            if isinstance(raw, tuple) and len(raw) == 3:
                thoughts, texts, tool_results = list(raw[0]), list(raw[1]), list(raw[2])
                final_text = "".join(texts).strip()
            elif isinstance(raw, tuple) and len(raw) == 2:
                thoughts, texts = list(raw[0]), list(raw[1])
                final_text = "".join(texts).strip()
            else:
                thoughts, texts = [], [str(raw)]
                final_text = str(raw).strip()
            trace.append(
                AgentTraceEntry(
                    agent=agent.name,
                    thought_parts=tuple(thoughts),
                    text_parts=tuple(texts),
                    latency_s=call_lat,
                    tool_results=tuple(tool_results),
                )
            )
            return final_text, tool_results

        last_exc: Exception | None = None
        for use_fallback in (False, True):
            if use_fallback and not self.settings.openrouter_fallback_model:
                break
            t0 = time.perf_counter()
            try:
                agent = agent_builder(self._model_factory(use_fallback, response_schema), _count)
                final_text, thoughts, texts, tool_results = await self._run_adk_agent(agent, prompt)
                trace.append(
                    AgentTraceEntry(
                        agent=agent.name,
                        thought_parts=tuple(thoughts),
                        text_parts=tuple(texts),
                        latency_s=round(time.perf_counter() - t0, 3),
                        tool_results=tuple(tool_results),
                    )
                )
                return final_text, tool_results
            except Exception as exc:  # noqa: BLE001 — bounded retry with fallback
                last_exc = exc
                errors.append(f"{type(exc).__name__} (fallback={use_fallback}): {exc}")
        assert last_exc is not None
        raise last_exc

    async def _escalate_stub(
        self,
        trigger: str,
        start: float,
        call_counter: dict[str, int],
        errors: list[str],
        trace: list[AgentTraceEntry],
        *,
        route: str = "escalate",
        retries_used: int = 0,
    ) -> WorkflowResult:
        return WorkflowResult(
            route=route,
            answer=FIXED_ESCALATION_TEMPLATE.format(trigger=trigger),
            model_calls=call_counter["count"],
            latency_s=round(time.perf_counter() - start, 2),
            escalated=True,
            review_approved=None,
            retries_used=retries_used,
            errors=tuple(errors),
            trace=tuple(trace),
        )

    async def handle_message(
        self,
        *,
        session: CustomerSession,
        user_message: str,
    ) -> WorkflowResult:
        start = time.perf_counter()
        call_counter = {"count": 0}
        errors: list[str] = []
        trace: list[AgentTraceEntry] = []
        safe_user = sanitize_untrusted(user_message)

        try:
            router_raw, _ = await self._invoke(
                lambda m, cb: build_router_agent(m, before_model_callback=cb),
                f"User message:\n{safe_user}",
                call_counter,
                errors,
                trace,
                response_schema=RouterOutputSchema,
            )
        except Exception:  # noqa: BLE001
            return await self._escalate_stub(
                "ESC-08_router_error", start, call_counter, errors, trace
            )

        decision: RouteDecision = parse_router_decision(router_raw)

        if decision.intent == "refund":
            return WorkflowResult(
                route="refund",
                answer=REFUND_STUB_MESSAGE,
                model_calls=call_counter["count"],
                latency_s=round(time.perf_counter() - start, 2),
                errors=tuple(errors),
                trace=tuple(trace),
            )

        if decision.intent in ("escalate", "appeal"):
            trigger = (
                "ESC-02_appeal" if decision.intent == "appeal" else f"ESC-01_{decision.reason}"
            )
            return await self._escalate_stub(
                trigger, start, call_counter, errors, trace, route=decision.intent
            )

        citations: tuple[str, ...] = ()
        authoritative_context = ""

        if decision.intent == "policy":
            ret = self._get_retriever().retrieve(user_message)
            if not ret.found or not ret.chunks:
                return await self._escalate_stub(
                    "ESC-06_no_policy_match", start, call_counter, errors, trace, route="policy"
                )
            citations = tuple(rc.chunk.citation for rc in ret.chunks)
            formatted_chunks = "\n\n".join(
                f"[{rc.chunk.citation}]\n{sanitize_untrusted(rc.chunk.text)}"
                for rc in ret.chunks
            )
            authoritative_context = f"Retrieved synthetic policy excerpts:\n{formatted_chunks}"
            draft_builder: Callable[[Any, Any], Any] = (
                lambda m, cb: build_policy_agent(m, before_model_callback=cb)
            )
            draft_prompt = f"Question:\n{safe_user}\n\n{authoritative_context}"
        else:
            authoritative_context = (
                f"Read-only MCP order lookup scoped strictly to customer_unique_id={session.customer_unique_id}."
            )
            tools = (
                []
                if self._agent_runner is not None
                else [
                    build_order_mcp_toolset(
                        store_db_path=self.settings.database_path,
                        customer_unique_id=session.customer_unique_id,
                        brl_to_inr_rate=str(self.settings.brl_to_inr_rate),
                    )
                ]
            )
            draft_builder = lambda m, cb: build_order_agent(  # noqa: E731
                m, tools=tools, before_model_callback=cb
            )
            draft_prompt = f"Customer question:\n{safe_user}"

        try:
            draft, turn_tool_results = await self._invoke(
                draft_builder, draft_prompt, call_counter, errors, trace
            )
        except Exception:  # noqa: BLE001
            return await self._escalate_stub(
                "ESC-08_specialist_error", start, call_counter, errors, trace, route=decision.intent
            )

        if decision.intent == "order":
            serialized_tools = json.dumps(turn_tool_results, indent=2, default=str)
            authoritative_context = (
                f"Read-only MCP order lookup scoped strictly to customer_unique_id={session.customer_unique_id}.\n"
                f"Actual MCP tool results for THIS turn:\n{sanitize_untrusted(serialized_tools, max_chars=6000)}"
            )

        if decision.intent == "policy" and draft.lstrip().startswith(UNANSWERABLE_MARKER):
            return await self._escalate_stub(
                "ESC-06_policy_unanswerable", start, call_counter, errors, trace, route="policy"
            )

        retries_used = 0
        for attempt in range(MAX_DRAFT_RETRIES + 1):
            review_prompt = (
                f"Customer message:\n{safe_user}\n\n"
                f"Authoritative context:\n{authoritative_context}\n\n"
                f"Draft response:\n{sanitize_untrusted(draft)}"
            )
            try:
                review_raw, _ = await self._invoke(
                    lambda m, cb: build_reviewer_agent(m, before_model_callback=cb),
                    review_prompt,
                    call_counter,
                    errors,
                    trace,
                    response_schema=ReviewerOutputSchema,
                )
            except Exception:  # noqa: BLE001
                return await self._escalate_stub(
                    "ESC-08_reviewer_error", start, call_counter, errors, trace,
                    route=decision.intent, retries_used=retries_used,
                )

            review = parse_review_decision(review_raw)
            if review.approved:
                return WorkflowResult(
                    route=decision.intent,
                    answer=draft,
                    model_calls=call_counter["count"],
                    latency_s=round(time.perf_counter() - start, 2),
                    citations=citations,
                    review_approved=True,
                    retries_used=retries_used,
                    errors=tuple(errors),
                    trace=tuple(trace),
                )

            if attempt < MAX_DRAFT_RETRIES:
                retries_used += 1
                retry_prompt = (
                    f"{draft_prompt}\n\n"
                    f"Reviewer feedback (fix these issues in your draft): "
                    f"{review.feedback or ', '.join(review.issues)}"
                )
                try:
                    draft, retry_tool_results = await self._invoke(
                        draft_builder, retry_prompt, call_counter, errors, trace
                    )
                    if decision.intent == "order" and retry_tool_results:
                        serialized_tools = json.dumps(retry_tool_results, indent=2, default=str)
                        authoritative_context = (
                            f"Read-only MCP order lookup scoped strictly to customer_unique_id={session.customer_unique_id}.\n"
                            f"Actual MCP tool results for THIS turn:\n{sanitize_untrusted(serialized_tools, max_chars=6000)}"
                        )
                except Exception:  # noqa: BLE001
                    return await self._escalate_stub(
                        "ESC-08_redraft_error", start, call_counter, errors, trace,
                        route=decision.intent, retries_used=retries_used,
                    )
                continue

            return await self._escalate_stub(
                "ESC-07_reviewer_rejected_twice",
                start,
                call_counter,
                errors,
                trace,
                route=decision.intent,
                retries_used=retries_used,
            )

        return await self._escalate_stub(
            "ESC-07_reviewer_rejected", start, call_counter, errors, trace, route=decision.intent
        )
