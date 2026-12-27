"""Configuration loading and validation for the support resolution system."""

from __future__ import annotations

import os
from datetime import date
from pathlib import Path
from typing import Literal, Mapping

from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator

PLACEHOLDER_KEY = "your_openrouter_api_key_here"
GROQ_PLACEHOLDER_KEY = "your_groq_api_key_here"


class Settings(BaseModel):
    """Validated application configuration loaded from environment / `.env`."""

    model_config = ConfigDict(frozen=True)

    llm_provider: Literal["openrouter", "groq"] = "openrouter"

    openrouter_api_key: SecretStr | None = None
    openrouter_model: str = "openrouter/nvidia/nemotron-3.5-super-vl:free"
    openrouter_fallback_model: str | None = "openrouter/openrouter/free"

    groq_api_key: SecretStr | None = None
    groq_model: str = "groq/openai/gpt-oss-120b"
    groq_fallback_model: str | None = None

    app_env: Literal["development", "test", "production"] = "development"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    database_path: Path = Path("data/processed/store.sqlite")
    brl_to_inr_rate: float = Field(default=16.0, gt=0)
    refund_approval_threshold_inr: float = Field(default=5000.0, gt=0)
    demo_today: date = date(2018, 9, 1)

    escalation_a2a_url: str = "http://127.0.0.1:8001"
    internal_s2s_token: SecretStr = SecretStr("dev-local-s2s-token")
    approver_username: str | None = None
    approver_password_hash: SecretStr | None = None
    ui_mock_mode: bool = False

    @field_validator("openrouter_api_key")
    @classmethod
    def validate_openrouter_key(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None:
            return None
        raw = value.get_secret_value().strip()
        if not raw or raw == PLACEHOLDER_KEY:
            return None
        return SecretStr(raw)

    @field_validator("groq_api_key")
    @classmethod
    def validate_groq_key(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None:
            return None
        raw = value.get_secret_value().strip()
        if not raw or raw == GROQ_PLACEHOLDER_KEY:
            return None
        return SecretStr(raw)

    @field_validator("groq_model")
    @classmethod
    def validate_groq_model(cls, value: str) -> str:
        model = value.strip()
        if not model.startswith("groq/"):
            raise ValueError("GROQ_MODEL must start with 'groq/'.")
        return model

    @field_validator("groq_fallback_model")
    @classmethod
    def validate_groq_fallback_model(cls, value: str | None) -> str | None:
        if value is None:
            return None
        model = value.strip()
        if not model:
            return None
        if not model.startswith("groq/"):
            raise ValueError("GROQ_FALLBACK_MODEL must start with 'groq/'.")
        return model

    @model_validator(mode="after")
    def validate_active_provider_key(self) -> "Settings":
        if self.llm_provider == "openrouter" and self.openrouter_api_key is None:
            raise ValueError("OPENROUTER_API_KEY must be set to a real key (not empty or placeholder).")
        if self.llm_provider == "groq" and self.groq_api_key is None:
            raise ValueError("GROQ_API_KEY must be set to a real key (not empty or placeholder).")
        return self

    @property
    def active_model(self) -> str:
        return self.groq_model if self.llm_provider == "groq" else self.openrouter_model

    @property
    def active_fallback_model(self) -> str | None:
        return self.groq_fallback_model if self.llm_provider == "groq" else self.openrouter_fallback_model

    @field_validator("openrouter_model")
    @classmethod
    def validate_primary_model(cls, value: str) -> str:
        model = value.strip()
        if not model.startswith("openrouter/"):
            raise ValueError("OPENROUTER_MODEL must start with 'openrouter/'.")
        return model

    @field_validator("openrouter_fallback_model")
    @classmethod
    def validate_fallback_model(cls, value: str | None) -> str | None:
        if value is None:
            return None
        model = value.strip()
        if not model:
            return None
        if not model.startswith("openrouter/"):
            raise ValueError("OPENROUTER_FALLBACK_MODEL must start with 'openrouter/'.")
        return model

    @field_validator("escalation_a2a_url")
    @classmethod
    def validate_a2a_url(cls, value: str) -> str:
        url = value.strip().rstrip("/")
        if not (url.startswith("http://") or url.startswith("https://")):
            raise ValueError("ESCALATION_A2A_URL must start with 'http://' or 'https://'.")
        return url


def load_settings(
    env: Mapping[str, str] | None = None,
    *,
    env_file: str | Path | None = ".env",
) -> Settings:
    """Load and validate Settings from `.env` + environment variables (or an explicit mapping)."""
    if env is None:
        if env_file is not None:
            load_dotenv(dotenv_path=env_file, override=False)
        source: Mapping[str, str] = os.environ
    else:
        source = env

    data: dict[str, object] = {}

    optional_map = {
        "LLM_PROVIDER": "llm_provider",
        "OPENROUTER_API_KEY": "openrouter_api_key",
        "OPENROUTER_MODEL": "openrouter_model",
        "OPENROUTER_FALLBACK_MODEL": "openrouter_fallback_model",
        "GROQ_API_KEY": "groq_api_key",
        "GROQ_MODEL": "groq_model",
        "GROQ_FALLBACK_MODEL": "groq_fallback_model",
        "APP_ENV": "app_env",
        "LOG_LEVEL": "log_level",
        "DATABASE_PATH": "database_path",
        "BRL_TO_INR_RATE": "brl_to_inr_rate",
        "REFUND_APPROVAL_THRESHOLD_INR": "refund_approval_threshold_inr",
        "DEMO_TODAY": "demo_today",
        "ESCALATION_A2A_URL": "escalation_a2a_url",
        "INTERNAL_S2S_TOKEN": "internal_s2s_token",
        "APPROVER_USERNAME": "approver_username",
        "APPROVER_PASSWORD_HASH": "approver_password_hash",
        "UI_MOCK_MODE": "ui_mock_mode",
    }
    for env_key, field_name in optional_map.items():
        if env_key in source and source[env_key] != "":
            data[field_name] = source[env_key]
        elif env_key in ("OPENROUTER_FALLBACK_MODEL", "GROQ_FALLBACK_MODEL") and env_key in source:
            data[field_name] = None

    return Settings.model_validate(data)
