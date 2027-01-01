"""Conversation memory, refund status, appeal linking and staff tickets (zero LLM calls)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from starlette.testclient import TestClient

from support_system.a2a_escalation.client import EscalationResult
from support_system.a2a_escalation.server import create_a2a_app
from support_system.a2a_escalation.tickets_db import (
    close_ticket,
    create_ticket_idempotent,
    init_tickets_db,
    list_tickets,
)
from support_system.agents.workflow import SupportWorkflow, format_transcript
from support_system.auth import CustomerSession
from support_system.config import load_settings
from support_system.db.refunds_db import init_refunds_db
from support_system.eval.harness import seed_temp_refunds_db
from support_system.rag.policy_retriever import KeywordRetriever, PolicyChunk


def _settings() -> Any:
    return load_settings({"OPENROUTER_API_KEY": "sk-or-v1-mock"}, env_file=None)


class _Esc:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def escalate(self, **kwargs: Any) -> EscalationResult:
        self.calls.append(kwargs)
        return EscalationResult(ok=True, ticket_id="TKT-1", status="open")


def _route(intent: str) -> str:
    return f'{{"intent": "{intent}", "confidence": 0.99, "reason": "t"}}'


def _session() -> CustomerSession:
    return CustomerSession(customer_unique_id="uid_alice", customer_ids=("c1",))


def _rejected(refund_id: str, order_id: str, uid: str = "uid_alice") -> dict[str, Any]:
    return {
        "refund_id": refund_id,
        "order_id": order_id,
        "order_item_id": 1,
        "customer_unique_id": uid,
        "requested_amount_brl": 10.0,
        "requested_amount_inr": 160.0,
        "status": "rejected",
        "approval_type": "human",
        "rejection_reason": "Photo did not show damage",
    }


def _workflow(tmp_path: Path, runner: Any, rows: tuple = ()) -> tuple[SupportWorkflow, _Esc]:
    db = tmp_path / "refunds.sqlite"
    seed_temp_refunds_db(db, rows)
    esc = _Esc()
    wf = SupportWorkflow(
        settings=_settings(),
        refunds_db_path=db,
        escalation_client=esc,
        agent_runner=runner,
        model_factory=lambda *_: "mock-model",
        retriever=KeywordRetriever(
            [PolicyChunk("r.md", "Returns", "Window", "Return window is 30 days.")], min_score=0.2
        ),
    )
    return wf, esc


def test_history_reaches_router_and_refund_extractor(tmp_path: Path) -> None:
    prompts: dict[str, str] = {}

    def runner(agent: Any, prompt: str) -> str:
        prompts[agent.name] = prompt
        if agent.name == "router_agent":
            return _route("refund")
        return '{"order_id": null, "order_item_id": null, "is_damaged": false, "claim_freight": false, "reason": ""}'

    wf, _ = _workflow(tmp_path, runner)
    history = [{"role": "user", "text": "Refund order abc123"}, {"role": "assistant", "text": "Which item?"}]
    asyncio.run(wf.handle_message(session=_session(), user_message="item 1", history=history))
    for name in ("router_agent", "refund_param_agent"):
        assert "Refund order abc123" in prompts[name]
        assert "item 1" in prompts[name]


def test_transcript_is_bounded() -> None:
    history = [{"role": "user", "text": f"turn {i} " + "x" * 900} for i in range(20)]
    out = format_transcript(history)
    assert len(out) <= 4000
    assert "turn 19" in out and "turn 0 " not in out


def test_refund_status_uses_only_own_rows_and_one_model_call(tmp_path: Path) -> None:
    rows = (_rejected("ref_a", "order_alice"), _rejected("ref_b", "order_bobby", "uid_bob"))
    wf, esc = _workflow(tmp_path, lambda a, p: _route("refund_status"), rows)
    res = asyncio.run(wf.handle_message(session=_session(), user_message="where is my refund?"))
    assert res.model_calls == 1
    assert "order_al" in res.answer and "order_bo" not in res.answer
    assert "Photo did not show damage" in res.answer
    assert esc.calls == []


def test_chat_appeal_links_the_named_rejected_refund(tmp_path: Path) -> None:
    rows = (_rejected("ref_a", "order_one"), _rejected("ref_b", "order_two"))
    wf, esc = _workflow(tmp_path, lambda a, p: _route("appeal"), rows)
    asyncio.run(wf.handle_message(session=_session(), user_message="appeal order_two please"))
    assert esc.calls[0]["refund_id"] == "ref_b"
    assert esc.calls[0]["order_id"] == "order_two"
    assert "appeal order_two" in esc.calls[0]["transcript"]


def test_ambiguous_appeal_links_nothing(tmp_path: Path) -> None:
    rows = (_rejected("ref_a", "order_one"), _rejected("ref_b", "order_two"))
    wf, esc = _workflow(tmp_path, lambda a, p: _route("appeal"), rows)
    asyncio.run(wf.handle_message(session=_session(), user_message="I want to appeal"))
    assert esc.calls[0]["refund_id"] is None


def test_redraft_failure_still_creates_a_ticket(tmp_path: Path) -> None:
    drafts = {"n": 0}

    def runner(agent: Any, prompt: str) -> str:
        if agent.name == "router_agent":
            return _route("policy")
        if agent.name == "reviewer_agent":
            return '{"approved": false, "issues": ["x"], "feedback": "fix"}'
        drafts["n"] += 1
        if drafts["n"] > 1:
            raise RuntimeError("model down")
        return "Returns are allowed within 30 days."

    wf, esc = _workflow(tmp_path, runner)
    res = asyncio.run(wf.handle_message(session=_session(), user_message="What is the return window?"))
    assert res.escalated and res.ticket_id == "TKT-1"
    assert esc.calls[0]["trigger_code"] == "ESC-08_redraft_error"


def test_ticket_queue_close_once(tmp_path: Path) -> None:
    db = tmp_path / "tickets.sqlite"
    init_tickets_db(db)
    ticket = create_ticket_idempotent(
        db_path=db, idempotency_key="k", customer_unique_id="u", trigger_code="ESC-01",
        summary="s", transcript="Customer: help",
    )
    assert list_tickets(db)[0]["transcript"] == "Customer: help"
    kwargs = {"ticket_id": ticket.ticket_id, "closed_by": "a", "resolution_note": "done"}
    assert close_ticket(db, **kwargs) is True
    assert close_ticket(db, **kwargs) is False
    assert list_tickets(db) == []
    assert list_tickets(db, status="closed")[0]["resolution_note"] == "done"


def test_ticket_api_requires_bearer_token(tmp_path: Path) -> None:
    app = create_a2a_app(
        settings=_settings(),
        tickets_db_path=tmp_path / "tickets.sqlite",
        refunds_db_path=init_refunds_db(tmp_path / "refunds.sqlite"),
        s2s_token="secret",
    )
    client = TestClient(app)
    assert client.get("/tickets").status_code == 401
    assert client.post("/tickets/x/close", json={}).status_code == 401
    ok = {"Authorization": "Bearer secret"}
    assert client.get("/tickets", headers=ok).json() == {"tickets": []}
    body = {"closed_by": "a", "resolution_note": "n"}
    assert client.post("/tickets/nope/close", json=body, headers=ok).status_code == 409
