"""Throwaway Phase 2 spike: test structured tool calling on two verified free OpenRouter models.

Runs each model N times (default: 5) and prints per-run pass/fail, latency, and errors.
Uses LiteLLM if installed; otherwise falls back to OpenRouter's OpenAI-compatible HTTP API
via Python stdlib so the spike can run without polluting global packages.

Usage:
    py spikes/test_openrouter_tools.py
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


RUNS_PER_MODEL = 5
DELAY_BETWEEN_CALLS_S = 1.5

# Confirmed live free (`prompt: 0, completion: 0`, `tools: True`) via /api/v1/models on 2026-12-25.
DEFAULT_MODELS = [
    "nvidia/nemotron-3.5-super-vl:free",
    "openrouter/free",
]

TEST_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "get_order_status",
            "description": "Look up the status of an order for the logged-in customer.",
            "parameters": {
                "type": "object",
                "properties": {
                    "order_id": {
                        "type": "string",
                        "description": "The unique Olist order ID.",
                    }
                },
                "required": ["order_id"],
            },
        },
    }
]

TEST_MESSAGES = [
    {
        "role": "user",
        "content": "Can you check the status of my order abc123456789?",
    }
]


def load_api_key_from_dotenv() -> str | None:
    key = os.getenv("OPENROUTER_API_KEY")
    if key and "your_openrouter_api_key" not in key:
        return key.strip()
    env_path = Path(".env")
    if not env_path.exists():
        return None
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        if k.strip() == "OPENROUTER_API_KEY":
            val = v.strip().strip('"').strip("'")
            return val if val and "your_openrouter_api_key" not in val else None
    return None


def call_openrouter_http(api_key: str, model: str) -> dict[str, Any]:
    payload = json.dumps(
        {
            "model": model,
            "messages": TEST_MESSAGES,
            "tools": TEST_TOOLS,
            "tool_choice": "auto",
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        "https://openrouter.ai/api/v1/chat/completions",
        data=payload,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://github.com/gurupawan265/support-agents",
            "X-Title": "support-agents-phase2-spike",
        },
        method="POST",
    )
    start = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        latency_s = round(time.perf_counter() - start, 2)
        choice = (body.get("choices") or [{}])[0]
        message = choice.get("message") or {}
        tool_calls = message.get("tool_calls") or []
        served_model = body.get("model")
        passed = False
        err = None
        if tool_calls:
            fn = tool_calls[0].get("function") or {}
            name = fn.get("name")
            args_raw = fn.get("arguments") or "{}"
            try:
                args = json.loads(args_raw) if isinstance(args_raw, str) else args_raw
                passed = name == "get_order_status" and args.get("order_id") == "abc123456789"
                if not passed:
                    err = f"Unexpected tool call: {name}({args})"
            except json.JSONDecodeError as exc:
                err = f"Invalid JSON args: {exc} ({args_raw})"
        else:
            err = f"No tool_calls returned (content={str(message.get('content'))[:120]!r})"
        return {
            "passed": passed,
            "latency_s": latency_s,
            "served_model": served_model,
            "error": err,
        }
    except urllib.error.HTTPError as exc:
        body_text = exc.read().decode("utf-8", errors="replace")[:300]
        return {
            "passed": False,
            "latency_s": round(time.perf_counter() - start, 2),
            "served_model": None,
            "error": f"HTTP {exc.code}: {body_text}",
        }
    except Exception as exc:  # noqa: BLE001 — spike records raw errors
        return {
            "passed": False,
            "latency_s": round(time.perf_counter() - start, 2),
            "served_model": None,
            "error": f"{type(exc).__name__}: {exc}",
        }


def main() -> int:
    api_key = load_api_key_from_dotenv()
    if not api_key:
        print(
            "ERROR: OPENROUTER_API_KEY missing or still placeholder in `.env`.",
            file=sys.stderr,
        )
        return 1

    models = sys.argv[1:] or DEFAULT_MODELS
    summary: dict[str, Any] = {"transport": "openrouter-http-stdlib", "models": {}}

    for model in models:
        runs = []
        for i in range(1, RUNS_PER_MODEL + 1):
            res = call_openrouter_http(api_key, model)
            res["run"] = i
            runs.append(res)
            if i < RUNS_PER_MODEL:
                time.sleep(DELAY_BETWEEN_CALLS_S)
        passed_count = sum(1 for r in runs if r["passed"])
        latencies = [r["latency_s"] for r in runs]
        summary["models"][model] = {
            "passed": f"{passed_count}/{RUNS_PER_MODEL}",
            "avg_latency_s": round(sum(latencies) / len(latencies), 2),
            "runs": runs,
        }

    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
