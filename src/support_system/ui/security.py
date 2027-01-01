"""Server-side sessions, CSRF protection, password hashing, and mock-model helper for UI."""

from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass, field
from typing import Any

from support_system.auth import CustomerSession


def hash_password(password: str, *, salt: str | None = None) -> str:
    """Create a PBKDF2-SHA256 hash string (`pbkdf2_sha256$<salt>$<hex>`)."""
    use_salt = salt or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), use_salt.encode("utf-8"), 100_000)
    return f"pbkdf2_sha256${use_salt}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify plaintext password against `pbkdf2_sha256$<salt>$<hex>` in constant time."""
    if not password or not stored_hash:
        return False
    parts = stored_hash.split("$")
    if len(parts) != 3 or parts[0] != "pbkdf2_sha256":
        return False
    computed = hash_password(password, salt=parts[1])
    return hmac.compare_digest(computed, stored_hash)


def verify_csrf(expected: str | None, provided: str | None) -> bool:
    if not expected or not provided:
        return False
    return hmac.compare_digest(expected, provided)


@dataclass
class CustomerUIState:
    session: CustomerSession
    csrf_token: str = field(default_factory=lambda: secrets.token_urlsafe(24))
    chat_history: list[dict[str, Any]] = field(default_factory=list)
    active_preview_id: str | None = None
    last_preview_text: str | None = None
    last_preview_card: dict[str, Any] | None = None
    last_banner: str | None = None
    active_tab: str = "chat"
    next_turn_id: str = field(default_factory=lambda: secrets.token_urlsafe(12))
    processed_turn_ids: set[str] = field(default_factory=set)
    chat_turn_cache: dict[str, dict[str, Any]] = field(default_factory=dict)

    def consume_turn_id(self, turn_id: str | None) -> bool:
        """Return True the first time a `turn_id` is submitted, False on replay/double-submit."""
        if not turn_id:
            return True
        if turn_id in self.processed_turn_ids:
            return False
        self.processed_turn_ids.add(turn_id)
        if turn_id == self.next_turn_id:
            self.next_turn_id = secrets.token_urlsafe(12)
        return True


@dataclass
class ApproverUIState:
    username: str
    csrf_token: str = field(default_factory=lambda: secrets.token_urlsafe(24))


class UISessionStore:
    """In-memory server-side session store keeping customer & approver sessions strictly separate."""

    def __init__(self) -> None:
        self._customers: dict[str, CustomerUIState] = {}
        self._approvers: dict[str, ApproverUIState] = {}

    def create_customer(self, customer_session: CustomerSession) -> tuple[str, CustomerUIState]:
        sid = secrets.token_urlsafe(32)
        state = CustomerUIState(session=customer_session)
        self._customers[sid] = state
        return sid, state

    def get_customer(self, sid: str | None) -> CustomerUIState | None:
        return self._customers.get(sid) if sid else None

    def delete_customer(self, sid: str | None) -> None:
        if sid:
            self._customers.pop(sid, None)

    def create_approver(self, username: str) -> tuple[str, ApproverUIState]:
        sid = secrets.token_urlsafe(32)
        state = ApproverUIState(username=username)
        self._approvers[sid] = state
        return sid, state

    def get_approver(self, sid: str | None) -> ApproverUIState | None:
        return self._approvers.get(sid) if sid else None

    def delete_approver(self, sid: str | None) -> None:
        if sid:
            self._approvers.pop(sid, None)


def make_mock_agent_runner() -> Any:
    """Deterministic zero-API-call runner used when `mock_mode=True`."""

    def _mock_runner(agent: Any, prompt: str) -> str:
        if agent.name == "router_agent":
            # Keyword-match the latest message only, not the earlier conversation.
            low = prompt.rsplit("User message:", 1)[-1].lower()
            if "refund" in low and any(w in low for w in ("status", "where", "progress")):
                return '{"intent": "refund_status", "confidence": 0.99, "reason": "mock_status"}'
            if "refund" in low:
                return '{"intent": "refund", "confidence": 0.99, "reason": "mock_refund"}'
            if "order" in low or "track" in low or "status" in low:
                return '{"intent": "order", "confidence": 0.99, "reason": "mock_order"}'
            if "human" in low or "escalat" in low:
                return '{"intent": "escalate", "confidence": 0.99, "reason": "mock_escalate"}'
            if "appeal" in low:
                return '{"intent": "appeal", "confidence": 0.99, "reason": "mock_appeal"}'
            return '{"intent": "policy", "confidence": 0.95, "reason": "mock_policy"}'
        if agent.name == "policy_agent":
            return "[MOCK] Synthetic demo policy response (no live API call made)."
        if agent.name == "order_agent":
            return "[MOCK] Use the Order & Item Picker below to inspect real orders without calling a model."
        if agent.name == "refund_param_agent":
            return '{"order_id": null, "order_item_id": null, "is_damaged": false, "claim_freight": false, "reason": "mock"}'
        if agent.name == "reviewer_agent":
            return '{"approved": true, "issues": [], "feedback": ""}'
        return "[MOCK] Response."

    return _mock_runner
