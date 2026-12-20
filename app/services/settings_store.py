from __future__ import annotations

import json
import os

from app.models import Setting

DEFAULT_CHAIN = [
    {
        "id": "gemini",
        "label": "Gemini free tier",
        "provider": "gemini",
        "model": "gemini/gemini-3.5-flash-lite",
        "api_key": "",
        "api_base": "",
        "enabled": True,
        "treat_as_free": True,
        "input_cost_per_million": 0,
        "output_cost_per_million": 0,
    },
    {
        "id": "groq",
        "label": "Groq free tier",
        "provider": "groq",
        "model": "groq/openai/gpt-oss-120b",
        "api_key": "",
        "api_base": "",
        "enabled": True,
        "treat_as_free": True,
        "input_cost_per_million": 0,
        "output_cost_per_million": 0,
    },
    {
        "id": "openrouter",
        "label": "OpenRouter free models",
        "provider": "openrouter",
        "model": "openrouter/openrouter/free",
        "api_key": "",
        "api_base": "",
        "enabled": True,
        "treat_as_free": True,
        "input_cost_per_million": 0,
        "output_cost_per_million": 0,
    },
    {
        "id": "paid",
        "label": "Your paid key (Gemini, Claude, Grok, or OpenAI)",
        "provider": "openai",
        "model": "gpt-4o-mini",
        "api_key": "",
        "api_base": "",
        "enabled": True,
        "treat_as_free": False,
        "input_cost_per_million": 0.15,
        "output_cost_per_million": 0.60,
    },
    {
        "id": "ollama",
        "label": "Local Ollama",
        "provider": "ollama",
        "model": "ollama/llama3.2",
        "api_key": "",
        "api_base": "http://127.0.0.1:11434",
        "enabled": True,
        "treat_as_free": True,
        "input_cost_per_million": 0,
        "output_cost_per_million": 0,
    },
]

SECRET_FIELDS = {
    "trademe_consumer_secret",
    "trademe_oauth_token_secret",
    "smtp_password",
    "google_maps_api_key",
}


def default_settings() -> dict:
    return {
        "trademe_consumer_key": "",
        "trademe_consumer_secret": "",
        "trademe_oauth_token": "",
        "trademe_oauth_token_secret": "",
        "google_maps_api_key": "",
        "fixture_mode": "never",
        "scrape_delay_seconds": 3,
        "scrape_max_pages": 20,
        "enrich_on_run": True,
        "smtp_host": os.environ.get("SMTP_HOST", "localhost"),
        "smtp_port": int(os.environ.get("SMTP_PORT", "1025")),
        "smtp_username": "",
        "smtp_password": "",
        "smtp_from": "kete@localhost",
        "smtp_starttls": False,
        "alert_email": os.environ.get("ALERT_EMAIL", "renter@example.com"),
        "ui_language": "en",
        "monthly_budget_usd": 0,
        "budget_warn_ratio": 0.8,
        "llm_cooldown_seconds": 900,
        "budget_warn_month": "",
        "budget_pause_month": "",
        "crime_csv_path": "",
        "llm_chain": DEFAULT_CHAIN,
    }


def get_settings(db) -> dict:
    data = default_settings()
    for row in db.query(Setting).all():
        try:
            data[row.key] = json.loads(row.value)
        except json.JSONDecodeError:
            data[row.key] = row.value
    # Auto-upgrade retired free models so fallback works out of the box
    for item in data.get("llm_chain") or []:
        if not isinstance(item, dict):
            continue
        if item.get("model") == "openrouter/google/gemma-2-9b-it:free":
            item["model"] = "openrouter/openrouter/free"
        elif item.get("model") == "groq/llama-3.3-70b-versatile":
            item["model"] = "groq/openai/gpt-oss-120b"
    return data


def seed_settings(db) -> None:
    existing = {row.key for row in db.query(Setting).all()}
    for key, value in default_settings().items():
        if key not in existing:
            db.add(Setting(key=key, value=json.dumps(value)))
    # One-time migration for upgrades from v1.2.x where scrape_max_pages defaulted to 1
    if "migrated_v13_pages" not in existing:
        pages_row = db.get(Setting, "scrape_max_pages")
        if pages_row is not None:
            try:
                if int(json.loads(pages_row.value)) == 1:
                    pages_row.value = json.dumps(20)
            except (ValueError, TypeError, json.JSONDecodeError):
                pages_row.value = json.dumps(20)
        db.add(Setting(key="migrated_v13_pages", value=json.dumps(True)))
    # One-time migration: switch old pre-v1.3 cached Police CSV (raw counts with retail)
    # back to the new bundled residential per-1,000 CSV (preserves custom user uploads).
    if "migrated_v13_crime" not in existing:
        csv_row = db.get(Setting, "crime_csv_path")
        if csv_row is not None:
            try:
                saved_path = str(json.loads(csv_row.value) or "").strip()
            except (ValueError, TypeError, json.JSONDecodeError):
                saved_path = ""
            if saved_path:
                from pathlib import Path
                from app.enrichment.crime import read_meta

                meta = read_meta(Path(saved_path))
                if meta.get("origin") != "upload" and meta.get("scoring_model") != "residential_per_1000":
                    csv_row.value = json.dumps("")
        db.add(Setting(key="migrated_v13_crime", value=json.dumps(True)))


def save_settings(db, values: dict) -> None:
    for key, value in values.items():
        payload = json.dumps(value)
        row = db.get(Setting, key)
        if row is None:
            db.add(Setting(key=key, value=payload))
        else:
            row.value = payload


def _mask(value: str) -> str:
    text = value or ""
    if not text:
        return ""
    tail = text[-4:] if len(text) > 4 else text
    return "••••" + tail


def public_settings(settings: dict) -> dict:
    out = dict(settings)
    for field in SECRET_FIELDS:
        raw = str(out.get(field) or "")
        out[field + "_set"] = bool(raw)
        out[field] = _mask(raw)
    chain = []
    for item in settings.get("llm_chain") or []:
        copy = dict(item)
        raw = str(copy.get("api_key") or "")
        copy["api_key_set"] = bool(raw)
        copy["api_key"] = _mask(raw)
        chain.append(copy)
    out["llm_chain"] = chain
    return out


def merge_settings(current: dict, patch: dict) -> dict:
    merged = dict(current)
    for key, value in patch.items():
        if key.endswith("_set") or key in {"api_key_set"}:
            continue
        if key in SECRET_FIELDS:
            if value in (None, "") or str(value).startswith("•"):
                continue
            if patch.get(key + "_clear"):
                merged[key] = ""
                continue
            merged[key] = value
            continue
        if key == "llm_chain":
            merged["llm_chain"] = _merge_chain(current.get("llm_chain") or [], value or [])
            continue
        merged[key] = value
    for key in list(patch):
        if key.endswith("_clear") and patch.get(key) and key[: -len("_clear")] in SECRET_FIELDS:
            merged[key[: -len("_clear")]] = ""
    if merged.get("fixture_mode") not in {"auto", "always", "never"}:
        merged["fixture_mode"] = "auto"
    try:
        merged["scrape_delay_seconds"] = max(1.0, float(merged.get("scrape_delay_seconds") or 3))
    except (TypeError, ValueError):
        merged["scrape_delay_seconds"] = 3
    try:
        raw_pages = merged.get("scrape_max_pages")
        if raw_pages in (None, ""):
            merged["scrape_max_pages"] = 0
        else:
            merged["scrape_max_pages"] = min(max(int(raw_pages), 0), 1000)
    except (TypeError, ValueError):
        merged["scrape_max_pages"] = 20
    try:
        merged["monthly_budget_usd"] = max(0.0, float(merged.get("monthly_budget_usd") or 0))
    except (TypeError, ValueError):
        merged["monthly_budget_usd"] = 0
    try:
        ratio = float(merged.get("budget_warn_ratio") or 0.8)
        merged["budget_warn_ratio"] = min(max(ratio, 0.1), 0.99)
    except (TypeError, ValueError):
        merged["budget_warn_ratio"] = 0.8
    try:
        merged["llm_cooldown_seconds"] = min(max(int(merged.get("llm_cooldown_seconds") or 900), 30), 86400)
    except (TypeError, ValueError):
        merged["llm_cooldown_seconds"] = 900
    try:
        merged["smtp_port"] = int(merged.get("smtp_port") or 1025)
    except (TypeError, ValueError):
        merged["smtp_port"] = 1025
    merged["enrich_on_run"] = bool(merged.get("enrich_on_run"))
    merged["smtp_starttls"] = bool(merged.get("smtp_starttls"))
    return merged


def _merge_chain(old: list, new: list) -> list:
    previous = {item.get("id"): item for item in old}
    cleaned = []
    for item in new:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        copy = dict(item)
        prior = previous.get(copy["id"]) or {}
        key = str(copy.get("api_key") or "")
        if copy.get("api_key_clear"):
            copy["api_key"] = ""
        elif key == "" or key.startswith("•"):
            copy["api_key"] = prior.get("api_key") or ""
        copy.pop("api_key_set", None)
        copy.pop("api_key_clear", None)
        copy["enabled"] = bool(copy.get("enabled", True))
        copy["treat_as_free"] = bool(copy.get("treat_as_free", False))
        copy["model"] = str(copy.get("model") or prior.get("model") or "")
        copy["provider"] = str(copy.get("provider") or prior.get("provider") or "")
        copy["api_base"] = str(copy.get("api_base") or "")
        copy["label"] = str(copy.get("label") or prior.get("label") or copy["id"])
        for money in ("input_cost_per_million", "output_cost_per_million"):
            try:
                copy[money] = float(copy.get(money) or 0)
            except (TypeError, ValueError):
                copy[money] = 0
        cleaned.append(copy)
    return cleaned or old
