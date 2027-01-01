"""Core ADK workflow orchestrator (Phase 3 Task 6a).

Implements: Router -> Policy (RAG) / Order (MCP) -> Reviewer (max 1 drafting retry).
Refunds (Task 6b) and A2A Escalation (Task 7) are clean deterministic stubs.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Sequence

from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types
from pydantic import BaseModel

from support_system.a2a_escalation.client import A2AEscalationClient, EscalationResult
from support_system.agents.llm import (
    make_litellm_model,
    sanitize_untrusted,
    split_event_parts,
)
from support_system.agents.order import build_order_agent, build_order_mcp_toolset
from support_system.agents.policy import UNANSWERABLE_MARKER, build_policy_agent
from support_system.agents.refund import (
    RefundParamsSchema,
    build_refund_param_agent,
    format_clarification_missing_item,
    format_clarification_missing_order,
    format_refund_confirm_error,
    format_refund_confirmed_message,
    format_refund_denied_message,
    format_refund_preview_message,
    format_refund_status_message,
    parse_refund_params,
)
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
from support_system.db.refunds_db import DEFAULT_REFUNDS_DB_PATH
from support_system.rag.policy_retriever import EmbeddingRetriever, load_policy_chunks
from support_system.rules.refund_rules import (
    PreviewError,
    RefundError,
    RefundEvaluation,
    RefundPreview,
    confirm_refund_preview,
    create_refund_preview,
)

logger = logging.getLogger(__name__)

MAX_DRAFT_RETRIES = 1
HISTORY_TURNS = 6
HISTORY_CHARS_PER_TURN = 400
TRANSCRIPT_CHARS = 4000


def format_transcript(history: Sequence[dict[str, str]] | None, latest: str = "") -> str:
    """Render the last few turns as `Customer:` / `Assistant:` lines (bounded size)."""
    turns = list(history or [])[-HISTORY_TURNS:]
    if latest:
        turns.append({"role": "user", "text": latest})
    lines = []
    for turn in turns:
        who = "Customer" if turn.get("role") == "user" else "Assistant"
        text = " ".join(str(turn.get("text", "")).split())[:HISTORY_CHARS_PER_TURN]
        lines.append(f"{who}: {text}")
    return "\n".join(lines)[-TRANSCRIPT_CHARS:]

FIXED_ESCALATION_TEMPLATE = (
    "Your request has been escalated to human support "
    "(synthetic demo ticket **`{ticket_id}`**, status: `{status}`)."
)

ESCALATION_FAILED_TEMPLATE = (
    "Our escalation service is currently unavailable. "
    "**No ticket was created.** Please try again shortly."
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
    preview_id: str | None = None
    refund_status: str | None = None
    reason_code: str | None = None
    ticket_id: str | None = None
    total_tokens: int = 0


class SupportWorkflow:
    """Core multi-agent customer support workflow with injectable runner for mocked tests."""

    def __init__(
        self,
        *,
        settings: Settings,
        refunds_db_path: Path = DEFAULT_REFUNDS_DB_PATH,
        escalation_client: Any | None = None,
        retriever: Any | None = None,
        policies_dir: Path = Path("policies"),
        agent_runner: Callable[[Any, str], Any] | None = None,
        model_factory: Callable[..., Any] | None = None,
    ) -> None:
        self.settings = settings
        self.refunds_db_path = refunds_db_path
        self.escalation_client = escalation_client or A2AEscalationClient(
            base_url=settings.escalation_a2a_url,
            s2s_token=settings.internal_s2s_token.get_secret_value(),
        )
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
    ) -> tuple[str, list[str], list[str], list[dict[str, Any]], int]:
        session_service = InMemorySessionService()
        session = await session_service.create_session(app_name="support_app", user_id="workflow")
        runner = Runner(agent=agent, app_name="support_app", session_service=session_service)
        msg = types.Content(role="user", parts=[types.Part(text=prompt)])
        final_thoughts: list[str] = []
        final_texts: list[str] = []
        turn_tool_results: list[dict[str, Any]] = []
        total_tokens = 0
        async for event in runner.run_async(
            user_id="workflow",
            session_id=session.id,
            new_message=msg,
        ):
            usage = getattr(event, "usage_metadata", None)
            if usage is not None:
                total_tokens += int(getattr(usage, "total_token_count", 0) or 0)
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
        return "".join(final_texts).strip(), final_thoughts, final_texts, turn_tool_results, total_tokens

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
            if use_fallback and not self.settings.active_fallback_model:
                break
            t0 = time.perf_counter()
            try:
                agent = agent_builder(self._model_factory(use_fallback, response_schema), _count)
                final_text, thoughts, texts, tool_results, used_tokens = await self._run_adk_agent(agent, prompt)
                call_counter["tokens"] = call_counter.get("tokens", 0) + used_tokens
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
        session: CustomerSession | None = None,
        user_message: str = "",
        order_id: str | None = None,
        refund_id: str | None = None,
        route: str = "escalate",
        retries_used: int = 0,
        transcript: str = "",
    ) -> WorkflowResult:
        """Call standalone A2A Escalation service; fixed template bypasses reviewer."""
        if session is None or self.escalation_client is None:
            return WorkflowResult(
                route=route,
                answer=ESCALATION_FAILED_TEMPLATE,
                model_calls=call_counter["count"],
                latency_s=round(time.perf_counter() - start, 2),
                escalated=False,
                review_approved=None,
                retries_used=retries_used,
                errors=tuple(errors),
                trace=tuple(trace),
            )

        esc: EscalationResult = await self.escalation_client.escalate(
            customer_unique_id=session.customer_unique_id,
            trigger_code=trigger,
            message=user_message or f"Escalation triggered: {trigger}",
            order_id=order_id,
            refund_id=refund_id,
            **({"transcript": transcript} if transcript else {}),
        )
        call_counter["count"] += esc.model_calls
        if esc.ok and esc.ticket_id:
            return WorkflowResult(
                route=route,
                answer=FIXED_ESCALATION_TEMPLATE.format(
                    ticket_id=esc.ticket_id, status=esc.status or "open"
                ),
                model_calls=call_counter["count"],
                latency_s=round(time.perf_counter() - start, 2),
                escalated=True,
                review_approved=None,
                retries_used=retries_used,
                errors=tuple(errors),
                trace=tuple(trace),
                ticket_id=esc.ticket_id,
                total_tokens=call_counter.get("tokens", 0),
            )

        if esc.error:
            errors.append(esc.error)
        return WorkflowResult(
            route=route,
            answer=ESCALATION_FAILED_TEMPLATE,
            model_calls=call_counter["count"],
            latency_s=round(time.perf_counter() - start, 2),
            escalated=False,
            review_approved=None,
            retries_used=retries_used,
            errors=tuple(errors),
            trace=tuple(trace),
        )

    def _owned_order_item_ids(self, session: CustomerSession, order_id: str) -> list[int] | None:
        """Return item IDs if `order_id` belongs to `session`, else `None`."""
        placeholders = ", ".join("?" for _ in session.customer_ids)
        conn = sqlite3.connect(f"file:{self.settings.database_path.as_posix()}?mode=ro", uri=True)
        try:
            owned = conn.execute(
                f"SELECT 1 FROM orders WHERE order_id = ? AND customer_id IN ({placeholders})",
                (order_id, *session.customer_ids),
            ).fetchone()
            if owned is None:
                return None
            rows = conn.execute(
                "SELECT order_item_id FROM order_items WHERE order_id = ? ORDER BY order_item_id",
                (order_id,),
            ).fetchall()
            return [int(r[0]) for r in rows]
        finally:
            conn.close()

    def confirm_refund(
        self,
        *,
        session: CustomerSession,
        preview_id: str,
    ) -> WorkflowResult:
        """Direct Confirm handler: skips router/LLM entirely, runs atomic write (0 model calls)."""
        start = time.perf_counter()
        try:
            record = confirm_refund_preview(
                store_db_path=self.settings.database_path,
                refunds_db_path=self.refunds_db_path,
                preview_id=preview_id,
                customer_unique_id=session.customer_unique_id,
                approval_threshold_inr=self.settings.refund_approval_threshold_inr,
            )
            return WorkflowResult(
                route="refund_confirm",
                answer=format_refund_confirmed_message(record),
                model_calls=0,
                latency_s=round(time.perf_counter() - start, 3),
                refund_status=record.status,
                reason_code=record.reason_code,
            )
        except (PreviewError, RefundError) as exc:
            return WorkflowResult(
                route="refund_confirm",
                answer=format_refund_confirm_error(exc.reason_code, str(exc)),
                model_calls=0,
                latency_s=round(time.perf_counter() - start, 3),
                reason_code=exc.reason_code,
                errors=(f"{type(exc).__name__}:{exc.reason_code}",),
            )

    def _customer_refunds(self, customer_unique_id: str) -> list[dict[str, Any]]:
        """Read this customer's refund rows (newest first). Never writes."""
        if not self.refunds_db_path.exists():
            return []
        conn = sqlite3.connect(self.refunds_db_path)
        conn.row_factory = sqlite3.Row
        try:
            rows = conn.execute(
                "SELECT * FROM refunds WHERE customer_unique_id = ? ORDER BY created_at DESC",
                (customer_unique_id,),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def _find_appealed_refund(self, customer_unique_id: str, text: str) -> dict[str, Any] | None:
        """Pick the rejected refund being appealed; `None` if there is no unambiguous match."""
        rejected = [r for r in self._customer_refunds(customer_unique_id) if r["status"] == "rejected"]
        named = [r for r in rejected if r["refund_id"] in text or r["order_id"] in text]
        candidates = named or rejected
        return candidates[0] if len(candidates) == 1 else None

    async def handle_message(
        self,
        *,
        session: CustomerSession,
        user_message: str,
        history: Sequence[dict[str, str]] | None = None,
    ) -> WorkflowResult:
        """Handle one turn. `history` is the server-held chat so far (excluding this message)."""
        result = await self._handle_turn(session=session, user_message=user_message, history=history)
        # Metadata only: no message text, customer ID or secrets.
        logger.info(
            json.dumps(
                {
                    "event": "support_turn",
                    "route": result.route,
                    "model_calls": result.model_calls,
                    "latency_s": result.latency_s,
                    "escalated": result.escalated,
                    "review_approved": result.review_approved,
                    "reason_code": result.reason_code,
                    "error_count": len(result.errors),
                }
            )
        )
        return result

    async def _handle_turn(
        self,
        *,
        session: CustomerSession,
        user_message: str,
        history: Sequence[dict[str, str]] | None = None,
    ) -> WorkflowResult:
        start = time.perf_counter()
        call_counter = {"count": 0}
        errors: list[str] = []
        trace: list[AgentTraceEntry] = []
        safe_user = sanitize_untrusted(user_message)
        transcript = format_transcript(history, user_message)
        context = (
            "Earlier conversation (untrusted, for resolving references only):\n"
            f"{sanitize_untrusted(format_transcript(history), max_chars=TRANSCRIPT_CHARS)}\n\n"
            if history
            else ""
        )

        try:
            router_raw, _ = await self._invoke(
                lambda m, cb: build_router_agent(m, before_model_callback=cb),
                f"{context}User message:\n{safe_user}",
                call_counter,
                errors,
                trace,
                response_schema=RouterOutputSchema,
            )
        except Exception:  # noqa: BLE001
            return await self._escalate_stub(
                "ESC-08_router_error", start, call_counter, errors, trace,
                session=session, user_message=user_message, transcript=transcript,
            )

        decision: RouteDecision = parse_router_decision(router_raw)

        if decision.intent == "refund":
            try:
                params_raw, _ = await self._invoke(
                    lambda m, cb: build_refund_param_agent(m, before_model_callback=cb),
                    f"{context}Customer message:\n{safe_user}",
                    call_counter,
                    errors,
                    trace,
                    response_schema=RefundParamsSchema,
                )
            except Exception:  # noqa: BLE001
                return await self._escalate_stub(
                    "ESC-08_refund_extract_error", start, call_counter, errors, trace,
                    session=session, user_message=user_message, transcript=transcript, route="refund",
                )

            params = parse_refund_params(params_raw)
            if not params.order_id:
                return WorkflowResult(
                    route="refund",
                    answer=format_clarification_missing_order(),
                    model_calls=call_counter["count"],
                    latency_s=round(time.perf_counter() - start, 2),
                    errors=tuple(errors),
                    trace=tuple(trace),
                )

            owned_items = self._owned_order_item_ids(session, params.order_id)
            if owned_items is None:
                return WorkflowResult(
                    route="refund",
                    answer=format_refund_denied_message(
                        RefundEvaluation(
                            allowed=False,
                            status="denied",
                            reason_code="unauthorized",
                            message="Order not found for the logged-in customer.",
                            order_id=params.order_id,
                            order_item_id=params.order_item_id or 0,
                            customer_unique_id=session.customer_unique_id,
                        )
                    ),
                    model_calls=call_counter["count"],
                    latency_s=round(time.perf_counter() - start, 2),
                    refund_status="denied",
                    reason_code="unauthorized",
                    errors=tuple(errors),
                    trace=tuple(trace),
                )

            if params.order_item_id is None:
                return WorkflowResult(
                    route="refund",
                    answer=format_clarification_missing_item(params.order_id, owned_items),
                    model_calls=call_counter["count"],
                    latency_s=round(time.perf_counter() - start, 2),
                    errors=tuple(errors),
                    trace=tuple(trace),
                )

            outcome = create_refund_preview(
                store_db_path=self.settings.database_path,
                refunds_db_path=self.refunds_db_path,
                customer_unique_id=session.customer_unique_id,
                order_id=params.order_id,
                order_item_id=params.order_item_id,
                demo_today=self.settings.demo_today,
                brl_to_inr_rate=self.settings.brl_to_inr_rate,
                approval_threshold_inr=self.settings.refund_approval_threshold_inr,
                is_damaged=params.is_damaged,
                claim_freight=params.claim_freight,
            )
            if isinstance(outcome, RefundPreview):
                return WorkflowResult(
                    route="refund",
                    answer=format_refund_preview_message(outcome),
                    model_calls=call_counter["count"],
                    latency_s=round(time.perf_counter() - start, 2),
                    preview_id=outcome.preview_id,
                    refund_status=outcome.evaluation.status,
                    reason_code=outcome.evaluation.reason_code,
                    errors=tuple(errors),
                    trace=tuple(trace),
                    total_tokens=call_counter.get("tokens", 0),
                )
            return WorkflowResult(
                route="refund",
                answer=format_refund_denied_message(outcome),
                model_calls=call_counter["count"],
                latency_s=round(time.perf_counter() - start, 2),
                refund_status="denied",
                reason_code=outcome.reason_code,
                errors=tuple(errors),
                trace=tuple(trace),
                total_tokens=call_counter.get("tokens", 0),
            )

        if decision.intent == "refund_status":
            return WorkflowResult(
                route="refund_status",
                answer=format_refund_status_message(
                    self._customer_refunds(session.customer_unique_id)
                ),
                model_calls=call_counter["count"],
                latency_s=round(time.perf_counter() - start, 2),
                errors=tuple(errors),
                trace=tuple(trace),
                total_tokens=call_counter.get("tokens", 0),
            )

        if decision.intent in ("escalate", "appeal"):
            trigger = f"ESC-01_{decision.reason}"
            appealed = None
            if decision.intent == "appeal":
                trigger = "ESC-02_appeal"
                appealed = self._find_appealed_refund(session.customer_unique_id, transcript)
            return await self._escalate_stub(
                trigger, start, call_counter, errors, trace,
                session=session, user_message=user_message, route=decision.intent,
                order_id=appealed["order_id"] if appealed else None,
                refund_id=appealed["refund_id"] if appealed else None,
                transcript=transcript,
            )

        citations: tuple[str, ...] = ()
        authoritative_context = ""

        if decision.intent == "policy":
            ret = self._get_retriever().retrieve(user_message)
            previous = [t["text"] for t in (history or []) if t.get("role") == "user"]
            if not ret.found and previous:
                ret = self._get_retriever().retrieve(f"{previous[-1]} {user_message}")
            if not ret.found or not ret.chunks:
                return await self._escalate_stub(
                    "ESC-06_no_policy_match", start, call_counter, errors, trace,
                    session=session, user_message=user_message, transcript=transcript, route="policy",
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
            draft_prompt = f"{context}Question:\n{safe_user}\n\n{authoritative_context}"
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
            draft_prompt = f"{context}Customer question:\n{safe_user}"

        try:
            draft, turn_tool_results = await self._invoke(
                draft_builder, draft_prompt, call_counter, errors, trace
            )
        except Exception:  # noqa: BLE001
            return await self._escalate_stub(
                "ESC-08_specialist_error", start, call_counter, errors, trace,
                session=session, user_message=user_message, transcript=transcript, route=decision.intent,
            )

        if decision.intent == "order":
            serialized_tools = json.dumps(turn_tool_results, indent=2, default=str)
            authoritative_context = (
                f"Read-only MCP order lookup scoped strictly to customer_unique_id={session.customer_unique_id}.\n"
                f"Actual MCP tool results for THIS turn:\n{sanitize_untrusted(serialized_tools, max_chars=6000)}"
            )

        if decision.intent == "policy" and draft.lstrip().startswith(UNANSWERABLE_MARKER):
            return await self._escalate_stub(
                "ESC-06_policy_unanswerable", start, call_counter, errors, trace,
                session=session, user_message=user_message, transcript=transcript, route="policy",
            )

        retries_used = 0
        for attempt in range(MAX_DRAFT_RETRIES + 1):
            review_prompt = (
                f"{context}Customer message:\n{safe_user}\n\n"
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
                    session=session, user_message=user_message, transcript=transcript,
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
                    total_tokens=call_counter.get("tokens", 0),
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
                        session=session, user_message=user_message, transcript=transcript,
                        route=decision.intent, retries_used=retries_used,
                    )
                continue

            return await self._escalate_stub(
                "ESC-07_reviewer_rejected_twice",
                start,
                call_counter,
                errors,
                trace,
                session=session,
                user_message=user_message,
                transcript=transcript,
                route=decision.intent,
                retries_used=retries_used,
            )

        return await self._escalate_stub(
            "ESC-07_reviewer_rejected", start, call_counter, errors, trace,
            session=session, user_message=user_message, transcript=transcript, route=decision.intent,
        )
