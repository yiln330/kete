from __future__ import annotations

from app.normalize import norm_place

VISIBLE_STAGE2 = {
    "not_needed",
    "pass",
    "skipped_no_provider",
    "skipped_budget",
    "pending",
}

_EXCLUDED_AREA_ALIASES = {
    "cbd": ("city centre", "auckland central", "auckland cbd"),
    "auckland cbd": ("city centre", "auckland central", "auckland cbd"),
    "city centre": ("city centre", "auckland central", "auckland cbd"),
    "auckland city centre": ("city centre", "auckland central", "auckland cbd"),
}


def passes_hard_filters(prop, criteria: dict) -> bool:
    """Stage 1. Code only: budget, area, rooms, parking, type, flood preference.

    Missing rent or property type does not reject a listing. A missing bedroom
    count does, when the search asked for one, because the hard condition
    cannot be confirmed.
    """
    rent = _attr(prop, "rent_weekly")
    budget_max = criteria.get("budget_max_weekly")
    budget_min = criteria.get("budget_min_weekly")
    if budget_max is not None and rent is not None and float(rent) > float(budget_max) + 0.01:
        return False
    if budget_min is not None and rent is not None and float(rent) < float(budget_min) - 0.01:
        return False

    areas = [norm_place(area) for area in (criteria.get("areas") or []) if str(area).strip()]
    if areas:
        blob = norm_place(
            " ".join(
                [
                    str(_attr(prop, "suburb") or ""),
                    str(_attr(prop, "city") or ""),
                    str(_attr(prop, "region") or ""),
                    str(_attr(prop, "address") or _attr(prop, "address_display") or ""),
                    str(_attr(prop, "title") or ""),
                ]
            )
        )
        if not any(area in blob for area in areas):
            return False

    excluded_raw = [norm_place(area) for area in (criteria.get("excluded_areas") or []) if str(area).strip()]
    if excluded_raw:
        excluded_terms: set[str] = set()
        for term in excluded_raw:
            excluded_terms.add(term)
            for alias in _EXCLUDED_AREA_ALIASES.get(term, ()):
                excluded_terms.add(alias)
        excl_blob = norm_place(
            " ".join(
                [
                    str(_attr(prop, "suburb") or ""),
                    str(_attr(prop, "address") or _attr(prop, "address_display") or ""),
                    str(_attr(prop, "title") or ""),
                ]
            )
        )
        if any(term and term in excl_blob for term in excluded_terms):
            return False

    bedrooms = _attr(prop, "bedrooms")
    if criteria.get("bedrooms_min") is not None:
        if bedrooms is None or int(bedrooms) < int(criteria["bedrooms_min"]):
            return False
    if criteria.get("bedrooms_max") is not None:
        if bedrooms is None or int(bedrooms) > int(criteria["bedrooms_max"]):
            return False

    bathrooms = _attr(prop, "bathrooms")
    if criteria.get("bathrooms_min") is not None:
        if bathrooms is None or float(bathrooms) + 1e-9 < float(criteria["bathrooms_min"]):
            return False

    parking = _attr(prop, "parking")
    if criteria.get("parking_min") is not None:
        if parking is None or int(parking) < int(criteria["parking_min"]):
            return False

    wanted = [item for item in (criteria.get("property_types") or []) if item]
    ptype = (str(_attr(prop, "property_type") or "")).lower()
    if wanted and ptype and ptype not in wanted:
        return False

    flood = (str(_attr(prop, "flood_risk") or "unknown")).lower()
    preference = criteria.get("flood_risk_preference") or "any"
    if preference == "avoid_high" and flood == "high":
        return False
    if preference == "avoid_medium_and_high" and flood in {"medium", "high"}:
        return False
    return True


def stage2_visible(status: str, include_rejected: bool = False) -> bool:
    if status in {"fail", "error"}:
        return include_rejected
    return status in VISIBLE_STAGE2 or not status


def _attr(obj, name):
    if isinstance(obj, dict):
        return obj.get(name)
    return getattr(obj, name, None)
