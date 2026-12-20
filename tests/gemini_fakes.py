"""Mock Gemini requests via the same OpenAI-compatible SDK types used in production."""

from types import SimpleNamespace
from unittest.mock import Mock

import httpx2
import openai
import pytest

from app.core.ai_services import OpenAIProvider

MODEL = "gemini-2.5-flash"
LITE = "gemini-3.1-flash-lite"


def error(
    status: int = 429,
    message: str = "quota exceeded",
    body: object = None,
    headers: dict[str, str] | None = None,
    *,
    url: str = "https://example.test",
) -> openai.APIStatusError:
    response = httpx2.Response(status, request=httpx2.Request("POST", url), headers=headers)
    return openai.APIStatusError(message, response=response, body=body)


def provider(
    monkeypatch: pytest.MonkeyPatch,
    outcomes: list[Exception | None],
    models: list[str] | None = None,
    enabled: bool = True,
    name: str = "gemini",
) -> tuple[OpenAIProvider, list[str]]:
    calls: list[str] = []

    def send(*, model: str, **kwargs: object) -> SimpleNamespace:
        calls.append(model)
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return SimpleNamespace(
            usage=SimpleNamespace(prompt_tokens=7, completion_tokens=3),
            choices=[
                SimpleNamespace(
                    finish_reason="stop", message=SimpleNamespace(content="ok", refusal=None)
                )
            ],
        )

    fake = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=send)))
    monkeypatch.setattr(openai, "OpenAI", Mock(return_value=fake))
    return OpenAIProvider(
        ["key-one", "key-two"],
        models or [MODEL, LITE],
        rate_limit_provider=name,
        gemini_free_tier=enabled,
    ), calls
