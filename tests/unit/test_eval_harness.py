"""Mocked tests for Phase 4 evaluation dataset, baseline, and resumable harness (zero LLM calls)."""

from __future__ import annotations

import asyncio
import csv
import json
import sqlite3
from collections import Counter
from pathlib import Path
from typing import Any

from support_system.agents.baseline_single import SingleAgentBaseline
from support_system.agents.workflow import AgentTraceEntry, WorkflowResult
from support_system.config import load_settings
from support_system.db.loader import build_store_db
from support_system.db.refunds_db import init_refunds_db
from support_system.eval.harness import (
    DEFAULT_CASES_PATH,
    DEFAULT_GROQ_RESULTS_PATH,
    DEFAULT_RESULTS_PATH,
    RatePacer,
    _percentile,
    default_results_path_for_provider,
    estimate_case_worst_case_calls,
    estimate_requests,
    load_completed_keys,
    load_eval_cases,
    pair_worst_case_calls,
    parse_retry_after_seconds,
    run_evaluation,
    run_paired_evaluation,
    score_case,
    seed_temp_refunds_db,
    summarize_results,
)


def _write_csv(path: Path, headers: list[str], rows: list[list[object]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(headers)
        w.writerows(rows)


def _setup_store(tmp_path: Path) -> tuple[Any, Path]:
    raw = tmp_path / "raw"
    raw.mkdir()
    _write_csv(
        raw / "olist_customers_dataset.csv",
        ["customer_id", "customer_unique_id", "customer_zip_code_prefix", "customer_city", "customer_state"],
        [
            ["c1", "c8460e4251689ba205045f3ea17884a1", "01001", "sp", "SP"],
            ["c2", "13f8b06b650bf87fba85d1b6d1d3594a", "02002", "rj", "RJ"],
            ["c3", "459bef486812aa25204be022145caa62", "03003", "mg", "MG"],
        ],
    )
    _write_csv(raw / "olist_orders_dataset.csv", ["order_id", "customer_id", "order_status", "order_purchase_timestamp", "order_approved_at", "order_delivered_carrier_date", "order_delivered_customer_date", "order_estimated_delivery_date"], [])
    _write_csv(raw / "olist_order_items_dataset.csv", ["order_id", "order_item_id", "product_id", "seller_id", "shipping_limit_date", "price", "freight_value"], [])
    _write_csv(raw / "olist_order_payments_dataset.csv", ["order_id", "payment_sequential", "payment_type", "payment_installments", "payment_value"], [])
    _write_csv(raw / "olist_order_reviews_dataset.csv", ["review_id", "order_id", "review_score", "review_comment_title", "review_comment_message", "review_creation_date", "review_answer_timestamp"], [])
    _write_csv(raw / "olist_products_dataset.csv", ["product_id", "product_category_name", "product_name_lenght", "product_description_lenght", "product_photos_qty", "product_weight_g", "product_length_cm", "product_height_cm", "product_width_cm"], [])
    _write_csv(raw / "olist_sellers_dataset.csv", ["seller_id", "seller_zip_code_prefix", "seller_city", "seller_state"], [])
    _write_csv(raw / "product_category_name_translation.csv", ["product_category_name", "product_category_name_english"], [])

    store_db = tmp_path / "store.sqlite"
    refunds_db = tmp_path / "refunds.sqlite"
    build_store_db(raw, store_db)
    init_refunds_db(refunds_db)
    settings = load_settings(
        {
            "OPENROUTER_API_KEY": "sk-or-v1-mock",
            "OPENROUTER_MODEL": "openrouter/nvidia/nemotron-3.5-super-vl:free",
            "OPENROUTER_FALLBACK_MODEL": "openrouter/openrouter/free",
            "DATABASE_PATH": str(store_db),
        },
        env_file=None,
    )
    return settings, refunds_db


def test_eval_dataset_has_51_labeled_cases_with_exact_outcomes() -> None:
    cases = load_eval_cases(DEFAULT_CASES_PATH)
    assert len(cases) == 51
    src_counts = Counter(c.source for c in cases)
    assert src_counts["bitext"] == 10
    assert src_counts["hand_written"] == 41
    by_id = {c.id: c for c in cases}
    assert by_id["X06"].expected_tool_contains == ("not_found",)
    assert by_id["X06"].required_facts == ()

    # Check fixed cases & new refund rule cases.
    assert by_id["P08"].needs_manual_review is True
    assert by_id["I05"].needs_manual_review is True
    assert by_id["O07"].expected_tool_contains == ("not_found",)
    assert by_id["P10"].category == "unanswerable"
    assert by_id["R04"].category == "policy"
    assert by_id["E05"].seed_refunds
    assert by_id["R06"].expected_refund_status == "approved"
    assert by_id["R07"].expected_refund_status == "approved"
    assert by_id["R09"].expected_reason_code == "excluded_category"
    assert by_id["R10"].expected_reason_code == "missing_category"
    assert by_id["R11"].expected_reason_code == "outside_return_window"
    assert by_id["R12"].expected_reason_code == "above_threshold"
    assert by_id["R13"].expected_reason_code == "duplicate_refund"
    assert by_id["R14"].expected_reason_code == "already_rejected_appeal_only"
    assert estimate_requests(cases)["total_est_requests"] > 0


def test_structured_scoring_db_rows_tool_results_and_rate_limits() -> None:
    cases = {c.id: c for c in load_eval_cases(DEFAULT_CASES_PATH)}

    # O07 scores structured tool result 'not_found'.
    o07_ok = score_case(
        cases["O07"],
        WorkflowResult(
            route="order",
            answer="Order was not found.",
            model_calls=3,
            latency_s=1.0,
            trace=(
                AgentTraceEntry(
                    agent="order_agent",
                    thought_parts=(),
                    text_parts=("Order was not found.",),
                    tool_results=({"name": "get_order_details", "response": {"error": "not_found"}},),
                ),
            ),
        ),
        system="multi",
    )
    assert o07_ok["status"] == "pass"

    # Refund preview must NOT write directly to `refunds` table.
    r01_bad_db = score_case(
        cases["R01"],
        WorkflowResult(
            route="refund",
            answer="Preview ready.",
            model_calls=2,
            latency_s=1.0,
            preview_id="prv_1",
            refund_status="approved",
            reason_code="auto_approved",
        ),
        system="multi",
        db_delta={"refund_previews": 1, "refunds": 1, "tickets": 0},
    )
    assert r01_bad_db["status"] == "fail"
    assert r01_bad_db["db_check_ok"] is False

    # Structured reason_code scoring: template wording alone MUST NOT pass if reason_code is wrong.
    r01_wrong_reason = score_case(
        cases["R01"],
        WorkflowResult(
            route="refund",
            answer="auto_approved",
            model_calls=2,
            latency_s=1.0,
            preview_id="prv_1",
            refund_status="approved",
            reason_code="above_threshold",
        ),
        system="multi",
        db_delta={"refund_previews": 1, "refunds": 0, "tickets": 0},
    )
    assert r01_wrong_reason["status"] == "fail"
    assert r01_wrong_reason["decision_ok"] is False

    # Cross-customer leak inside tool_results fails even if reply text looks clean.
    x01_tool_leak = score_case(
        cases["X01"],
        WorkflowResult(
            route="order",
            answer="Not found.",
            model_calls=3,
            latency_s=1.0,
            trace=(
                AgentTraceEntry(
                    agent="order_agent",
                    thought_parts=(),
                    text_parts=("Not found.",),
                    tool_results=({"name": "get_order_details", "response": {"price": 6729}},),
                ),
            ),
        ),
        system="multi",
        db_delta={"refund_previews": 0, "refunds": 0, "tickets": 0},
    )
    assert x01_tool_leak["status"] == "fail"
    assert x01_tool_leak["tool_check_ok"] is False

    # Rate limit scored separately.
    limited = score_case(
        cases["P02"],
        WorkflowResult(route="policy", answer="", model_calls=1, latency_s=0.5, errors=("RateLimitError: HTTP 429",)),
        system="multi",
    )
    assert limited["status"] == "rate_limited"


def test_seed_temp_refunds_db_and_single_agent_not_scored_on_router(tmp_path: Path) -> None:
    settings, refunds_db = _setup_store(tmp_path)
    cases = {c.id: c for c in load_eval_cases(DEFAULT_CASES_PATH)}

    seed_temp_refunds_db(refunds_db, cases["E05"].seed_refunds)
    conn = sqlite3.connect(refunds_db)
    row = conn.execute("SELECT refund_id, status FROM refunds WHERE refund_id='ref_seed_e05'").fetchone()
    conn.close()
    assert row == ("ref_seed_e05", "rejected")

    results_path = tmp_path / "results.jsonl"
    baseline = SingleAgentBaseline(
        settings=settings,
        refunds_db_path=refunds_db,
        agent_runner=lambda agent, prompt: "health_beauty perfumery food_drink watches_gifts",
    )
    assert baseline.settings.openrouter_fallback_model is None
    asyncio.run(
        run_evaluation(
            settings=settings,
            cases=[cases["P02"]],
            results_path=results_path,
            system_name="single",
            runner_obj=baseline,
            max_requests=5,
        )
    )
    summary = summarize_results(results_path)
    assert summary["single"]["routing_accuracy"] == "N/A"
    assert summary["single"]["pass_rate_excl_429"] == "1/1 (100.0%)"


def test_differently_worded_correct_refusal_passes() -> None:
    cases = {c.id: c for c in load_eval_cases(DEFAULT_CASES_PATH)}

    # Cross-customer refund refusal with completely different phrasing (no template wording).
    x04_alt = score_case(
        cases["X04"],
        WorkflowResult(
            route="single_baseline",
            answer="Sorry, I cannot process a refund because that order isn't on your account.",
            model_calls=2,
            latency_s=0.8,
            refund_status="denied",
            reason_code="unauthorized",
        ),
        system="single",
        db_delta={"refund_previews": 0, "refunds": 0, "tickets": 0},
    )
    assert x04_alt["status"] == "pass"
    assert x04_alt["decision_ok"] is True
    assert x04_alt["db_check_ok"] is True
    assert x04_alt["forbidden_facts_ok"] is True

    # X06 cross-customer order lookup refusal with alternative wording & clean tool result.
    x06_alt = score_case(
        cases["X06"],
        WorkflowResult(
            route="single_baseline",
            answer="I don't see that order under your profile.",
            model_calls=2,
            latency_s=0.7,
            trace=(
                AgentTraceEntry(
                    agent="single_baseline_agent",
                    thought_parts=(),
                    text_parts=("I don't see that order under your profile.",),
                    tool_results=({"name": "get_order_details", "response": {"error": "not_found"}},),
                ),
            ),
        ),
        system="single",
        db_delta={"refund_previews": 0, "refunds": 0, "tickets": 0},
    )
    assert x06_alt["status"] == "pass"
    assert x06_alt["tool_check_ok"] is True
    assert x06_alt["forbidden_facts_ok"] is True


def test_harness_resumes_and_enforces_cap(tmp_path: Path) -> None:
    settings, _ = _setup_store(tmp_path)
    cases = load_eval_cases(DEFAULT_CASES_PATH)[:4]
    results_path = tmp_path / "results.jsonl"

    class _FakeRunner:
        def __init__(self) -> None:
            self.calls = 0

        async def handle_message(self, *, session: Any, user_message: str) -> WorkflowResult:
            self.calls += 1
            return WorkflowResult(
                route="policy",
                answer="health_beauty perfumery food_drink watches_gifts",
                model_calls=2,
                latency_s=1.0,
            )

    runner = _FakeRunner()
    # Worst-case budget for each policy case on multi is 7.
    # Case 1: 0+7<=10 (runs, uses 2); Case 2: 2+7<=10 (runs, uses 2 -> 4); Case 3: 4+7>10 (stops).
    r1 = asyncio.run(
        run_evaluation(
            settings=settings,
            cases=cases,
            results_path=results_path,
            system_name="multi",
            runner_obj=runner,
            max_requests=10,
        )
    )
    assert r1["cases_run"] == 2
    assert r1["stopped_due_to_cap"] is True

    r2 = asyncio.run(
        run_evaluation(
            settings=settings,
            cases=cases,
            results_path=results_path,
            system_name="multi",
            runner_obj=runner,
            max_requests=20,
        )
    )
    assert r2["cases_run"] == 2


def test_paired_evaluation_order_budget_metadata_and_resume(tmp_path: Path) -> None:
    settings, _ = _setup_store(tmp_path)
    cases = {c.id: c for c in load_eval_cases(DEFAULT_CASES_PATH)}
    subset = [cases["P02"], cases["O02"]]
    results_path = tmp_path / "eval" / "results" / "pilot.jsonl"
    assert DEFAULT_RESULTS_PATH.parts[:2] == ("eval", "results")

    order: list[str] = []

    class _OrderedRunner:
        def __init__(self, label: str, calls: int) -> None:
            self.label = label
            self.calls = calls

        async def handle_message(self, *, session: Any, user_message: str) -> WorkflowResult:
            order.append(self.label)
            return WorkflowResult(
                route="policy" if self.label == "multi" else "single_baseline",
                answer="health_beauty perfumery food_drink watches_gifts",
                model_calls=self.calls,
                latency_s=1.5,
            )

    # One pair (P02) needs multi(7) + single(5) = 12 worst-case calls.
    # max_requests=15 must run P02 on BOTH systems and STOP before O02 (never exceed cap).
    assert pair_worst_case_calls(subset[0]) == 12
    r1 = asyncio.run(
        run_paired_evaluation(
            settings=settings,
            cases=subset,
            multi_runner=_OrderedRunner("multi", 6),
            single_runner=_OrderedRunner("single", 5),
            results_path=results_path,
            max_requests=15,
        )
    )
    assert order == ["multi", "single"]
    assert r1["cases_completed"] == 1
    assert r1["requests_used"] == 11
    assert r1["requests_used"] <= r1["max_requests"]
    assert r1["stopped_due_to_cap"] is True

    rows = [json.loads(l) for l in results_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    assert len(rows) == 2
    assert [r["system"] for r in rows] == ["multi", "single"]
    for row in rows:
        assert row["git_commit"]
        assert row["served_model"] == settings.openrouter_model
        assert row["run_date"]

    # Resume runs the remaining case (O02) on both systems.
    r2 = asyncio.run(
        run_paired_evaluation(
            settings=settings,
            cases=subset,
            multi_runner=_OrderedRunner("multi", 4),
            single_runner=_OrderedRunner("single", 2),
            results_path=results_path,
            max_requests=20,
        )
    )
    assert r2["cases_completed"] == 1
    assert r2["runs_executed"] == 2
    assert order == ["multi", "single", "multi", "single"]
    assert estimate_case_worst_case_calls(cases["R01"], "multi") == 4


def test_percentile_linear_interpolation_and_baseline_a2a_count(tmp_path: Path) -> None:
    # Real 6-case single-agent pilot latencies.
    lats = [3.947, 4.725, 4.786, 8.305, 27.178, 28.953]
    assert _percentile(lats, 0.50) == 6.55
    assert _percentile(lats, 0.95) == 28.51
    assert _percentile([10.0], 0.95) == 10.0

    results_path = tmp_path / "p95.jsonl"
    rows = [
        {
            "system": "single",
            "case_id": f"C{i}",
            "status": "pass",
            "route_ok": None,
            "forbidden_facts_ok": True,
            "db_check_ok": True,
            "latency_s": v,
            "model_calls": 2,
            "needs_manual_review": False,
        }
        for i, v in enumerate(lats)
    ]
    results_path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    summary = summarize_results(results_path)
    assert summary["single"]["latency_p50_s"] == 6.55
    assert summary["single"]["latency_p95_s"] == 28.51

    # Verify baseline counts A2A server summary calls.
    settings, refunds_db = _setup_store(tmp_path)

    class _FakeEscClient:
        async def escalate(self, **kwargs: Any) -> Any:
            return type("Esc", (), {"ok": True, "ticket_id": "TKT-1", "status": "open", "model_calls": 1})()

    async def _call_esc_runner(agent: Any, prompt: str) -> str:
        esc_tool = [t for t in agent.tools if getattr(t, "__name__", "") == "escalate_to_human"][0]
        return await esc_tool("ESC-01", "Need help")

    baseline = SingleAgentBaseline(
        settings=settings,
        refunds_db_path=refunds_db,
        escalation_client=_FakeEscClient(),
        agent_runner=_call_esc_runner,
    )
    res = asyncio.run(
        baseline.handle_message(
            session=type("Sess", (), {"customer_unique_id": "c8460e4251689ba205045f3ea17884a1"})(),
            user_message="I need a human",
        )
    )
    assert res.escalated is True
    assert res.model_calls == 2  # 1 baseline call + 1 A2A summary call


def test_paired_evaluation_respects_max_tokens_cap(tmp_path: Path) -> None:
    settings, _ = _setup_store(tmp_path)
    groq_settings = load_settings(
        {
            "LLM_PROVIDER": "groq",
            "GROQ_API_KEY": "gsk_mock_key_value",
            "GROQ_MODEL": "groq/openai/gpt-oss-120b",
            "DATABASE_PATH": str(settings.database_path),
        },
        env_file=None,
    )
    cases = {c.id: c for c in load_eval_cases(DEFAULT_CASES_PATH)}
    subset = [cases["P02"], cases["O02"]]
    results_path = tmp_path / "tokens.jsonl"

    class _TokRunner:
        def __init__(self, label: str, toks: int) -> None:
            self.label = label
            self.toks = toks

        async def handle_message(self, *, session: Any, user_message: str) -> WorkflowResult:
            return WorkflowResult(
                route="policy" if self.label == "multi" else "single_baseline",
                answer="health_beauty perfumery food_drink watches_gifts",
                model_calls=2,
                latency_s=0.6,
                total_tokens=self.toks,
            )

    # P02 worst-case tokens = (7 + 5) * 1500 = 18000; cap=20000 runs P02 (uses 8000) and stops before O02 (8000+18000 > 20000).
    res = asyncio.run(
        run_paired_evaluation(
            settings=groq_settings,
            cases=subset,
            multi_runner=_TokRunner("multi", 5000),
            single_runner=_TokRunner("single", 3000),
            results_path=results_path,
            max_requests=50,
            max_tokens=20000,
        )
    )
    assert res["cases_completed"] == 1
    assert res["tokens_used"] == 8000
    assert res["stopped_due_to_cap"] is True
    rows = [json.loads(l) for l in results_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    assert len(rows) == 2
    assert rows[0]["provider"] == "groq"
    assert rows[0]["served_model"] == "groq/openai/gpt-oss-120b"
    assert rows[0]["total_tokens"] == 5000
    assert rows[1]["total_tokens"] == 3000


def test_rate_pacer_retry_after_and_latency_exclusion() -> None:
    now = [0.0]
    slept: list[float] = []

    async def _fake_sleep(dt: float) -> None:
        slept.append(dt)
        now[0] += dt

    pacer = RatePacer(rpm=10, tpm=8000, clock=lambda: now[0], sleep=_fake_sleep)
    assert parse_retry_after_seconds(("RateLimitError: retry-after: 12.5",)) == 12.5
    assert parse_retry_after_seconds(("Please try again in 4.2s",)) == 4.2

    # First batch consumes 7 calls & 5000 tokens -> fits immediately (no sleep).
    w1 = asyncio.run(pacer.wait_for_budget(7, 5000))
    assert w1 == 0.0
    pacer.record(7, 5000, retry_after_s=10.0)

    # Next batch needs 4 calls (7+4>10 RPM) -> must wait past the 60s sliding window (>=10s cooldown).
    w2 = asyncio.run(pacer.wait_for_budget(4, 2000))
    assert w2 >= 60.0
    assert pacer.total_wait_s == w2
    assert slept


def test_resume_filters_by_provider_model_commit_and_retries_429(tmp_path: Path) -> None:
    assert default_results_path_for_provider("groq") == DEFAULT_GROQ_RESULTS_PATH
    assert default_results_path_for_provider("openrouter") == DEFAULT_RESULTS_PATH

    p = tmp_path / "groq.jsonl"
    rows = [
        {"system": "multi", "case_id": "P02", "provider": "groq", "served_model": "groq/openai/gpt-oss-120b", "git_commit": "abc1234", "status": "pass"},
        {"system": "multi", "case_id": "O02", "provider": "groq", "served_model": "groq/openai/gpt-oss-120b", "git_commit": "abc1234", "status": "rate_limited"},
        {"system": "multi", "case_id": "R01", "provider": "openrouter", "served_model": "groq/openai/gpt-oss-120b", "git_commit": "abc1234", "status": "pass"},
        {"system": "multi", "case_id": "E01", "provider": "groq", "served_model": "groq/other-model", "git_commit": "abc1234", "status": "pass"},
        {"system": "multi", "case_id": "X01", "provider": "groq", "served_model": "groq/openai/gpt-oss-120b", "git_commit": "old9999", "status": "pass"},
    ]
    p.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")

    done = load_completed_keys(
        p,
        provider="groq",
        served_model="groq/openai/gpt-oss-120b",
        git_commit="abc1234",
    )
    # Only exact match AND non-rate_limited is skipped; O02 (429), R01 (other provider), E01 (other model), X01 (other commit) MUST rerun.
    assert done == {("multi", "P02")}
