from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass
from urllib.parse import quote_plus

import httpx

ROUTES_URL = "https://routes.googleapis.com/directions/v2:computeRoutes"
MODE_MAP = {
    "transit": "TRANSIT",
    "drive": "DRIVE",
    "walk": "WALK",
}
GMAPS_DIR_MODE = {
    "transit": "transit",
    "drive": "driving",
    "walk": "walking",
}


@dataclass
class CommuteResult:
    minutes: int | None
    status: str  # ok, no_route, no_key, error
    detail: str = ""


def _with_nz(text: str) -> str:
    clean = (text or "").strip()
    if not clean:
        return ""
    if re.search(r"\b(new zealand|nz)\b", clean, re.I):
        return clean
    return f"{clean}, New Zealand"


def origin_address(prop) -> str:
    parts = [
        (getattr(prop, "address_display", "") or "").strip(),
        (getattr(prop, "suburb", "") or "").strip(),
        (getattr(prop, "city", "") or "").strip(),
    ]
    seen = []
    for part in parts:
        if part and part.lower() not in [s.lower() for s in seen]:
            seen.append(part)
    return _with_nz(", ".join(seen))


def commute_address_cache_key(prop, destination: str, mode: str) -> str:
    origin_id = origin_address(prop).lower()
    dest_id = _with_nz(destination).lower()
    mode_id = (mode or "transit").lower()
    return hashlib.sha256(f"{origin_id}|{dest_id}|{mode_id}".encode("utf-8")).hexdigest()


def commute_cache_key(prop, destination: str, mode: str) -> str:
    lat = getattr(prop, "lat", None)
    lng = getattr(prop, "lng", None)
    if lat is not None and lng is not None:
        origin_id = f"{round(float(lat), 5)},{round(float(lng), 5)}"
    else:
        origin_id = origin_address(prop).lower()
    dest_id = _with_nz(destination).lower()
    mode_id = (mode or "transit").lower()
    return hashlib.sha256(f"{origin_id}|{dest_id}|{mode_id}".encode("utf-8")).hexdigest()


def maps_directions_url(prop, destination: str, mode: str = "transit") -> str:
    lat = getattr(prop, "lat", None)
    lng = getattr(prop, "lng", None)
    origin = f"{lat},{lng}" if (lat is not None and lng is not None) else origin_address(prop)
    dest = _with_nz(destination)
    travel = GMAPS_DIR_MODE.get((mode or "transit").lower(), "transit")
    return (
        "https://www.google.com/maps/dir/?api=1"
        f"&origin={quote_plus(origin)}"
        f"&destination={quote_plus(dest)}"
        f"&travelmode={travel}"
    )


def parse_duration_minutes(duration_str: str | None) -> int | None:
    match = re.match(r"^\s*(\d+(?:\.\d+)?)s\s*$", str(duration_str or ""))
    if not match:
        return None
    seconds = float(match.group(1))
    return max(1, math.ceil(seconds / 60.0))


def compute_commute(prop, destination: str, mode: str, api_key: str, *, post=None) -> CommuteResult:
    key = (api_key or "").strip()
    if not key:
        return CommuteResult(None, "no_key", "Google Maps API key is not configured.")
    dest = _with_nz(destination)
    if not dest:
        return CommuteResult(None, "error", "Destination address is empty.")

    lat = getattr(prop, "lat", None)
    lng = getattr(prop, "lng", None)
    if lat is not None and lng is not None:
        origin_payload = {"location": {"latLng": {"latitude": float(lat), "longitude": float(lng)}}}
    else:
        addr = origin_address(prop)
        if not addr:
            return CommuteResult(None, "no_route", "Property has no address or coordinates.")
        origin_payload = {"address": addr}

    travel_mode = MODE_MAP.get((mode or "transit").lower(), "TRANSIT")
    body = {
        "origin": origin_payload,
        "destination": {"address": dest},
        "travelMode": travel_mode,
    }
    headers = {
        "Content-Type": "application/json",
        "X-Goog-Api-Key": key,
        "X-Goog-FieldMask": "routes.duration,routes.distanceMeters",
    }
    try:
        if post is not None:
            data = post(ROUTES_URL, body, headers)
        else:
            with httpx.Client(timeout=12.0) as client:
                resp = client.post(ROUTES_URL, json=body, headers=headers)
                if resp.status_code >= 400:
                    try:
                        err = resp.json().get("error", {}).get("message") or resp.text[:200]
                    except Exception:
                        err = resp.text[:200]
                    return CommuteResult(None, "error", f"Google Routes API ({resp.status_code}): {err}")
                data = resp.json()
    except Exception as exc:
        return CommuteResult(None, "error", f"Google Routes request failed: {exc}")

    routes = (data or {}).get("routes") or []
    if not routes:
        return CommuteResult(None, "no_route", f"No {mode} route found.")
    minutes = parse_duration_minutes(routes[0].get("duration"))
    if minutes is None:
        return CommuteResult(None, "no_route", "Route duration was missing.")
    return CommuteResult(minutes, "ok", f"{minutes} min by {mode} to {destination}")


def compute_commute_at_gtfs(
    prop,
    destination: str,
    mode: str,
    db_path,
    geocode_cache_path=None,
    *,
    geocode_fn=None,
) -> CommuteResult:
    """Free offline Auckland transit commute estimator using AT GTFS timetable."""
    from pathlib import Path

    from app.enrichment.at_gtfs import (
        estimate_auckland_transit_breakdown,
        geocode_nz,
        haversine_m,
        is_in_auckland,
        walk_seconds,
    )

    path = Path(db_path)
    if not path.exists():
        return CommuteResult(None, "no_key", "AT GTFS timetable has not been downloaded yet.")

    def _geo(addr: str):
        if geocode_fn is not None:
            return geocode_fn(addr)
        return geocode_nz(addr, cache_path=geocode_cache_path)

    dest_coords = _geo(destination)
    if dest_coords is None:
        return CommuteResult(None, "error", f"Could not geocode destination: {destination}")
    d_lat, d_lng = dest_coords
    if not is_in_auckland(d_lat, d_lng):
        return CommuteResult(None, "no_route", "AT GTFS only covers Auckland; add a Google Maps API key for other regions.")

    o_lat = getattr(prop, "lat", None)
    o_lng = getattr(prop, "lng", None)
    if o_lat is None or o_lng is None:
        addr = origin_address(prop)
        if addr:
            o_coords = _geo(addr)
            if o_coords is not None:
                o_lat, o_lng = o_coords
    if o_lat is None or o_lng is None:
        return CommuteResult(None, "no_route", "Property has no coordinates.")
    if not is_in_auckland(float(o_lat), float(o_lng)):
        return CommuteResult(None, "no_route", "Property is outside Auckland.")

    if (mode or "transit").lower() == "walk":
        mins = max(1, math.ceil(walk_seconds(haversine_m(float(o_lat), float(o_lng), d_lat, d_lng)) / 60.0))
        return CommuteResult(mins, "ok", f"{mins} min walk (estimated)")

    breakdown = estimate_auckland_transit_breakdown(path, float(o_lat), float(o_lng), d_lat, d_lng)
    if breakdown is None:
        return CommuteResult(None, "no_route", "No Auckland transit route found within walking range.")
    mins, walk_mins = breakdown
    return CommuteResult(mins, "ok", f"{mins} min via AT GTFS timetable (incl. ~{walk_mins} min walk)")
