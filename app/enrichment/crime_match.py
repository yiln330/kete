"""Match a listing suburb to Police Area Unit names.

Area Units (AU2013) are not LINZ suburbs. A listing suburb often covers several
Area Units (Ponsonby East and Ponsonby West). Those are summed. A name that
still does not match stays unknown.
"""

from __future__ import annotations

from dataclasses import dataclass
from difflib import SequenceMatcher

from app.enrichment.police_extract import clean_name
from app.normalize import norm_place

# Listing names that are not a prefix of the Area Unit. Keys are norm_place().
ALIASES: dict[str, tuple[str, ...]] = {
    "cbd": ("auckland central east", "auckland central west", "auckland harbourside"),
    "auckland cbd": ("auckland central east", "auckland central west", "auckland harbourside"),
    "city centre": ("auckland central east", "auckland central west", "auckland harbourside"),
    "auckland city centre": ("auckland central east", "auckland central west", "auckland harbourside"),
    "auckland central": ("auckland central east", "auckland central west"),
    "wynyard": ("auckland central west",),
    "viaduct": ("auckland harbourside",),
}


@dataclass(frozen=True)
class AreaCount:
    name: str
    key: str
    count: int


@dataclass(frozen=True)
class SuburbMatch:
    areas: tuple[AreaCount, ...]
    count: int
    how: str

    @property
    def label(self) -> str:
        return " + ".join(area.name for area in self.areas)


def area_key(name: str) -> str:
    return norm_place(clean_name(name))


def match_areas(suburb: str, areas: list[AreaCount]) -> SuburbMatch | None:
    key = area_key(suburb)
    if not key or not areas:
        return None
    exact = [area for area in areas if area.key == key]
    if exact:
        return _pack(exact, "exact")
    alias = ALIASES.get(key)
    if alias:
        wanted = set(alias)
        found = [area for area in areas if area.key in wanted]
        if found:
            return _pack(found, "alias")
    prefix = [area for area in areas if area.key.startswith(key + " ")]
    if prefix:
        return _pack(prefix, "prefix")
    squashed = key.replace(" ", "")
    if squashed != key:
        collapsed = [area for area in areas if area.key.replace(" ", "") == squashed]
        if len(collapsed) == 1:
            return _pack(collapsed, "spacing")
    scored = sorted(
        ((SequenceMatcher(None, key, area.key).ratio(), area) for area in areas),
        key=lambda item: item[0],
        reverse=True,
    )
    if not scored or scored[0][0] < 0.9:
        return None
    if len(scored) > 1 and scored[0][0] - scored[1][0] < 0.03:
        return None
    return _pack([scored[0][1]], "fuzzy")


def _pack(areas: list[AreaCount], how: str) -> SuburbMatch:
    ordered = tuple(sorted(areas, key=lambda area: area.name.casefold()))
    return SuburbMatch(ordered, sum(area.count for area in ordered), how)
