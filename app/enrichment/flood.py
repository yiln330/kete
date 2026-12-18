from __future__ import annotations

"""Auckland Council flood plains.

Public ArcGIS layers (checked December 2026):

- Flood_Plains
- Flood_Prone_Areas
- Flood_Sensitive_Areas

hosted at services1.arcgis.com/n4yPwebTjJCmXB6W.

Other councils are not wired up. Add another Enricher rather than branching
this one for Wellington or Christchurch formats.
"""

import threading

from app.enrichment.base import Enricher, EnrichmentResult

_http_lock = threading.Lock()
_shared_http_client = None


def _get_http_client(timeout: float):
    global _shared_http_client
    with _http_lock:
        if _shared_http_client is None:
            import httpx

            _shared_http_client = httpx.Client(timeout=timeout)
        return _shared_http_client

PLAIN_URL = (
    "https://services1.arcgis.com/n4yPwebTjJCmXB6W/arcgis/rest/services/Flood_Plains/FeatureServer/0/query"
)
PRONE_URL = (
    "https://services1.arcgis.com/n4yPwebTjJCmXB6W/arcgis/rest/services/Flood_Prone_Areas/FeatureServer/0/query"
)
SENSITIVE_URL = (
    "https://services1.arcgis.com/n4yPwebTjJCmXB6W/arcgis/rest/services/"
    "Flood_Sensitive_Areas/FeatureServer/0/query"
)

# Rough Auckland bounding box, WGS84.
AUCKLAND_LAT = (-37.45, -36.05)
AUCKLAND_LNG = (174.25, 175.45)


def in_auckland(lat: float | None, lng: float | None, text: str = "") -> bool:
    if lat is not None and lng is not None:
        return AUCKLAND_LAT[0] <= lat <= AUCKLAND_LAT[1] and AUCKLAND_LNG[0] <= lng <= AUCKLAND_LNG[1]
    blob = (text or "").lower()
    return "auckland" in blob


def classify_flood(
    plain: int | None,
    prone: int | None,
    sensitive: int | None,
    *,
    outside: bool = False,
    failed: bool = False,
) -> tuple[str, str]:
    if outside:
        return "not_applicable", "Outside Auckland. This module only queries Auckland Council flood layers."
    if failed and plain is None and prone is None and sensitive is None:
        return "unknown", "Auckland Council flood service could not be reached."
    if (plain or 0) > 0:
        return "high", "Point intersects the Auckland Council flood plain layer (1% AEP)."
    if (prone or 0) > 0:
        return "medium", "Point intersects an Auckland Council flood prone area."
    if (sensitive or 0) > 0:
        return "low", "Point intersects a flood sensitive area and not the flood plain."
    if failed:
        return "unknown", "Only some Auckland flood layers responded. Result left unknown."
    return (
        "low",
        "Point is not inside the published flood plain, flood prone, or flood sensitive layers.",
    )


class AucklandFloodEnricher(Enricher):
    name = "auckland_flood"

    def __init__(self, client=None, timeout: float = 6):
        self.client = client
        self.timeout = timeout

    def enrich(self, prop) -> EnrichmentResult:
        lat = _get(prop, "lat")
        lng = _get(prop, "lng")
        text = " ".join(
            str(_get(prop, name) or "")
            for name in ("suburb", "city", "region", "address_display", "address")
        )
        if lat is None or lng is None:
            return EnrichmentResult(
                self.name,
                "unknown",
                "No coordinates on this listing, so the flood check cannot place it. "
                "TODO: geocode the normalised address before querying council layers.",
                "unavailable",
            )
        if not in_auckland(float(lat), float(lng), text):
            level, detail = classify_flood(None, None, None, outside=True)
            return EnrichmentResult(self.name, level, detail, "not_applicable")
        counts: dict[str, int | None] = {"plain": None, "prone": None, "sensitive": None}
        failed = False
        for key, url in (("plain", PLAIN_URL), ("prone", PRONE_URL), ("sensitive", SENSITIVE_URL)):
            try:
                counts[key] = self._count(url, float(lat), float(lng))
            except Exception:
                counts[key] = None
                failed = True
            # Short-circuit: Flood_Plains -> high, Flood_Prone -> medium, no need to query lower tiers.
            if key == "plain" and (counts["plain"] or 0) > 0:
                counts["prone"] = 0
                counts["sensitive"] = 0
                break
            if key == "prone" and (counts["prone"] or 0) > 0:
                counts["sensitive"] = 0
                break
        level, detail = classify_flood(counts["plain"], counts["prone"], counts["sensitive"], failed=failed)
        status = "ok" if level != "unknown" else "error"
        return EnrichmentResult(self.name, level, detail, status)

    def _count(self, url: str, lat: float, lng: float) -> int:
        params = {
            "geometry": f"{lng},{lat}",
            "geometryType": "esriGeometryPoint",
            "inSR": "4326",
            "spatialRel": "esriSpatialRelIntersects",
            "returnCountOnly": "true",
            "f": "json",
        }
        if self.client is not None:
            payload = self.client(url, params)
        else:
            http = _get_http_client(self.timeout)
            response = http.get(url, params=params, timeout=self.timeout)
            response.raise_for_status()
            payload = response.json()
        return int((payload or {}).get("count") or 0)


def _get(obj, name):
    if isinstance(obj, dict):
        return obj.get(name)
    return getattr(obj, name, None)
