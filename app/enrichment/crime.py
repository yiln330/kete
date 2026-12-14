from __future__ import annotations

"""Area Unit victimisation counts from NZ Police Time and Place.

The bundled CSV is the Auckland extract for Nov 2025–Oct 2026. Settings can
point at another ``suburb,victimisations`` file, including one built by
``Update crime data`` from the official workbook.
"""

import csv
import hashlib
import json
import re
from pathlib import Path

from app.enrichment.base import Enricher, EnrichmentResult
from app.enrichment.crime_match import AreaCount, area_key, match_areas
from app.paths import ROOT

_NZ_CSV = ROOT / "fixtures" / "crime" / "nz_suburb_victimisations.csv"
_NZ_META = ROOT / "fixtures" / "crime" / "nz_suburb_victimisations.meta.json"
BUNDLED_CSV = _NZ_CSV if _NZ_CSV.is_file() else (ROOT / "fixtures" / "crime" / "auckland_suburb_victimisations.csv")
BUNDLED_META = _NZ_META if _NZ_META.is_file() else (ROOT / "fixtures" / "crime" / "auckland_meta.json")
ATTRIBUTION = "Source: New Zealand Police, CC BY 4.0"
CAVEAT = "Area Unit counts, not per person, and not this house."

MISSING = (
    "No Police crime file is loaded. Use Update crime data in Settings, or choose a "
    "CSV with columns suburb, victimisations. policedata.nz has no stable row API."
)


def load_crime_areas(path: str | Path, authority_filter: str = "") -> list[AreaCount]:
    file_path = Path(path)
    areas: list[AreaCount] = []
    wanted_auth = authority_filter.strip().lower()
    with file_path.open(newline="", encoding="utf-8-sig") as handle:
        sample = handle.read(2048)
        handle.seek(0)
        has_header = "suburb" in sample.lower()
        reader = csv.reader(handle)
        if has_header:
            next(reader, None)
        for row in reader:
            if len(row) < 2 or row[0].strip().lower() == "suburb":
                continue
            if wanted_auth and len(row) >= 3:
                row_auth = row[2].strip().lower()
                if row_auth and wanted_auth not in row_auth:
                    continue
            name = row[0].strip().rstrip(".").strip()
            key = area_key(name)
            if not key:
                continue
            try:
                count = int(float(row[1]))
            except ValueError:
                continue
            areas.append(AreaCount(name, key, count))
    return areas


def load_crime_csv(path: str | Path) -> dict[str, int]:
    counts: dict[str, int] = {}
    for area in load_crime_areas(path):
        counts[area.key] = counts.get(area.key, 0) + area.count
    return counts


def level_for_count(count: int, all_counts: list[int]) -> str:
    ordered = list(all_counts)
    if not ordered:
        return "unknown"
    if len(ordered) == 1:
        return "medium"
    below = sum(1 for item in ordered if item < count)
    equal = sum(1 for item in ordered if item == count)
    rank = (below + equal / 2) / len(ordered)
    if rank <= 1 / 3:
        return "low"
    if rank <= 2 / 3:
        return "medium"
    return "high"


def score_for_count(count: int, all_counts: list[int]) -> int | None:
    """Return a 1-5 safety score within the given region's counts (5 = safest, 1 = highest crime)."""
    ordered = list(all_counts)
    if not ordered:
        return None
    if len(ordered) == 1:
        return 3
    below = sum(1 for item in ordered if item < count)
    equal = sum(1 for item in ordered if item == count)
    rank = (below + equal / 2) / len(ordered)  # 0.0 = lowest crime, 1.0 = highest crime
    if rank <= 0.2:
        return 5
    if rank <= 0.4:
        return 4
    if rank <= 0.6:
        return 3
    if rank <= 0.8:
        return 2
    return 1


_AUCKLAND_HINTS = {
    "auckland",
    "ponsonby",
    "grey lynn",
    "mount eden",
    "mt eden",
    "newmarket",
    "parnell",
    "remuera",
    "takapuna",
    "devonport",
    "north shore",
    "kingsland",
    "sandringham",
    "mount albert",
    "mt albert",
    "mount wellington",
    "mt wellington",
    "grafton",
    "eden terrace",
    "epsom",
    "henderson",
    "new lynn",
    "howick",
    "albany",
    "birkenhead",
    "panmure",
    "ellerslie",
    "onehunga",
    "manukau",
    "papakura",
    "pukekohe",
}


def resolve_scoped_crime_areas(settings: dict | None, criteria: dict | None) -> tuple[list[AreaCount], str, dict]:
    """Load Area Units scoped to the user's search region (e.g. Auckland only) for fair 1-5 scoring."""
    criteria = criteria or {}
    area_tokens = [str(a).strip().lower() for a in (criteria.get("areas") or []) if str(a).strip()]
    dest = str(criteria.get("commute_destination") or "").strip().lower()
    joined = " ".join(area_tokens + [dest])

    is_auckland = any(hint in joined for hint in _AUCKLAND_HINTS)
    base_csv = resolve_crime_csv(settings)

    if is_auckland:
        # Prefer the updated Auckland-only CSV in /data/crime/ if present, else bundled Auckland CSV
        candidates = []
        if base_csv is not None:
            candidates.append(base_csv.parent / "auckland_suburb_victimisations.csv")
        candidates.append(BUNDLED_CSV)
        for cand in candidates:
            if cand.is_file():
                return load_crime_areas(cand), "Auckland", read_meta(cand)

    # Other named NZ city/region: filter by authority column if available in CSV
    if base_csv is not None and base_csv.is_file():
        for city in ("Wellington", "Christchurch", "Hamilton", "Tauranga", "Dunedin", "Nelson", "Queenstown", "Napier"):
            if city.lower() in joined:
                scoped = load_crime_areas(base_csv, authority_filter=city)
                if scoped:
                    return scoped, city, read_meta(base_csv)
        meta = read_meta(base_csv)
        scope = "Auckland" if meta.get("scope") == "auckland" else "NZ"
        return load_crime_areas(base_csv), scope, meta

    return [], "", {}


def area_unit_cache_key(prop, candidate_names: list[str]) -> str:
    addr = str(_get(prop, "address_display") or _get(prop, "address") or "").strip().lower()
    suburb = str(_get(prop, "suburb") or "").strip().lower()
    lat = _get(prop, "lat")
    lng = _get(prop, "lng")
    coord = f"{round(float(lat), 4)},{round(float(lng), 4)}" if (lat is not None and lng is not None) else ""
    cands = "|".join(sorted(name.lower() for name in candidate_names))
    return hashlib.sha256(f"{addr}|{suburb}|{coord}|{cands}".encode("utf-8")).hexdigest()


def disambiguate_area_units(db, props: list, areas: list[AreaCount], settings: dict) -> None:
    """Use LLM (batched & cached) to pick the exact single Area Unit when a suburb spans multiple Area Units."""
    from app.models import AreaUnitCache
    from app.services.llm_service import complete_messages, ready_providers

    if not props or not areas or not ready_providers(settings.get("llm_chain") or []):
        return

    pending: list[tuple[int, object, list[AreaCount], str]] = []
    for prop in props:
        suburb = str(_get(prop, "suburb") or "").strip()
        if not suburb:
            continue
        matched = match_areas(suburb, areas)
        if matched is None or len(matched.areas) <= 1:
            continue
        cands = list(matched.areas)
        ckey = area_unit_cache_key(prop, [c.name for c in cands])
        if db.get(AreaUnitCache, ckey) is not None:
            continue
        pending.append((int(_get(prop, "id")), prop, cands, ckey))

    if not pending:
        return

    lines = []
    for pid, prop, cands, _ckey in pending:
        addr = str(_get(prop, "address_display") or _get(prop, "address") or "").strip()
        suburb = str(_get(prop, "suburb") or "").strip()
        lat = _get(prop, "lat")
        lng = _get(prop, "lng")
        coord = f" ({lat:.5f}, {lng:.5f})" if (lat is not None and lng is not None) else ""
        opts = ", ".join(f'"{c.name}"' for c in cands)
        lines.append(f'id={pid}: "{addr}", {suburb}{coord} -> candidates: [{opts}]')

    messages = [
        {
            "role": "system",
            "content": (
                "You map New Zealand street addresses (with GPS coordinates when given) to the exact single "
                "NZ Police / Stats NZ Area Unit (AU2013) from the provided candidate list. "
                "Reply with a JSON array ONLY: "
                '[{"id": <int>, "area_unit": "<exact candidate name from the list>"}].'
            ),
        },
        {"role": "user", "content": "\n".join(lines)},
    ]
    try:
        res = complete_messages(db, settings, messages, purpose="area_unit")
        match = re.search(r"\[.*\]", res.get("content") or "", re.S)
        if not match:
            return
        parsed = json.loads(match.group(0))
        by_id = {int(item["id"]): str(item.get("area_unit") or "").strip() for item in parsed if isinstance(item, dict) and "id" in item}
    except Exception:
        return

    for pid, _prop, cands, ckey in pending:
        chosen = by_id.get(pid, "")
        valid = next((c.name for c in cands if c.name.lower() == chosen.lower()), "")
        if valid and db.get(AreaUnitCache, ckey) is None:
            db.add(AreaUnitCache(cache_key=ckey, area_name=valid))
    db.flush()


def score_suburb_in_scope(suburb: str, areas: list[AreaCount], scope_label: str, *, db=None, prop=None) -> dict:
    if not suburb.strip() or not areas:
        return {"crime_score": None, "crime_scope": scope_label, "crime_count": None, "crime_area": ""}
    matched = match_areas(suburb, areas)
    if matched is None:
        return {"crime_score": None, "crime_scope": scope_label, "crime_count": None, "crime_area": ""}
    chosen_area: AreaCount | None = None
    if len(matched.areas) == 1:
        chosen_area = matched.areas[0]
    elif db is not None and prop is not None:
        from app.models import AreaUnitCache

        ckey = area_unit_cache_key(prop, [a.name for a in matched.areas])
        cached = db.get(AreaUnitCache, ckey)
        if cached is not None and cached.area_name:
            chosen_area = next((a for a in matched.areas if a.name.lower() == cached.area_name.lower()), None)
    counts = [area.count for area in areas]
    if chosen_area is not None:
        return {
            "crime_score": score_for_count(chosen_area.count, counts),
            "crime_scope": scope_label,
            "crime_count": chosen_area.count,
            "crime_area": chosen_area.name,
        }
    return {
        "crime_score": score_for_count(matched.count, counts),
        "crime_scope": scope_label,
        "crime_count": matched.count,
        "crime_area": matched.label,
    }


def read_meta(path: Path | None) -> dict:
    if path is None:
        return {}
    sidecar = path.with_suffix(".meta.json")
    if path.name == BUNDLED_CSV.name and BUNDLED_META.is_file() and path.resolve() == BUNDLED_CSV.resolve():
        sidecar = BUNDLED_META
    if not sidecar.is_file() and path.name == "auckland_suburb_victimisations.csv":
        alt_ak = path.parent / "auckland_meta.json"
        sidecar = alt_ak if alt_ak.is_file() else sidecar
    if not sidecar.is_file():
        alt = path.parent / "crime_meta.json"
        sidecar = alt if alt.is_file() else sidecar
    if not sidecar.is_file():
        return {}
    try:
        return json.loads(sidecar.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def resolve_crime_csv(settings: dict | None) -> Path | None:
    raw = ""
    if settings:
        raw = str(settings.get("crime_csv_path") or "").strip()
    if raw:
        path = Path(raw)
        if path.is_file():
            return path
    if BUNDLED_CSV.is_file():
        return BUNDLED_CSV
    return None


def period_label(meta: dict) -> str:
    start = str(meta.get("period_start") or "")
    end = str(meta.get("period_end") or "")
    if len(start) < 7 or len(end) < 7:
        return ""
    months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    try:
        start_text = f"{months[int(start[5:7]) - 1]} {start[:4]}"
        end_text = f"{months[int(end[5:7]) - 1]} {end[:4]}"
    except (ValueError, IndexError):
        return f"{start} – {end}"
    return f"{start_text} – {end_text}"


def crime_sentence(count: int, match_label: str, level: str, meta: dict) -> str:
    period = period_label(meta)
    period_bit = f" Period: {period}." if period else ""
    return (
        f"{count} victimisations in {match_label}. "
        f"The {level} band compares this count with Area Units in the file. "
        f"{CAVEAT}{period_bit} {ATTRIBUTION}."
    )


class PoliceCrimeEnricher(Enricher):
    name = "nz_police_suburb"

    def __init__(self, csv_path: str = "", meta: dict | None = None):
        self.csv_path = csv_path or ""
        self.meta = meta or {}

    def enrich(self, prop) -> EnrichmentResult:
        path = Path(self.csv_path) if self.csv_path else None
        if path is None or not path.is_file():
            return EnrichmentResult(self.name, "unknown", MISSING, "unavailable")
        meta = self.meta or read_meta(path)
        try:
            areas = load_crime_areas(path)
        except OSError as exc:
            return EnrichmentResult(self.name, "unknown", f"Could not read crime CSV: {exc}", "error")
        suburb = str(_get(prop, "suburb") or "")
        if not suburb.strip():
            return EnrichmentResult(
                self.name,
                "unknown",
                f"Listing has no suburb, so it cannot be joined to an Area Unit. {CAVEAT} {ATTRIBUTION}.",
                "unmatched",
            )
        matched = match_areas(suburb, areas)
        if matched is None:
            return EnrichmentResult(
                self.name,
                "unknown",
                f"No Area Unit match for {suburb}. {CAVEAT} {ATTRIBUTION}.",
                "unmatched",
            )
        counts = [area.count for area in areas]
        level = level_for_count(matched.count, counts)
        return EnrichmentResult(
            self.name,
            level,
            crime_sentence(matched.count, matched.label, level, meta),
            "ok",
        )


def _get(obj, name):
    if isinstance(obj, dict):
        return obj.get(name)
    return getattr(obj, name, None)
