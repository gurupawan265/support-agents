"""Shared LLM helpers: prompt-injection framing, strict JSON schema parsing, and LiteLLM factory."""

from __future__ import annotations

import json
import os
from typing import Any, TypeVar

from google.adk.models.lite_llm import LiteLlm
from pydantic import BaseModel, ValidationError

from support_system.config import Settings

MAX_UNTRUSTED_CHARS = 2000

SchemaT = TypeVar("SchemaT", bound=BaseModel)


def sanitize_untrusted(text: str, *, max_chars: int = MAX_UNTRUSTED_CHARS) -> str:
    """Wrap untrusted user/RAG/review text in explicit delimiters to resist prompt injection."""
    cleaned = (text or "").replace("</untrusted_input>", "[removed-tag]").strip()
    if len(cleaned) > max_chars:
        cleaned = cleaned[:max_chars] + "... [truncated]"
    return f"<untrusted_input>\n{cleaned}\n</untrusted_input>"


def parse_strict_json(raw_text: str, schema: type[SchemaT]) -> SchemaT | None:
    """Parse ONLY a complete JSON object string and validate strictly against `schema`.

    Never searches for substrings inside prose, preventing echoed user-input JSON
    from being accepted as agent control output.
    """
    if not raw_text:
        return None
    stripped = raw_text.strip()
    if not (stripped.startswith("{") and stripped.endswith("}")):
        return None
    try:
        payload = json.loads(stripped)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict):
        return None
    try:
        return schema.model_validate(payload)
    except ValidationError:
        return None


def split_event_parts(event: Any) -> tuple[list[str], list[str]]:
    """Separate an ADK event's parts into `(thought_parts, text_parts)`. Never logs secrets."""
    thoughts: list[str] = []
    texts: list[str] = []
    content = getattr(event, "content", None)
    parts = getattr(content, "parts", None) or []
    for part in parts:
        part_text = getattr(part, "text", None)
        if not part_text:
            continue
        if bool(getattr(part, "thought", False)):
            thoughts.append(part_text)
        else:
            texts.append(part_text)
    return thoughts, texts


def _enforce_strict_object_schema(node: Any) -> Any:
    """Recursively enforce `additionalProperties: False` and all keys in `required`.

    Preserves `anyOf` containing `{"type": "null"}` so optional fields remain nullable
    and the model never has to invent a value.
    """
    if isinstance(node, dict):
        result = {k: _enforce_strict_object_schema(v) for k, v in node.items()}
        props = result.get("properties")
        if result.get("type") == "object" and isinstance(props, dict):
            result["additionalProperties"] = False
            result["required"] = list(props.keys())
        return result
    if isinstance(node, list):
        return [_enforce_strict_object_schema(item) for item in node]
    return node


def build_strict_json_schema(schema: type[BaseModel]) -> dict[str, Any]:
    """Build a strict JSON Schema compatible with both Groq and OpenRouter."""
    return _enforce_strict_object_schema(schema.model_json_schema())


def make_litellm_model(
    settings: Settings,
    *,
    use_fallback: bool = False,
    response_schema: type[BaseModel] | None = None,
    disable_reasoning_output: bool = True,
    num_retries: int = 0,
) -> LiteLlm:
    """Build a `LiteLlm` wrapper for either OpenRouter or Groq.

    `num_retries=0` disables hidden LiteLLM internal HTTP retries so every single
    HTTP attempt is explicitly visible and counted by our request cap / budget tracker.
    OpenRouter-only parameters (`extra_body.reasoning`, `extra_body.include_reasoning`)
    are NEVER sent to Groq.
    """
    kwargs: dict[str, Any] = {"num_retries": num_retries}
    if settings.llm_provider == "groq":
        if settings.groq_api_key is None:
            raise ValueError("GROQ_API_KEY is required when llm_provider='groq'.")
        os.environ["GROQ_API_KEY"] = settings.groq_api_key.get_secret_value()
        model_name = (
            settings.groq_fallback_model
            if (use_fallback and settings.groq_fallback_model)
            else settings.groq_model
        )
    else:
        if settings.openrouter_api_key is None:
            raise ValueError("OPENROUTER_API_KEY is required when llm_provider='openrouter'.")
        os.environ["OPENROUTER_API_KEY"] = settings.openrouter_api_key.get_secret_value()
        model_name = (
            settings.openrouter_fallback_model
            if (use_fallback and settings.openrouter_fallback_model)
            else settings.openrouter_model
        )
        if disable_reasoning_output:
            kwargs["extra_body"] = {
                "reasoning": {"effort": "low"},
                "include_reasoning": False,
            }
    if response_schema is not None:
        kwargs["response_format"] = {
            "type": "json_schema",
            "json_schema": {
                "name": response_schema.__name__,
                "strict": True,
                "schema": build_strict_json_schema(response_schema),
            },
        }
    return LiteLlm(model=model_name, **kwargs)
