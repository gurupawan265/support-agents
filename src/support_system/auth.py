"""Customer simulated-login session binding and HMAC-signed identity helpers."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path


class CustomerAuthError(Exception):
    """Raised when customer login or session-identity verification fails."""


@dataclass(frozen=True)
class CustomerSession:
    """Trusted server-side session binding a `customer_unique_id` to its `customer_id` set."""

    customer_unique_id: str
    customer_ids: tuple[str, ...]


def login_customer(store_db_path: Path, customer_unique_id: str) -> CustomerSession:
    """Validate `customer_unique_id` against read-only Olist `customers` and resolve `customer_id[]`."""
    uid = (customer_unique_id or "").strip()
    if not uid:
        raise CustomerAuthError("customer_unique_id must not be empty.")

    conn = sqlite3.connect(f"file:{store_db_path.as_posix()}?mode=ro", uri=True)
    try:
        rows = conn.execute(
            "SELECT customer_id FROM customers WHERE customer_unique_id = ? ORDER BY customer_id",
            (uid,),
        ).fetchall()
    finally:
        conn.close()

    if not rows:
        raise CustomerAuthError(f"Unknown customer_unique_id: {uid}")

    return CustomerSession(
        customer_unique_id=uid,
        customer_ids=tuple(r[0] for r in rows),
    )


def sign_session_identity(
    customer_unique_id: str,
    secret: str,
    *,
    ttl_seconds: int = 60,
    now: int | None = None,
) -> str:
    """Create an HMAC-SHA256 signed identity token with `iat`/`exp` for HTTP MCP."""
    if not secret:
        raise ValueError("Signing secret must not be empty.")
    issued_at = int(time.time()) if now is None else int(now)
    payload = {
        "customer_unique_id": customer_unique_id,
        "iat": issued_at,
        "exp": issued_at + ttl_seconds,
    }
    payload_b64 = base64.urlsafe_b64encode(
        json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    ).decode("ascii")
    sig = hmac.new(secret.encode("utf-8"), payload_b64.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{payload_b64}.{sig}"


def verify_session_identity(
    token: str,
    secret: str,
    *,
    now: int | None = None,
) -> str:
    """Verify HMAC-SHA256 signature (constant-time) and expiry; return `customer_unique_id`."""
    if not token or "." not in token or not secret:
        raise CustomerAuthError("Invalid session identity token.")
    payload_b64, provided_sig = token.rsplit(".", 1)
    expected_sig = hmac.new(
        secret.encode("utf-8"), payload_b64.encode("ascii"), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(provided_sig, expected_sig):
        raise CustomerAuthError("Session identity signature mismatch.")

    try:
        payload = json.loads(base64.urlsafe_b64decode(payload_b64.encode("ascii")).decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise CustomerAuthError("Malformed session identity payload.") from exc

    current = int(time.time()) if now is None else int(now)
    exp = payload.get("exp")
    uid = payload.get("customer_unique_id")
    if not isinstance(exp, int) or current >= exp:
        raise CustomerAuthError("Session identity token has expired.")
    if not isinstance(uid, str) or not uid.strip():
        raise CustomerAuthError("Missing customer_unique_id in token.")
    return uid
