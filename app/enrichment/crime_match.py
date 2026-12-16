"""Match a listing suburb to Police Area Unit names.

Area Units (AU2013) are not LINZ suburbs. A listing suburb often covers several
Area Units (Ponsonby East and Ponsonby West). Those are summed. A name that
still does not match stays unknown.
"""

from __future__ import annotations

from dataclasses import dataclass
from difflib import SequenceMatcher
from statistics import median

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
    "mount roskill": ("akarana", "wesley", "walmsley", "waikowhai east", "waikowhai west"),
    "mt roskill": ("akarana", "wesley", "walmsley", "waikowhai east", "waikowhai west"),
    "greenlane": ("one tree hill east", "one tree hill central", "ellerslie north", "mt st john"),
    "devonport": ("mt victoria", "stanley bay", "narrow neck"),
    "belmont": ("seacliffe", "narrow neck", "bayswater"),
    "beach haven": ("beachhaven north", "beachhaven south"),
    "milford": ("lake pupuke", "castor bay", "forrest hill"),
    "chatswood": ("chelsea", "kauri park"),
    "bayview": ("glendhu", "glenfield north"),
    "hillcrest": ("sunnybrae", "ocean view", "monarch park"),
    "morningside": ("st lukes", "st lukes north", "kingsland"),
    "western springs": ("st lukes north", "grey lynn west", "point chevalier east"),
    "saint marys bay": ("saint marys",),
    "st marys bay": ("saint marys",),
    "saint heliers": ("saint heliers",),
    "saint johns": ("saint johns",),
    "saint lukes": ("saint lukes", "saint lukes north"),
    "flat bush": ("ormiston", "mission heights", "baverstock oaks", "donegal park"),
    "botany downs": ("millhouse", "kilkenny", "golfland"),
    "east tamaki": ("highbrook", "greenmount", "ferguson"),
    "farm cove": ("sunnyhills", "pakuranga north"),
    "totara vale": ("target road", "sunnynook"),
    "rosedale": ("north harbour east", "north harbour west", "pinehill"),
    "albany heights": ("albany", "oaktree"),
    "bucklands beach": ("bucklands beach south", "bucklands and eastern beaches"),
    "eastern beach": ("bucklands and eastern beaches",),
    "beachlands": ("beachlands maraetai",),
    "maraetai": ("beachlands maraetai",),
    "te atatu peninsula": ("matipo", "te atatu central"),
    "te atatu south": ("edmonton", "glendene north", "glendene south"),
    "titirangi": ("titirangi south", "konini", "kaurilands"),
    "birkenhead": ("birkenhead east", "chelsea", "kauri park"),
    "northcote": ("northcote south", "ocean view", "tuff crater"),
    "northcote point": ("northcote south",),
    "takapuna": ("takapuna central", "lake pupuke", "hauraki"),
    "panmure": ("panmure basin", "mt wellington north"),
    "pt chevalier": ("point chevalier east", "point chevalier south", "point chevalier west"),
    "pt england": ("point england",),
    "conifer grove": ("takanini west", "pahurehure"),
    "karaka": ("hingaia", "drury"),
    "manukau": ("manukau central", "wiri"),
}


@dataclass(frozen=True)
class AreaCount:
    name: str
    key: str
    count: int
    population: int | None = None
    rate_per_1000: float | None = None


@dataclass(frozen=True)
class SuburbMatch:
    areas: tuple[AreaCount, ...]
    count: int
    how: str
    rate_per_1000: float | None = None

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
    med_count = int(round(median(area.count for area in ordered)))
    rates = [area.rate_per_1000 for area in ordered if area.rate_per_1000 is not None]
    med_rate = round(float(median(rates)), 2) if rates else None
    return SuburbMatch(ordered, med_count, how, med_rate)
