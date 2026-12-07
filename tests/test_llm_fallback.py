from datetime import datetime, timedelta

import pytest

from app.llm_router import AllProvidersFailed, ProviderError, is_retryable, route_completion


def _providers():
    return [
        {"id": "gemini", "model": "gemini/gemini-2.0-flash"},
        {"id": "openrouter", "model": "openrouter/google/gemma-2-9b-it:free"},
        {"id": "groq", "model": "groq/llama-3.3-70b-versatile"},
    ]


def test_429_then_500_falls_through_and_sets_cooldown():
    now = datetime(2026, 12, 4, 1, 0, 0)
    seen = []

    def call(provider):
        seen.append(provider["id"])
        if provider["id"] == "gemini":
            raise ProviderError(429, "rate limit", retry_after=120)
        if provider["id"] == "openrouter":
            raise ProviderError(503, "unavailable")
        return {"ok": True, "model": provider["model"]}

    cooldowns = {}
    result = route_completion(_providers(), call, cooldowns, now, default_cooldown_s=900)
    assert result.provider_id == "groq"
    assert [item.provider_id for item in result.attempts] == ["gemini", "openrouter"]
    assert cooldowns["gemini"] == now + timedelta(seconds=120)
    assert cooldowns["openrouter"] == now + timedelta(seconds=900)
    assert seen == ["gemini", "openrouter", "groq"]


def test_cooling_provider_is_skipped():
    now = datetime(2026, 12, 4, 2, 0, 0)
    cooldowns = {"gemini": now + timedelta(minutes=5)}

    def call(provider):
        assert provider["id"] != "gemini"
        return {"ok": True}

    result = route_completion(_providers()[:2], call, cooldowns, now)
    assert result.provider_id == "openrouter"
    assert result.attempts[0].error == "cooling down"


def test_all_cooling_or_failing_raises():
    now = datetime(2026, 12, 4, 3, 0, 0)
    cooldowns = {item["id"]: now + timedelta(minutes=1) for item in _providers()}
    with pytest.raises(AllProvidersFailed):
        route_completion(_providers(), lambda _provider: {"ok": True}, cooldowns, now)


def test_bad_request_does_not_fall_through():
    now = datetime(2026, 12, 4, 4, 0, 0)

    def call(provider):
        raise ProviderError(400, "bad prompt")

    with pytest.raises(ProviderError):
        route_completion(_providers(), call, {}, now)
    assert is_retryable(429)
    assert is_retryable(500)
    assert not is_retryable(400)


def test_litellm_router_is_constructed(monkeypatch):
    captured = {}

    class FakeRouter:
        def __init__(self, **kwargs):
            captured["init"] = kwargs

        def completion(self, **kwargs):
            captured["completion"] = kwargs
            return {"choices": [{"message": {"content": "ok"}}], "usage": {"prompt_tokens": 3, "completion_tokens": 4}}

    import litellm

    monkeypatch.setattr(litellm, "Router", FakeRouter)
    monkeypatch.setattr(litellm, "telemetry", False, raising=False)
    from app.llm_router import litellm_complete

    litellm_complete(
        {"id": "gemini", "model": "gemini/gemini-2.0-flash", "api_key": "test-key"},
        [{"role": "user", "content": "hi"}],
    )
    assert captured["init"]["model_list"][0]["model_name"] == "gemini"
    assert captured["init"]["model_list"][0]["litellm_params"]["model"] == "gemini/gemini-2.0-flash"
    assert captured["completion"]["model"] == "gemini"
    assert captured["init"]["num_retries"] == 0
