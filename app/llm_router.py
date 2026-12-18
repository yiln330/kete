from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta

RETRYABLE_STATUS = {401, 403, 408, 409, 429}


class ProviderError(Exception):
    def __init__(self, status: int | None, message: str, retry_after: int | None = None):
        super().__init__(message)
        self.status_code = status
        self.retry_after = retry_after


class AllProvidersFailed(Exception):
    def __init__(self, attempts: list["Attempt"]):
        self.attempts = attempts
        super().__init__("every configured model is cooling down or returned an error")


@dataclass
class Attempt:
    provider_id: str
    status: int | None
    error: str
    cooled: bool = False


@dataclass
class RouteSuccess:
    provider_id: str
    model: str
    response: object
    attempts: list[Attempt] = field(default_factory=list)


def status_from_exception(exc: BaseException) -> int | None:
    if isinstance(exc, ProviderError) and exc.status_code:
        return exc.status_code
    for attr in ("status_code", "status"):
        value = getattr(exc, attr, None)
        if isinstance(value, int):
            return value
    response = getattr(exc, "response", None)
    code = getattr(response, "status_code", None)
    if isinstance(code, int):
        return code
    text = str(exc)
    match = re.search(r"\b(400|401|403|408|409|429|500|502|503|504)\b", text)
    if match:
        return int(match.group(1))
    lowered = f"{type(exc).__name__} {text}".lower()
    if "timeout" in lowered:
        return 408
    if "connection" in lowered or "connecterror" in lowered:
        return 503
    return None


def is_retryable(status: int | None) -> bool:
    if status is None:
        return True
    if status in RETRYABLE_STATUS or status >= 500:
        return True
    return False


def route_completion(
    providers: list[dict],
    call,
    cooldowns: dict[str, datetime],
    now: datetime,
    default_cooldown_s: int = 900,
) -> RouteSuccess:
    """Try providers in order. 429, 5xx, auth failures, and timeouts cool down
    and fall through. A 400 (bad request) is not retried on the next provider.
    `cooldowns` maps provider id to the UTC time it becomes available again.
    """
    attempts: list[Attempt] = []
    saw_ready = False
    for provider in providers:
        provider_id = provider["id"]
        until = cooldowns.get(provider_id)
        if until and until > now:
            attempts.append(Attempt(provider_id, None, "cooling down"))
            continue
        saw_ready = True
        try:
            response = call(provider)
        except Exception as exc:
            status = status_from_exception(exc)
            if not is_retryable(status):
                raise
            delay = default_cooldown_s
            retry_after = getattr(exc, "retry_after", None)
            if isinstance(retry_after, (int, float)) and retry_after > 0:
                delay = int(retry_after)
            cooldowns[provider_id] = now + timedelta(seconds=delay)
            attempts.append(Attempt(provider_id, status, str(exc)[:300], cooled=True))
            continue
        return RouteSuccess(provider_id, str(provider.get("model") or ""), response, attempts)
    if not saw_ready:
        raise AllProvidersFailed(attempts or [Attempt("*", None, "all providers are cooling down")])
    raise AllProvidersFailed(attempts)


def litellm_complete(provider: dict, messages: list[dict], tools: list | None = None):
    """One LiteLLM Router deployment per attempt. Fallback order lives in route_completion."""
    os.environ.setdefault("LITELLM_TELEMETRY", "False")
    os.environ.setdefault("LITELLM_LOG", "ERROR")
    import litellm
    from litellm import Router

    litellm.telemetry = False
    litellm.suppress_debug_info = True
    params: dict = {"model": provider["model"]}
    if provider.get("api_key"):
        params["api_key"] = provider["api_key"]
    if provider.get("api_base"):
        params["api_base"] = provider["api_base"]
    timeout_s = int(provider.get("timeout") or 35)
    params["timeout"] = timeout_s
    router = Router(
        model_list=[{"model_name": provider["id"], "litellm_params": params}],
        num_retries=0,
        timeout=timeout_s,
        allowed_fails=1,
        cooldown_time=int(provider.get("cooldown_time") or 60),
    )
    kwargs: dict = {"model": provider["id"], "messages": messages, "timeout": timeout_s}
    if tools:
        kwargs["tools"] = tools
        kwargs["tool_choice"] = "auto"
    try:
        return router.completion(**kwargs)
    except Exception as exc:
        raise ProviderError(status_from_exception(exc), str(exc)[:500]) from exc
