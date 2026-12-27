"""Unit tests for configuration loading and validation (no LLM calls)."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from pydantic import ValidationError

from support_system.config import PLACEHOLDER_KEY, load_settings


def _base_env(**overrides: str) -> dict[str, str]:
    env = {
        "OPENROUTER_API_KEY": "sk-or-v1-test-dummy-value",
        "OPENROUTER_MODEL": "openrouter/nvidia/nemotron-3.5-super-vl:free",
        "OPENROUTER_FALLBACK_MODEL": "openrouter/openrouter/free",
        "APP_ENV": "test",
        "LOG_LEVEL": "DEBUG",
        "DATABASE_PATH": "data/processed/store.sqlite",
        "BRL_TO_INR_RATE": "16.5",
        "REFUND_APPROVAL_THRESHOLD_INR": "5000",
        "DEMO_TODAY": "2018-09-01",
        "ESCALATION_A2A_URL": "http://127.0.0.1:8001/",
    }
    env.update(overrides)
    return env


def test_load_valid_settings() -> None:
    settings = load_settings(_base_env())
    assert settings.openrouter_model == "openrouter/nvidia/nemotron-3.5-super-vl:free"
    assert settings.openrouter_fallback_model == "openrouter/openrouter/free"
    assert settings.app_env == "test"
    assert settings.log_level == "DEBUG"
    assert settings.database_path == Path("data/processed/store.sqlite")
    assert settings.brl_to_inr_rate == 16.5
    assert settings.refund_approval_threshold_inr == 5000.0
    assert settings.demo_today == date(2018, 9, 1)
    assert settings.escalation_a2a_url == "http://127.0.0.1:8001"


def test_secret_key_is_masked_in_repr_and_str() -> None:
    secret = "sk-or-v1-super-secret-do-not-leak"
    settings = load_settings(_base_env(OPENROUTER_API_KEY=secret))
    assert secret not in repr(settings)
    assert secret not in str(settings)


def test_missing_api_key_rejected() -> None:
    with pytest.raises(ValidationError):
        load_settings(_base_env(OPENROUTER_API_KEY=""))


def test_placeholder_api_key_rejected() -> None:
    with pytest.raises(ValidationError):
        load_settings(_base_env(OPENROUTER_API_KEY=PLACEHOLDER_KEY))


def test_primary_model_requires_openrouter_prefix() -> None:
    with pytest.raises(ValidationError):
        load_settings(_base_env(OPENROUTER_MODEL="nvidia/nemotron-3.5-super-vl:free"))


def test_fallback_model_empty_allowed() -> None:
    settings = load_settings(_base_env(OPENROUTER_FALLBACK_MODEL=""))
    assert settings.openrouter_fallback_model is None


def test_fallback_model_requires_openrouter_prefix_when_set() -> None:
    with pytest.raises(ValidationError):
        load_settings(_base_env(OPENROUTER_FALLBACK_MODEL="meta/bad-model"))


def test_non_positive_rate_rejected() -> None:
    with pytest.raises(ValidationError):
        load_settings(_base_env(BRL_TO_INR_RATE="0"))


def test_invalid_demo_today_rejected() -> None:
    with pytest.raises(ValidationError):
        load_settings(_base_env(DEMO_TODAY="not-a-date"))


def test_invalid_a2a_url_rejected() -> None:
    with pytest.raises(ValidationError):
        load_settings(_base_env(ESCALATION_A2A_URL="ftp://invalid-host"))


def test_groq_provider_config_and_no_openrouter_extra_body(monkeypatch: pytest.MonkeyPatch) -> None:
    from support_system.agents.llm import make_litellm_model
    from support_system.agents.router import RouterOutputSchema

    settings = load_settings(
        {
            "LLM_PROVIDER": "groq",
            "GROQ_API_KEY": "gsk_mock_key_value",
            "GROQ_MODEL": "groq/openai/gpt-oss-120b",
        },
        env_file=None,
    )
    assert settings.llm_provider == "groq"
    assert settings.active_model == "groq/openai/gpt-oss-120b"
    assert settings.active_fallback_model is None
    assert settings.openrouter_api_key is None

    with pytest.raises(ValidationError):
        load_settings({"LLM_PROVIDER": "groq", "GROQ_API_KEY": "your_groq_api_key_here"}, env_file=None)
    with pytest.raises(ValidationError):
        load_settings(
            {"LLM_PROVIDER": "groq", "GROQ_API_KEY": "gsk_mock_key_value", "GROQ_MODEL": "openai/gpt-oss-120b"},
            env_file=None,
        )

    captured: dict[str, object] = {}

    def _fake_litellm(**kwargs: object) -> object:
        captured.update(kwargs)
        return object()

    monkeypatch.setattr("support_system.agents.llm.LiteLlm", _fake_litellm)
    make_litellm_model(settings, response_schema=RouterOutputSchema)
    assert captured["model"] == "groq/openai/gpt-oss-120b"
    assert captured["num_retries"] == 0
    assert "extra_body" not in captured  # OpenRouter-only reasoning params stripped for Groq
    assert "response_format" in captured


def test_all_strict_json_schemas_list_every_property_and_keep_nullables() -> None:
    from support_system.agents.llm import build_strict_json_schema
    from support_system.agents.refund import RefundParamsSchema
    from support_system.agents.reviewer import ReviewerOutputSchema
    from support_system.agents.router import RouterOutputSchema

    for model_cls in (RouterOutputSchema, ReviewerOutputSchema, RefundParamsSchema):
        js = build_strict_json_schema(model_cls)
        assert js["type"] == "object"
        assert js["additionalProperties"] is False
        assert set(js["required"]) == set(js["properties"].keys())

    # Optional refund fields must still explicitly accept null so the model never invents one.
    refund_js = build_strict_json_schema(RefundParamsSchema)
    for opt_field in ("order_id", "order_item_id"):
        any_of = refund_js["properties"][opt_field]["anyOf"]
        assert any(branch.get("type") == "null" for branch in any_of)
    # Null values still validate cleanly in Pydantic.
    parsed = RefundParamsSchema.model_validate(
        {"order_id": None, "order_item_id": None, "is_damaged": False, "claim_freight": False, "reason": ""}
    )
    assert parsed.order_id is None
    assert parsed.order_item_id is None
