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


def _parse_int(val: str) -> int | None:
    text = (val or "").strip()
    if not text:
        return None
    try:
        return int(float(text))
    except ValueError:
        return None


def _parse_float(val: str) -> float | None:
    text = (val or "").strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def load_crime_areas(path: str | Path, authority_filter: str = "") -> list[AreaCount]:
    file_path = Path(path)
    areas: list[AreaCount] = []
    wanted_auth = authority_filter.strip().lower()
    with file_path.open(newline="", encoding="utf-8-sig") as handle:
        sample = handle.read(2048)
        handle.seek(0)
        has_header = "suburb" in sample.lower()
        reader = csv.reader(handle)
        header_idx: dict[str, int] = {}
        if has_header:
            header = next(reader, None) or []
            header_idx = {col.strip().lower(): i for i, col in enumerate(header)}
        idx_suburb = header_idx.get("suburb", 0)
        idx_count = header_idx.get("victimisations", 1)
        idx_auth = header_idx.get("authority", 2 if not header_idx else -1)
        idx_pop = header_idx.get("population", -1)
        idx_rate = header_idx.get("rate_per_1000", -1)
        for row in reader:
            if len(row) <= max(idx_suburb, idx_count) or row[idx_suburb].strip().lower() == "suburb":
                continue
            if wanted_auth and idx_auth >= 0 and len(row) > idx_auth:
                row_auth = row[idx_auth].strip().lower()
                if row_auth and wanted_auth not in row_auth:
                    continue
            name = row[idx_suburb].strip().rstrip(".").strip()
            key = area_key(name)
            if not key:
                continue
            count = _parse_int(row[idx_count])
            if count is None:
                continue
            pop = _parse_int(row[idx_pop]) if (idx_pop >= 0 and len(row) > idx_pop) else None
            rate = _parse_float(row[idx_rate]) if (idx_rate >= 0 and len(row) > idx_rate) else None
            areas.append(AreaCount(name, key, count, population=pop, rate_per_1000=rate))
    return areas


def load_crime_csv(path: str | Path) -> dict[str, int]:
    counts: dict[str, int] = {}
    for area in load_crime_areas(path):
        counts[area.key] = counts.get(area.key, 0) + area.count
    return counts


def level_for_count(count: int | float, all_counts: list[int] | list[float]) -> str:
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


def score_for_count(count: int | float, all_counts: list[int] | list[float]) -> int | None:
    """Return a 1-5 safety score within the given region's metric values (5 = safest, 1 = highest crime)."""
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
        # Prefer Auckland rows from the active CSV (filtered by authority if nationwide), else bundled Auckland CSV
        if base_csv is not None and base_csv.is_file():
            ak_sibling = base_csv.parent / "auckland_suburb_victimisations.csv"
            if ak_sibling.is_file():
                return load_crime_areas(ak_sibling), "Auckland", read_meta(ak_sibling)
            scoped = load_crime_areas(base_csv, authority_filter="Auckland")
            if scoped:
                return scoped, "Auckland", read_meta(base_csv)
        ak_bundled = ROOT / "fixtures" / "crime" / "auckland_suburb_victimisations.csv"
        if ak_bundled.is_file():
            return load_crime_areas(ak_bundled), "Auckland", read_meta(ak_bundled)
        if BUNDLED_CSV.is_file():
            return load_crime_areas(BUNDLED_CSV, authority_filter="Auckland"), "Auckland", read_meta(BUNDLED_CSV)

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

    seen_keys: set[str] = set()
    for pid, _prop, cands, ckey in pending:
        if ckey in seen_keys:
            continue
        chosen = by_id.get(pid, "")
        valid = next((c.name for c in cands if c.name.lower() == chosen.lower()), "")
        if valid:
            seen_keys.add(ckey)
            db.merge(AreaUnitCache(cache_key=ckey, area_name=valid))
    db.flush()


def _reference_metrics(areas: list[AreaCount]) -> tuple[list[float], bool]:
    rates = [area.rate_per_1000 for area in areas if area.rate_per_1000 is not None]
    if rates:
        return rates, True
    return [float(area.count) for area in areas], False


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
    ref_values, use_rates = _reference_metrics(areas)
    if chosen_area is not None:
        val = chosen_area.rate_per_1000 if (use_rates and chosen_area.rate_per_1000 is not None) else None
        score = score_for_count(val, ref_values) if val is not None else (
            score_for_count(chosen_area.count, [float(a.count) for a in areas]) if not use_rates else None
        )
        return {
            "crime_score": score,
            "crime_scope": scope_label,
            "crime_count": chosen_area.count,
            "crime_rate": chosen_area.rate_per_1000,
            "crime_area": chosen_area.name,
        }
    val = matched.rate_per_1000 if (use_rates and matched.rate_per_1000 is not None) else None
    score = score_for_count(val, ref_values) if val is not None else (
        score_for_count(matched.count, [float(a.count) for a in areas]) if not use_rates else None
    )
    return {
        "crime_score": score,
        "crime_scope": scope_label,
        "crime_count": matched.count,
        "crime_rate": matched.rate_per_1000,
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
        ref_values, use_rates = _reference_metrics(areas)
        metric = matched.rate_per_1000 if (use_rates and matched.rate_per_1000 is not None) else float(matched.count)
        pool = ref_values if (use_rates and matched.rate_per_1000 is not None) else [float(area.count) for area in areas]
        level = level_for_count(metric, pool)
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
