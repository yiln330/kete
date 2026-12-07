from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlparse

STREET_TYPES = {
    "st": "street",
    "street": "street",
    "rd": "road",
    "road": "road",
    "ave": "avenue",
    "av": "avenue",
    "avenue": "avenue",
    "dr": "drive",
    "drive": "drive",
    "pl": "place",
    "place": "place",
    "cres": "crescent",
    "cr": "crescent",
    "crescent": "crescent",
    "tce": "terrace",
    "terrace": "terrace",
    "ln": "lane",
    "lane": "lane",
    "pde": "parade",
    "parade": "parade",
    "hwy": "highway",
    "highway": "highway",
    "ct": "court",
    "court": "court",
    "cl": "close",
    "close": "close",
    "gr": "grove",
    "grove": "grove",
    "way": "way",
    "rise": "rise",
    "quay": "quay",
    "mall": "mall",
    "esp": "esplanade",
    "esplanade": "esplanade",
    "blvd": "boulevard",
    "boulevard": "boulevard",
    "sq": "square",
    "square": "square",
    "gardens": "gardens",
    "heights": "heights",
}

_UNIT_WORD = re.compile(r"\b(?:flat|apartment|apt|unit|suite)\s*([a-z0-9]+)\b", re.I)
_SLASH_UNIT = re.compile(r"\b([a-z0-9]+)\s*/\s*(\d+[a-z]?)\b", re.I)
_POSTCODE = re.compile(r"^\d{4}$")
_COUNTRY = {"new zealand", "nz", "aotearoa"}


@dataclass(frozen=True)
class AddressParts:
    unit: str | None
    number: str | None
    street: str
    suburb: str
    city: str
    key: str


def norm_place(name: str) -> str:
    text = (name or "").lower().replace(".", " ")
    text = re.sub(r"[’']", "", text)
    text = re.sub(r"[^a-z0-9\s]", " ", text)
    text = re.sub(r"\bmt\b", "mount", text)
    text = re.sub(r"\bst\b", "saint", text)
    return re.sub(r"\s+", " ", text).strip()


def _expand_street_tokens(tokens: list[str]) -> str:
    expanded: list[str] = []
    for index, token in enumerate(tokens):
        if token in {"st", "saint"}:
            rest = tokens[index + 1 :]
            later_type = any(item in STREET_TYPES and item != "st" for item in rest)
            expanded.append("saint" if token == "saint" or later_type else "street")
        elif token == "mt":
            expanded.append("mount")
        elif token in STREET_TYPES:
            expanded.append(STREET_TYPES[token])
        else:
            expanded.append(token)
    return re.sub(r"\s+", " ", " ".join(expanded)).strip()


def parse_street(text: str) -> tuple[str | None, str | None, str]:
    raw = (text or "").lower().replace("’", "").replace("'", "")
    unit = None
    number = None
    match = _UNIT_WORD.search(raw)
    if match:
        unit = match.group(1)
        raw = raw[: match.start()] + " " + raw[match.end() :]
    match = _SLASH_UNIT.search(raw)
    if match:
        unit = unit or match.group(1)
        number = match.group(2)
        raw = raw[: match.start()] + " " + raw[match.end() :]
    raw = re.sub(r"[^a-z0-9\s]", " ", raw)
    tokens = [tok for tok in raw.split() if tok]
    if number is None:
        for index, token in enumerate(tokens):
            if re.fullmatch(r"\d+[a-z]?", token):
                number = token
                tokens.pop(index)
                break
    return unit, number, _expand_street_tokens(tokens)


def parse_address(raw: str, suburb: str = "", city: str = "", region: str = "") -> AddressParts:
    parts = [part.strip() for part in re.split(r",", raw or "") if part.strip()]
    parts = [part for part in parts if part.lower() not in _COUNTRY and not _POSTCODE.match(part)]
    if parts and re.fullmatch(r"(?:flat|apartment|apt|unit|suite)\s*[a-z0-9]+", parts[0], re.I):
        prefix = parts.pop(0)
        if parts:
            parts[0] = f"{prefix} {parts[0]}"
        else:
            parts = [prefix]
    street_text = parts[0] if parts else (raw or "")
    inferred_suburb = parts[1] if len(parts) > 1 else ""
    inferred_city = parts[2] if len(parts) > 2 else ""
    if len(parts) > 3 and not city:
        inferred_city = parts[-1]
    suburb_n = norm_place(suburb or inferred_suburb)
    city_n = norm_place(city or inferred_city or region)
    unit, number, street = parse_street(street_text)
    unit_bit = f"{unit}/" if unit else ""
    number_bit = number or ""
    key = f"{unit_bit}{number_bit} {street}|{suburb_n}".strip()
    return AddressParts(unit, number, street, suburb_n, city_n, key)


def parse_rent_weekly(text: str | None, explicit: float | int | None = None) -> float | None:
    if explicit is not None and not isinstance(explicit, bool):
        try:
            return round(float(explicit), 2)
        except (TypeError, ValueError):
            pass
    if not text:
        return None
    cleaned = str(text).lower().replace(",", "")
    week = re.search(
        r"\$?\s*(\d+(?:\.\d+)?)\s*(?:per\s*week|/\s*week|a\s*week|p/?w|weekly|每週|每周)",
        cleaned,
    )
    if week:
        return round(float(week.group(1)), 2)
    month = re.search(
        r"\$?\s*(\d+(?:\.\d+)?)\s*(?:per\s*month|/\s*month|pcm|monthly|每月)",
        cleaned,
    )
    if month:
        return round(float(month.group(1)) * 12 / 52, 2)
    bare = re.search(r"\$\s*(\d+(?:\.\d+)?)", cleaned)
    if bare:
        return round(float(bare.group(1)), 2)
    return None


def parse_parking(value) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value).lower()
    if any(word in text for word in ("no parking", "none", "nil", "no garage")):
        return 0
    numbers = [int(item) for item in re.findall(r"\d+", text)]
    if not numbers:
        return None
    return sum(numbers)


def norm_property_type(value: str | None) -> str:
    text = (value or "").strip().lower()
    if not text or text in {"listing", "residence", "product", "offer"}:
        return ""
    if "apartment" in text:
        return "apartment"
    if "townhouse" in text or "terrace" in text:
        return "townhouse"
    if "studio" in text:
        return "studio"
    if "unit" in text or "flat" in text:
        return "unit"
    if "lifestyle" in text:
        return "lifestyle"
    if any(word in text for word in ("house", "villa", "dwelling", "bungalow", "home")):
        return "house"
    return text[:40]


def photo_keys(urls: list[str]) -> set[str]:
    keys: set[str] = set()
    for url in urls or []:
        path = urlparse(url).path
        name = path.rstrip("/").split("/")[-1].lower()
        name = re.sub(r"\.(jpe?g|png|webp|gif)$", "", name)
        name = re.sub(r"[-_](?:thumb|thumbnail|small|medium|large|fullsize|gallery).*$", "", name)
        if name:
            keys.add(name)
    return keys


def photo_jaccard(left: list[str], right: list[str]) -> float:
    a = photo_keys(left)
    b = photo_keys(right)
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def as_int(value) -> int | None:
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        match = re.search(r"\d+", str(value))
        return int(match.group(0)) if match else None


def as_float(value) -> float | None:
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        match = re.search(r"\d+(?:\.\d+)?", str(value))
        return float(match.group(0)) if match else None
