from __future__ import annotations

import logging
import socket
from datetime import datetime, timezone
from urllib.parse import urlparse

from app.budget import decide_budget, estimate_cost
from app.criteria import auckland_now
from app.llm_router import AllProvidersFailed, litellm_complete, route_completion
from app.models import LlmCall, ProviderCooldown
from app.services.mailer import budget_email, send_email
from app.services.settings_store import get_settings, save_settings

log = logging.getLogger("kete.llm")


def ollama_reachable(api_base: str) -> bool:
    parsed = urlparse(api_base or "http://127.0.0.1:11434")
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 11434
    try:
        with socket.create_connection((host, port), timeout=0.4):
            return True
    except OSError:
        return False


def ready_providers(chain: list[dict]) -> list[dict]:
    ready = []
    for item in chain or []:
        if not item.get("enabled", True):
            continue
        if item.get("provider") == "ollama" or str(item.get("model") or "").startswith("ollama/"):
            if ollama_reachable(item.get("api_base") or "http://127.0.0.1:11434"):
                ready.append(item)
            continue
        if (item.get("api_key") or "").strip():
            ready.append(item)
    return ready


def load_cooldowns(db, now: datetime | None = None) -> dict[str, datetime]:
    now = now or datetime.utcnow()
    found = {}
    for row in db.query(ProviderCooldown).all():
        if row.until and row.until > now:
            found[row.provider] = row.until
    return found


def save_cooldowns(db, cooldowns: dict[str, datetime], now: datetime) -> None:
    for provider, until in cooldowns.items():
        if until <= now:
            continue
        row = db.get(ProviderCooldown, provider)
        if row is None:
            db.add(ProviderCooldown(provider=provider, until=until, reason="429/5xx fallback"))
        else:
            row.until = until
            row.reason = "429/5xx fallback"


def month_spend(db, now: datetime | None = None) -> float:
    local = auckland_now(now)
    start_local = local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    if start_local.month == 12:
        next_local = start_local.replace(year=start_local.year + 1, month=1)
    else:
        next_local = start_local.replace(month=start_local.month + 1)
    start = start_local.astimezone(timezone.utc).replace(tzinfo=None)
    end = next_local.astimezone(timezone.utc).replace(tzinfo=None)
    rows = (
        db.query(LlmCall)
        .filter(LlmCall.created_at >= start, LlmCall.created_at < end, LlmCall.status == "ok")
        .all()
    )
    return float(sum(row.cost_usd or 0 for row in rows))


def sync_budget(db, settings: dict, now: datetime | None = None) -> dict:
    now = now or datetime.utcnow()
    spend = month_spend(db, now)
    month_key = auckland_now(now).strftime("%Y-%m")
    decision = decide_budget(
        spend,
        settings.get("monthly_budget_usd") or 0,
        settings.get("budget_warn_ratio") or 0.8,
        warn_sent=(settings.get("budget_warn_month") == month_key),
        pause_sent=(settings.get("budget_pause_month") == month_key),
    )
    changed = False
    if decision.warn:
        settings["budget_warn_month"] = month_key
        changed = True
        _notify(settings, "warn", spend)
    if decision.pause_notice:
        settings["budget_pause_month"] = month_key
        changed = True
        _notify(settings, "pause", spend)
    if changed:
        save_settings(
            db,
            {
                "budget_warn_month": settings.get("budget_warn_month") or "",
                "budget_pause_month": settings.get("budget_pause_month") or "",
            },
        )
    settings["_budget"] = {
        "spend_usd": round(spend, 6),
        "cap_usd": float(settings.get("monthly_budget_usd") or 0),
        "stage2_paused": decision.paused,
        "allow_stage2": decision.allow_stage2,
    }
    return settings["_budget"]


def _notify(settings: dict, kind: str, spend: float) -> None:
    try:
        subject, body = budget_email(
            kind,
            spend,
            float(settings.get("monthly_budget_usd") or 0),
            settings.get("ui_language") or "en",
        )
        send_email(settings, subject, body)
    except Exception:
        log.warning("budget email failed", exc_info=True)


def response_text(response) -> tuple[str, list[dict], int, int]:
    if isinstance(response, dict):
        message = response["choices"][0]["message"]
        content = message.get("content") or ""
        raw_tools = message.get("tool_calls") or []
        usage = response.get("usage") or {}
        prompt = int(usage.get("prompt_tokens") or 0)
        completion = int(usage.get("completion_tokens") or 0)
    else:
        message = response.choices[0].message
        content = message.content or ""
        raw_tools = getattr(message, "tool_calls", None) or []
        usage = getattr(response, "usage", None)
        prompt = int(getattr(usage, "prompt_tokens", 0) or 0)
        completion = int(getattr(usage, "completion_tokens", 0) or 0)
    tools = []
    for index, tool in enumerate(raw_tools):
        if isinstance(tool, dict):
            function = tool.get("function") or {}
            tools.append(
                {
                    "id": tool.get("id") or f"call_{index}",
                    "name": function.get("name") or tool.get("name"),
                    "arguments": function.get("arguments") or tool.get("arguments") or "{}",
                }
            )
        else:
            function = tool.function
            tools.append(
                {
                    "id": getattr(tool, "id", None) or f"call_{index}",
                    "name": function.name,
                    "arguments": function.arguments or "{}",
                }
            )
    return content or "", tools, prompt, completion


def complete_messages(db, settings: dict, messages: list[dict], purpose: str, tools: list | None = None) -> dict:
    providers = ready_providers(settings.get("llm_chain") or [])
    if not providers:
        raise AllProvidersFailed([])
    now = datetime.utcnow()
    cooldowns = load_cooldowns(db, now)

    def call(provider):
        return litellm_complete(provider, messages, tools)

    try:
        success = route_completion(
            providers,
            call,
            cooldowns,
            now,
            int(settings.get("llm_cooldown_seconds") or 900),
        )
    except AllProvidersFailed:
        save_cooldowns(db, cooldowns, now)
        db.flush()
        raise
    save_cooldowns(db, cooldowns, now)
    content, tool_calls, prompt_tokens, completion_tokens = response_text(success.response)
    provider = next(item for item in providers if item["id"] == success.provider_id)
    cost = estimate_cost(provider, prompt_tokens, completion_tokens)
    db.add(
        LlmCall(
            provider=success.provider_id,
            model=success.model,
            purpose=purpose,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cost_usd=cost,
            status="ok",
        )
    )
    db.flush()
    sync_budget(db, settings, now)
    return {
        "content": content,
        "tool_calls": tool_calls,
        "provider": success.provider_id,
        "model": success.model,
        "cost_usd": cost,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
    }


def stage2_allowed(db, settings: dict) -> bool:
    budget = sync_budget(db, settings)
    return bool(budget["allow_stage2"])
