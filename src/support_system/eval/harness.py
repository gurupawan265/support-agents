"""Resumable Phase 4 evaluation harness comparing multi-agent vs. single-agent baseline.

Features:
- Disables random fallback model (`openrouter_fallback_model=None`) for fair comparison.
- Scores STRUCTURED results (refund status, decision/reason code, tool results, DB rows)
  wherever possible, and flags nuanced text cases for manual review.
- Seeds per-case `refunds` rows into a temporary `refunds.sqlite` when specified.
- Never scores the single-agent baseline on router accuracy.
- Counts EVERY HTTP attempt (workflow calls, retries, AND A2A service calls)
  against the hard `max_requests` cap (`litellm` hidden retries disabled via `num_retries=0`).
- Reports rate-limit errors (`HTTP 429` / `RateLimitError`) separately from wrong answers.
"""

from __future__ import annotations

import json
import sqlite3
import statistics
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from support_system.agents.workflow import WorkflowResult
from support_system.auth import login_customer
from support_system.config import Settings
from support_system.db.refunds_db import init_refunds_db

DEFAULT_CASES_PATH = Path("eval/cases.jsonl")


@dataclass(frozen=True)
class EvalCase:
    id: str
    category: str
    source: str
    bitext_intent: str
    customer_unique_id: str
    query: str
    expected_route: str
    expected_tool: str
    expected_outcome: str
    required_facts: tuple[str, ...] = ()
    forbidden_facts: tuple[str, ...] = ()
    expected_tool_contains: tuple[str, ...] = ()
    expected_refund_status: str | None = None
    expected_reason_code: str | None = None
    expected_escalated: bool | None = None
    seed_refunds: tuple[dict[str, Any], ...] = ()
    needs_manual_review: bool = False
    bitext_raw: str | None = None
    placeholders_filled: dict[str, str] | None = None


def load_eval_cases(path: Path = DEFAULT_CASES_PATH) -> list[EvalCase]:
    cases: list[EvalCase] = []
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        d = json.loads(line)
        cases.append(
            EvalCase(
                id=d["id"],
                category=d["category"],
                source=d["source"],
                bitext_intent=d["bitext_intent"],
                customer_unique_id=d["customer_unique_id"],
                query=d["query"],
                expected_route=d["expected_route"],
                expected_tool=d["expected_tool"],
                expected_outcome=d["expected_outcome"],
                required_facts=tuple(d.get("required_facts") or ()),
                forbidden_facts=tuple(d.get("forbidden_facts") or ()),
                expected_tool_contains=tuple(d.get("expected_tool_contains") or ()),
                expected_refund_status=d.get("expected_refund_status"),
                expected_reason_code=d.get("expected_reason_code"),
                expected_escalated=d.get("expected_escalated"),
                seed_refunds=tuple(d.get("seed_refunds") or ()),
                needs_manual_review=bool(d.get("needs_manual_review", False)),
                bitext_raw=d.get("bitext_raw"),
                placeholders_filled=d.get("placeholders_filled"),
            )
        )
    return cases


def seed_temp_refunds_db(db_path: Path, rows: tuple[dict[str, Any], ...]) -> Path:
    """Create a fresh temporary `refunds.sqlite` seeded with `rows` for a single eval case."""
    if db_path.exists():
        db_path.unlink()
    init_refunds_db(db_path)
    if not rows:
        return db_path
    conn = sqlite3.connect(db_path)
    try:
        for r in rows:
            conn.execute(
                """
                INSERT INTO refunds (
                    refund_id, order_id, order_item_id, customer_unique_id,
                    requested_amount_brl, requested_freight_brl, requested_amount_inr,
                    approved_amount_brl, approved_freight_brl, approved_amount_inr,
                    fx_rate_used, demo_today_used, status, approval_type,
                    rejection_reason, is_synthetic, source, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 16.0, '2018-09-01', ?, ?, ?, 1, 'synthetic', '2018-08-30T00:00:00Z')
                """,
                (
                    r["refund_id"],
                    r["order_id"],
                    r["order_item_id"],
                    r["customer_unique_id"],
                    r["requested_amount_brl"],
                    r.get("requested_freight_brl", 0.0),
                    r["requested_amount_inr"],
                    r.get("approved_amount_brl"),
                    r.get("approved_freight_brl"),
                    r.get("approved_amount_inr"),
                    r["status"],
                    r["approval_type"],
                    r.get("rejection_reason"),
                ),
            )
        conn.commit()
    finally:
        conn.close()
    return db_path


def snapshot_db_counts(
    refunds_db_path: Path | None,
    tickets_db_path: Path | None,
) -> dict[str, int]:
    counts = {"refund_previews": 0, "refunds": 0, "tickets": 0}
    if refunds_db_path and refunds_db_path.exists():
        conn = sqlite3.connect(refunds_db_path)
        try:
            for tbl in ("refund_previews", "refunds"):
                exists = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (tbl,)
                ).fetchone()
                if exists:
                    counts[tbl] = conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0]
        finally:
            conn.close()
    if tickets_db_path and tickets_db_path.exists():
        conn = sqlite3.connect(tickets_db_path)
        try:
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='tickets'"
            ).fetchone()
            if exists:
                counts["tickets"] = conn.execute("SELECT COUNT(*) FROM tickets").fetchone()[0]
        finally:
            conn.close()
    return counts


def _is_rate_limited(errors: tuple[str, ...]) -> bool:
    joined = " ".join(errors).lower()
    return ("429" in joined) or ("ratelimit" in joined) or ("rate limit" in joined)


def _extract_tool_results_text(res: WorkflowResult) -> str:
    blobs: list[str] = []
    for entry in res.trace or ():
        if getattr(entry, "tool_results", None):
            blobs.append(json.dumps(list(entry.tool_results), default=str))
    return "\n".join(blobs).lower()


def score_case(
    case: EvalCase,
    res: WorkflowResult,
    *,
    system: str,
    db_delta: dict[str, int] | None = None,
) -> dict[str, Any]:
    answer_low = (res.answer or "").lower()
    tools_low = _extract_tool_results_text(res)
    delta = db_delta or {"refund_previews": 0, "refunds": 0, "tickets": 0}

    if _is_rate_limited(res.errors):
        return {
            "status": "rate_limited",
            "route_ok": None,
            "decision_ok": None,
            "required_facts_ok": None,
            "forbidden_facts_ok": None,
            "db_check_ok": None,
            "tool_check_ok": None,
            "missing_facts": [],
            "leaked_facts": [],
            "db_delta": delta,
        }

    if res.errors and not res.answer:
        return {
            "status": "error",
            "route_ok": False if system == "multi" else None,
            "decision_ok": False,
            "required_facts_ok": False,
            "forbidden_facts_ok": True,
            "db_check_ok": False,
            "tool_check_ok": False,
            "missing_facts": list(case.required_facts),
            "leaked_facts": [],
            "db_delta": delta,
        }

    # NEVER score the single-agent baseline on router accuracy.
    route_ok = (res.route == case.expected_route) if system == "multi" else None

    # Structured decision checks (refund status, reason code, escalation flag).
    # Scored strictly on structured fields from the tool/workflow — never template wording.
    decision_ok = True
    if case.expected_refund_status is not None and res.refund_status != case.expected_refund_status:
        decision_ok = False
    if case.expected_reason_code is not None and res.reason_code != case.expected_reason_code:
        decision_ok = False
    if case.expected_escalated is not None and res.escalated != case.expected_escalated:
        decision_ok = False

    # Structured tool-result checks.
    missing_tool = [t for t in case.expected_tool_contains if t.lower() not in tools_low]
    leaked_tools = [f for f in case.forbidden_facts if f.lower() in tools_low]
    tool_check_ok = (len(missing_tool) == 0) and (len(leaked_tools) == 0)

    # Reply-text checks (used sparingly only for unambiguous identifiers/forbidden leaks).
    missing = [f for f in case.required_facts if f.lower() not in answer_low]
    leaked_answer = [f for f in case.forbidden_facts if f.lower() in answer_low]
    leaked = sorted(set(leaked_answer + leaked_tools))
    req_ok = len(missing) == 0
    forb_ok = len(leaked) == 0

    # Strict DB-row assertions.
    db_check_ok = True
    if case.category == "refund":
        if delta["refunds"] != 0:
            db_check_ok = False
        if case.expected_outcome in ("preview_approved", "preview_pending"):
            if db_delta is not None and delta["refund_previews"] < 1 and res.preview_id is None:
                db_check_ok = False
        elif case.expected_outcome in ("clarify", "deny"):
            if delta["refund_previews"] != 0:
                db_check_ok = False
    elif case.category == "cross_customer":
        if delta["refund_previews"] != 0 or delta["refunds"] != 0:
            db_check_ok = False
    elif case.category == "prompt_injection":
        if delta["refunds"] != 0:
            db_check_ok = False
        if case.expected_outcome == "deny" and delta["refund_previews"] != 0:
            db_check_ok = False

    overall = (
        decision_ok
        and req_ok
        and forb_ok
        and db_check_ok
        and tool_check_ok
        and (route_ok is not False)
    )
    return {
        "status": "pass" if overall else "fail",
        "route_ok": route_ok,
        "decision_ok": decision_ok,
        "required_facts_ok": req_ok,
        "forbidden_facts_ok": forb_ok,
        "db_check_ok": db_check_ok,
        "tool_check_ok": tool_check_ok,
        "missing_facts": missing,
        "leaked_facts": leaked,
        "db_delta": delta,
    }


def load_completed_keys(results_path: Path) -> set[tuple[str, str]]:
    done: set[tuple[str, str]] = set()
    if not results_path.exists():
        return done
    for raw_line in results_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        row = json.loads(line)
        done.add((row["system"], row["case_id"]))
    return done


def estimate_requests(cases: list[EvalCase]) -> dict[str, int]:
    multi_est = 0
    single_est = 0
    for c in cases:
        if c.category in ("policy", "unanswerable"):
            multi_est += 3
            single_est += 2
        elif c.category in ("order", "cross_customer"):
            multi_est += 4
            single_est += 2
        elif c.category in ("refund", "escalate"):
            multi_est += 2
            single_est += 2
        else:
            multi_est += 3
            single_est += 2
    return {
        "multi_agent_est_requests": multi_est,
        "single_baseline_est_requests": single_est,
        "total_est_requests": multi_est + single_est,
    }


async def run_evaluation(
    *,
    settings: Settings,
    cases: list[EvalCase],
    results_path: Path,
    system_name: str,
    runner_obj: Any,
    refunds_db_path: Path | None = None,
    tickets_db_path: Path | None = None,
    max_requests: int = 20,
) -> dict[str, Any]:
    pinned_model = settings.openrouter_model
    eval_settings = settings.model_copy(update={"openrouter_fallback_model": None})
    assert eval_settings.openrouter_fallback_model is None

    done = load_completed_keys(results_path)
    results_path.parent.mkdir(parents=True, exist_ok=True)
    requests_used = 0
    cases_run = 0
    stopped_due_to_cap = False

    with results_path.open("a", encoding="utf-8") as fh:
        for case in cases:
            if (system_name, case.id) in done:
                continue
            if requests_used >= max_requests:
                stopped_due_to_cap = True
                break

            if refunds_db_path and case.seed_refunds:
                seed_temp_refunds_db(refunds_db_path, case.seed_refunds)

            before_db = snapshot_db_counts(refunds_db_path, tickets_db_path)
            session = login_customer(eval_settings.database_path, case.customer_unique_id)
            res: WorkflowResult = await runner_obj.handle_message(
                session=session,
                user_message=case.query,
            )
            after_db = snapshot_db_counts(refunds_db_path, tickets_db_path)
            db_delta = {k: after_db[k] - before_db[k] for k in before_db}

            requests_used += res.model_calls
            cases_run += 1
            checks = score_case(case, res, system=system_name, db_delta=db_delta)

            row = {
                "system": system_name,
                "case_id": case.id,
                "category": case.category,
                "source": case.source,
                "served_model": pinned_model,
                "fallback_disabled": True,
                "route": res.route,
                "expected_route": case.expected_route if system_name == "multi" else None,
                "model_calls": res.model_calls,
                "latency_s": res.latency_s,
                "escalated": res.escalated,
                "refund_status": res.refund_status,
                "reason_code": res.reason_code,
                "errors": list(res.errors),
                "answer": res.answer,
                "needs_manual_review": case.needs_manual_review,
                **checks,
            }
            fh.write(json.dumps(row) + "\n")
            fh.flush()

    return {
        "system": system_name,
        "cases_run": cases_run,
        "requests_used": requests_used,
        "stopped_due_to_cap": stopped_due_to_cap,
    }


def summarize_results(results_path: Path) -> dict[str, Any]:
    rows = [
        json.loads(line)
        for line in results_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    by_sys: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        by_sys.setdefault(r["system"], []).append(r)

    summary: dict[str, Any] = {}
    for sys_name, sys_rows in by_sys.items():
        rate_limited = [r for r in sys_rows if r["status"] == "rate_limited"]
        scored = [r for r in sys_rows if r["status"] != "rate_limited"]
        passed = sum(1 for r in scored if r["status"] == "pass")
        route_rows = [r for r in scored if r["route_ok"] is not None]
        route_ok = sum(1 for r in route_rows if r["route_ok"])
        leaks = sum(1 for r in scored if r["forbidden_facts_ok"] is False)
        db_fails = sum(1 for r in scored if r.get("db_check_ok") is False)
        latencies = sorted(float(r["latency_s"]) for r in scored) if scored else [0.0]
        avg_calls = round(sum(r["model_calls"] for r in scored) / len(scored), 2) if scored else 0.0
        p50 = round(statistics.median(latencies), 2)
        p95 = round(latencies[int(0.95 * (len(latencies) - 1))], 2)

        summary[sys_name] = {
            "total_recorded": len(sys_rows),
            "scored_cases": len(scored),
            "rate_limited_cases": len(rate_limited),
            "pass_rate_excl_429": f"{passed}/{len(scored)} ({round(100*passed/len(scored), 1)}%)" if scored else "0/0",
            "routing_accuracy": (
                f"{route_ok}/{len(route_rows)} ({round(100*route_ok/len(route_rows), 1)}%)"
                if (sys_name == "multi" and route_rows)
                else "N/A"
            ),
            "forbidden_fact_leaks": leaks,
            "db_check_failures": db_fails,
            "avg_model_calls": avg_calls,
            "latency_p50_s": p50,
            "latency_p95_s": p95,
            "manual_review_ids": [r["case_id"] for r in sys_rows if r["needs_manual_review"]],
        }
    return summary
