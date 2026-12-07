from __future__ import annotations

from dataclasses import dataclass, field
from difflib import SequenceMatcher

from app.drafts import ListingDraft
from app.normalize import parse_address, photo_jaccard

RENT_TOLERANCE = 0.35


@dataclass
class MergeDecision:
    merge: bool
    reasons: list[str] = field(default_factory=list)
    discrepancies: list[dict] = field(default_factory=list)


def _rent_compatible(left: float | None, right: float | None) -> bool:
    if left is None or right is None:
        return True
    base = max(abs(left), abs(right), 1.0)
    return abs(left - right) / base <= RENT_TOLERANCE


def _same_number(left: str | None, right: str | None) -> bool:
    return bool(left) and bool(right) and left == right


def should_merge(left: ListingDraft, right: ListingDraft) -> MergeDecision:
    """Decide whether two listings are the same dwelling.

    Street number, street name, and unit must agree. A different flat in the
    same building stays separate even when the photos overlap. Rent within
    35% is treated as the same listing with a discrepancy; a wider gap is
    treated as a different property. Photo filename overlap can forgive a
    small street-name typo, not a different number or unit.
    """
    if left.source == right.source and left.external_id == right.external_id:
        return MergeDecision(False, ["same record"])

    a = parse_address(left.address, left.suburb, left.city, left.region)
    b = parse_address(right.address, right.suburb, right.city, right.region)
    if not _same_number(a.number, b.number):
        return MergeDecision(False, ["street number differs"])
    if (a.unit or b.unit) and a.unit != b.unit:
        return MergeDecision(False, ["unit differs"])
    if a.suburb and b.suburb and a.suburb != b.suburb:
        return MergeDecision(False, ["suburb differs"])

    street_ratio = SequenceMatcher(None, a.street, b.street).ratio() if a.street and b.street else 0.0
    photos = photo_jaccard(left.photos, right.photos)
    streets_match = a.street == b.street or (street_ratio >= 0.84 and photos >= 0.5)
    if not streets_match:
        return MergeDecision(False, ["street name differs"])

    if left.bedrooms is not None and right.bedrooms is not None and left.bedrooms != right.bedrooms:
        return MergeDecision(False, ["bedroom count differs"])
    if not _rent_compatible(left.rent_weekly, right.rent_weekly):
        return MergeDecision(False, ["rent differs by more than 35%"])

    reasons = ["address"]
    if photos >= 0.5:
        reasons.append("photos")
    if a.street != b.street:
        reasons.append("fuzzy street")

    discrepancies: list[dict] = []
    if (
        left.rent_weekly is not None
        and right.rent_weekly is not None
        and abs(left.rent_weekly - right.rent_weekly) > 1
    ):
        discrepancies.append(
            {
                "field": "rent_weekly",
                "values": [
                    {"source": left.source, "value": left.rent_weekly},
                    {"source": right.source, "value": right.rent_weekly},
                ],
            }
        )
    for field_name in ("bathrooms", "parking", "property_type"):
        lv = getattr(left, field_name)
        rv = getattr(right, field_name)
        if lv in (None, "") or rv in (None, ""):
            continue
        if isinstance(lv, float) or isinstance(rv, float):
            same = abs(float(lv) - float(rv)) < 0.01
        else:
            same = lv == rv
        if not same:
            discrepancies.append(
                {
                    "field": field_name,
                    "values": [
                        {"source": left.source, "value": lv},
                        {"source": right.source, "value": rv},
                    ],
                }
            )
    return MergeDecision(True, reasons, discrepancies)


def group_listings(items: list[ListingDraft]) -> list[list[ListingDraft]]:
    parent = list(range(len(items)))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            if should_merge(items[i], items[j]).merge:
                parent[find(j)] = find(i)
    groups: dict[int, list[ListingDraft]] = {}
    for index, item in enumerate(items):
        groups.setdefault(find(index), []).append(item)
    return list(groups.values())


def collect_discrepancies(items: list[ListingDraft]) -> list[dict]:
    found: dict[str, dict] = {}
    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            decision = should_merge(items[i], items[j])
            if not decision.merge:
                continue
            for item in decision.discrepancies:
                bucket = found.setdefault(item["field"], {"field": item["field"], "values": []})
                seen = {(entry["source"], entry["value"]) for entry in bucket["values"]}
                for entry in item["values"]:
                    key = (entry["source"], entry["value"])
                    if key not in seen:
                        bucket["values"].append(entry)
                        seen.add(key)
    return [row for row in found.values() if len(row["values"]) > 1]
