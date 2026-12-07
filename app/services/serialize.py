from __future__ import annotations

import json

from app.models import Favorite, Listing, Property, SavedSearch, SearchMatch, SearchRun


def loads(text, fallback):
    try:
        return json.loads(text or "")
    except (json.JSONDecodeError, TypeError):
        return fallback


def listing_dict(row: Listing) -> dict:
    return {
        "id": row.id,
        "source": row.source,
        "source_label": "Trade Me" if row.source == "trademe" else "realestate.co.nz",
        "acquisition": row.acquisition,
        "fixture": bool(row.fixture),
        "external_id": row.external_id,
        "url": row.url,
        "title": row.title,
        "address": row.address_raw,
        "suburb": row.suburb,
        "city": row.city,
        "bedrooms": row.bedrooms,
        "bathrooms": row.bathrooms,
        "parking": row.parking,
        "rent_weekly": row.rent_weekly,
        "property_type": row.property_type,
        "description": row.description,
        "photos": loads(row.photos, []),
        "last_seen_at": _iso(row.last_seen_at),
    }


def property_dict(row: Property, listings: list[Listing] | None = None) -> dict:
    listings = listings or []
    return {
        "id": row.id,
        "address": row.address_display,
        "suburb": row.suburb,
        "city": row.city,
        "region": row.region,
        "bedrooms": row.bedrooms,
        "bathrooms": row.bathrooms,
        "parking": row.parking,
        "rent_weekly": row.rent_weekly,
        "property_type": row.property_type,
        "title": row.title,
        "description": row.description,
        "photos": loads(row.photos, []),
        "lat": row.lat,
        "lng": row.lng,
        "discrepancies": loads(row.discrepancies, []),
        "flood_risk": row.flood_risk,
        "flood_detail": row.flood_detail,
        "crime_level": row.crime_level,
        "crime_detail": row.crime_detail,
        "sources": [item.source for item in listings],
        "acquisition": sorted({item.acquisition for item in listings}),
        "fixture": any(item.fixture for item in listings),
        "listings": [listing_dict(item) for item in listings],
        "updated_at": _iso(row.updated_at),
    }


def search_dict(row: SavedSearch, new_count: int = 0, last_run: SearchRun | None = None) -> dict:
    return {
        "id": row.id,
        "name": row.name,
        "criteria": loads(row.criteria, {}),
        "interval_minutes": row.interval_minutes,
        "preferred_hour": row.preferred_hour,
        "paused": bool(row.paused),
        "email_alerts": bool(row.email_alerts),
        "last_run_at": _iso(row.last_run_at),
        "next_run_at": _iso(row.next_run_at),
        "created_at": _iso(row.created_at),
        "new_count": new_count,
        "last_run": None
        if last_run is None
        else {
            "status": last_run.status,
            "started_at": _iso(last_run.started_at),
            "finished_at": _iso(last_run.finished_at),
            "summary": loads(last_run.summary, {}),
        },
    }


def match_dict(match: SearchMatch, prop: dict, favorite_id: int | None) -> dict:
    payload = dict(prop)
    payload.update(
        {
            "match_id": match.id,
            "is_new": not match.seen,
            "seen": bool(match.seen),
            "stage2_status": match.stage2_status,
            "stage2_reason": match.stage2_reason,
            "stage2_model": match.stage2_model,
            "first_matched_at": _iso(match.first_matched_at),
            "favorite_id": favorite_id,
        }
    )
    return payload


def favorite_dict(row: Favorite) -> dict:
    snapshot = loads(row.snapshot, {})
    prop = snapshot.get("property") or {}
    return {
        "id": row.id,
        "property_id": row.property_id,
        "status": row.status,
        "notes": row.notes,
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
        "snapshot": snapshot,
        "address": prop.get("address") or "",
        "suburb": prop.get("suburb") or "",
        "city": prop.get("city") or "",
        "rent_weekly": prop.get("rent_weekly"),
        "bedrooms": prop.get("bedrooms"),
        "bathrooms": prop.get("bathrooms"),
        "parking": prop.get("parking"),
        "property_type": prop.get("property_type") or "",
        "photos": prop.get("photos") or [],
        "sources": prop.get("sources") or [],
        "listings": snapshot.get("listings") or [],
        "discrepancies": prop.get("discrepancies") or [],
        "flood_risk": prop.get("flood_risk") or "unknown",
        "crime_level": prop.get("crime_level") or "unknown",
        "crime_detail": prop.get("crime_detail") or "",
    }


def _iso(value):
    if value is None:
        return None
    return value.isoformat() + "Z"
