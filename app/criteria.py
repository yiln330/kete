from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

EMPTY_CRITERIA = {
    "budget_min_weekly": None,
    "budget_max_weekly": None,
    "areas": [],
    "excluded_areas": [],
    "bedrooms_min": None,
    "bedrooms_max": None,
    "bathrooms_min": None,
    "parking_min": None,
    "property_types": [],
    "flood_risk_preference": "any",
    "safety_min_score": None,
    "subjective_notes": "",
    "commute_destination": "",
    "commute_mode": "transit",
    "commute_max_minutes": None,
}

FLOOD_PREFS = {"any", "avoid_high", "avoid_medium_and_high"}
COMMUTE_MODES = {"transit", "drive", "walk"}
FAVORITE_STATUSES = {"want_to_view", "viewed", "applied", "dropped"}
AUCKLAND = ZoneInfo("Pacific/Auckland")


def _num(value):
    if value is None or value == "":
        return None
    return float(value)


def _integ(value):
    if value is None or value == "":
        return None
    return int(float(value))


def clean_criteria(raw: dict | None, base: dict | None = None) -> dict:
    out = dict(EMPTY_CRITERIA if base is None else base)
    raw = raw or {}
    if "budget_min_weekly" in raw:
        out["budget_min_weekly"] = _num(raw.get("budget_min_weekly"))
    if "budget_max_weekly" in raw:
        out["budget_max_weekly"] = _num(raw.get("budget_max_weekly"))
    if "areas" in raw:
        areas = raw.get("areas") or []
        if isinstance(areas, str):
            areas = [part.strip() for part in areas.split(",")]
        cleaned_areas = []
        for area in areas:
            # Strip parenthetical qualifiers like "Auckland (Outside CBD)" so exact place matching never breaks.
            text = re.sub(r"\s*[\(（][^\)）]*[\)）]", "", str(area)).strip()
            if text and text not in cleaned_areas:
                cleaned_areas.append(text)
        out["areas"] = cleaned_areas
    if "excluded_areas" in raw:
        excluded = raw.get("excluded_areas") or []
        if isinstance(excluded, str):
            excluded = [part.strip() for part in excluded.split(",")]
        cleaned_excluded = []
        for area in excluded:
            text = re.sub(r"\s*[\(（][^\)）]*[\)）]", "", str(area)).strip()
            if text and text not in cleaned_excluded:
                cleaned_excluded.append(text)
        out["excluded_areas"] = cleaned_excluded
    if "bedrooms_min" in raw:
        out["bedrooms_min"] = _integ(raw.get("bedrooms_min"))
    if "bedrooms_max" in raw:
        out["bedrooms_max"] = _integ(raw.get("bedrooms_max"))
    if "bathrooms_min" in raw:
        out["bathrooms_min"] = _integ(raw.get("bathrooms_min"))
    if "parking_min" in raw:
        out["parking_min"] = _integ(raw.get("parking_min"))
    if "property_types" in raw:
        types = raw.get("property_types") or []
        if isinstance(types, str):
            types = [part.strip() for part in types.split(",")]
        from app.normalize import norm_property_type

        out["property_types"] = [norm_property_type(item) for item in types if norm_property_type(item)]
    if "flood_risk_preference" in raw:
        pref = raw.get("flood_risk_preference") or "any"
        out["flood_risk_preference"] = pref if pref in FLOOD_PREFS else "any"
    if "safety_min_score" in raw:
        smin = _integ(raw.get("safety_min_score"))
        out["safety_min_score"] = smin if (smin is not None and 1 <= smin <= 5) else None
    if "subjective_notes" in raw:
        out["subjective_notes"] = str(raw.get("subjective_notes") or "").strip()
    if "commute_destination" in raw:
        out["commute_destination"] = str(raw.get("commute_destination") or "").strip()[:240]
    if "commute_mode" in raw:
        mode = str(raw.get("commute_mode") or "transit").strip().lower()
        out["commute_mode"] = mode if mode in COMMUTE_MODES else "transit"
    if "commute_max_minutes" in raw:
        mins = _integ(raw.get("commute_max_minutes"))
        out["commute_max_minutes"] = mins if (mins is not None and mins > 0) else None
    return out


def suggest_name(criteria: dict) -> str:
    parts: list[str] = []
    areas = ", ".join(criteria.get("areas") or []) or "NZ"
    parts.append(areas)
    bmin = criteria.get("budget_min_weekly")
    bmax = criteria.get("budget_max_weekly")
    if bmin and bmax:
        parts.append(f"${bmin:g}-${bmax:g}")
    elif bmax:
        parts.append(f"≤${bmax:g}")
    elif bmin:
        parts.append(f"≥${bmin:g}")
    dest = (criteria.get("commute_destination") or "").strip()
    mins = criteria.get("commute_max_minutes")
    if dest and mins:
        short_dest = dest.split(",")[0].strip()
        parts.append(f"≤{mins}m → {short_dest}")
    beds = criteria.get("bedrooms_min")
    if beds is not None:
        parts.append(f"{beds}+bd")
    park = criteria.get("parking_min")
    if park is not None and park > 0:
        parts.append(f"{park}+pk")
    return " · ".join(parts)[:200]


def is_auto_name(name: str | None, criteria: dict) -> bool:
    clean = (name or "").strip()
    if not clean:
        return True
    if clean == suggest_name(criteria):
        return True
    # Also recognise legacy auto-generated names ("Auckland · Any beds · ≤ $500/wk")
    areas = ", ".join(criteria.get("areas") or []) or "Anywhere in NZ"
    beds = criteria.get("bedrooms_min")
    bed_bit = f"{beds} bed" if beds is not None else "Any beds"
    budget = criteria.get("budget_max_weekly")
    money = f"≤ ${budget:g}/wk" if budget else "Any budget"
    return clean == f"{areas} · {bed_bit} · {money}"[:200]


def clamp_interval(minutes) -> int:
    try:
        value = int(minutes)
    except (TypeError, ValueError):
        value = 1440
    return min(max(value, 15), 60 * 24 * 30)


def clamp_hour(value):
    if value is None or value == "":
        return None
    hour = int(value)
    if hour < 0 or hour > 23:
        raise ValueError("preferred hour must be between 0 and 23")
    return hour


def compute_next_run(interval_minutes: int, preferred_hour: int | None, now: datetime | None = None) -> datetime:
    now = now or datetime.utcnow()
    interval = clamp_interval(interval_minutes)
    if preferred_hour is not None and interval >= 1440:
        local = now.replace(tzinfo=timezone.utc).astimezone(AUCKLAND)
        candidate = local.replace(hour=int(preferred_hour), minute=0, second=0, microsecond=0)
        if candidate <= local:
            candidate += timedelta(days=1)
        return candidate.astimezone(timezone.utc).replace(tzinfo=None)
    return now + timedelta(minutes=interval)


def auckland_now(now: datetime | None = None) -> datetime:
    now = now or datetime.utcnow()
    aware = now.replace(tzinfo=timezone.utc) if now.tzinfo is None else now
    return aware.astimezone(AUCKLAND)
