from __future__ import annotations

import hashlib
import json
from typing import Any

from bs4 import BeautifulSoup

from app.drafts import ListingDraft
from app.normalize import as_float, as_int, norm_property_type, parse_parking, parse_rent_weekly

_ADDR_KEYS = {"address", "streetaddress", "fulladdress", "displayaddress", "addressdisplay"}
_SIGNAL_KEYS = {
    "bedrooms",
    "bedroomcount",
    "numberofbedrooms",
    "rentperweek",
    "pricedisplay",
    "price",
    "offers",
}


def pick(data: dict, *names: str):
    if not isinstance(data, dict):
        return None
    lookup = {str(key).lower(): value for key, value in data.items()}
    for name in names:
        value = lookup.get(name.lower())
        if value not in (None, "", []):
            return value
    return None


def script_json_blobs(html: str) -> list[Any]:
    soup = BeautifulSoup(html or "", "lxml")
    blobs: list[Any] = []
    for script in soup.find_all("script"):
        kind = (script.get("type") or "").lower()
        ident = script.get("id") or ""
        if "json" not in kind and ident != "__NEXT_DATA__":
            continue
        text = script.string or script.get_text() or ""
        text = text.strip()
        if not text:
            continue
        try:
            blobs.append(json.loads(text))
        except json.JSONDecodeError:
            continue
    return blobs


def looks_like_listing(data: dict) -> bool:
    if not isinstance(data, dict):
        return False
    keys = {str(key).lower() for key in data}
    kind = str(data.get("@type") or data.get("type") or "")
    if kind == "PostalAddress":
        return False
    return bool(keys & _ADDR_KEYS) and bool(keys & _SIGNAL_KEYS)


def walk_listings(node: Any, found: list[dict] | None = None) -> list[dict]:
    if found is None:
        found = []
    if isinstance(node, dict):
        if looks_like_listing(node):
            found.append(node)
        for value in node.values():
            walk_listings(value, found)
    elif isinstance(node, list):
        for value in node:
            walk_listings(value, found)
    return found


def _photos(data: dict) -> list[str]:
    photos: list[str] = []
    for key in ("photoUrls", "photos", "images", "image", "pictureHref"):
        value = pick(data, key)
        if not value:
            continue
        if isinstance(value, str):
            photos.append(value)
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, str):
                    photos.append(item)
                elif isinstance(item, dict):
                    url = pick(item, "url", "href", "src")
                    if url:
                        photos.append(str(url))
    deduped: list[str] = []
    for photo in photos:
        if photo and photo not in deduped:
            deduped.append(photo)
    return deduped


def _external_id(data: dict, source: str, address: str) -> str:
    value = pick(data, "listingId", "listing_id", "id", "propertyId", "identifier")
    if isinstance(value, dict):
        value = pick(value, "value", "id")
    if value not in (None, ""):
        return str(value)
    digest = hashlib.sha256(f"{source}|{address}".encode()).hexdigest()[:16]
    return digest


def draft_from_mapping(data: dict, source: str, acquisition: str = "scraper") -> ListingDraft | None:
    if not isinstance(data, dict):
        return None
    address = pick(data, "address", "streetAddress", "fullAddress", "displayAddress", "addressDisplay")
    suburb = str(pick(data, "suburb", "addressLocality") or "")
    city = str(pick(data, "city", "district") or "")
    region = str(pick(data, "region", "addressRegion") or "")
    if isinstance(address, dict):
        suburb = suburb or str(pick(address, "addressLocality", "suburb") or "")
        region = region or str(pick(address, "addressRegion") or "")
        city = city or region
        street = str(pick(address, "streetAddress") or "")
        address = ", ".join(part for part in (street, suburb, city) if part)
    if not isinstance(address, str) or not address.strip():
        return None

    geo = pick(data, "geo", "geographicLocation", "location") or {}
    lat = as_float(pick(data, "latitude", "lat"))
    lng = as_float(pick(data, "longitude", "lng", "lon"))
    if isinstance(geo, dict):
        lat = lat if lat is not None else as_float(pick(geo, "latitude", "lat"))
        lng = lng if lng is not None else as_float(pick(geo, "longitude", "lng", "lon"))

    offers = pick(data, "offers")
    price_text = ""
    explicit = pick(data, "rentPerWeek", "rentWeekly", "weeklyRent")
    display = pick(data, "priceDisplay", "priceText", "displayPrice")
    if isinstance(display, str):
        price_text = display
    raw_price = pick(data, "price", "startPrice")
    if isinstance(offers, dict):
        unit = str(pick(offers, "unitText") or "")
        offer_price = pick(offers, "price")
        if offer_price is not None and not price_text:
            period = "month" if "month" in unit.lower() else "week"
            price_text = f"{offer_price} per {period}"
    if isinstance(explicit, str):
        price_text = price_text or explicit
        explicit = None
    elif explicit is not None and not isinstance(explicit, (int, float)):
        explicit = None
    if explicit is None and isinstance(raw_price, (int, float)) and not price_text:
        explicit = raw_price
    elif isinstance(raw_price, str) and not price_text:
        price_text = raw_price
    rent = parse_rent_weekly(price_text, explicit if isinstance(explicit, (int, float)) else None)

    bedrooms = as_int(pick(data, "bedrooms", "bedroomCount", "numberOfBedrooms", "beds"))
    bathrooms = as_float(pick(data, "bathrooms", "bathroomCount", "numberOfBathroomsTotal", "baths"))
    parking = parse_parking(pick(data, "totalParking", "parking", "garages", "carSpaces", "carparks"))
    ptype = norm_property_type(str(pick(data, "propertyType", "property_type", "category") or ""))
    if not ptype:
        ptype = norm_property_type(str(pick(data, "@type") or ""))

    title = str(pick(data, "title", "name", "headline") or "")
    description = str(pick(data, "description", "shortDescription", "body", "summary") or "")
    url = str(pick(data, "url", "listingUrl", "canonicalUrl") or "")
    external_id = _external_id(data, source, address)
    if source == "trademe" and external_id and not url.startswith("http"):
        url = f"https://www.trademe.co.nz/a/property/residential/rent/listing/{external_id}"
    if source == "realestate" and url.startswith("/"):
        url = "https://www.realestate.co.nz" + url

    raw_subset = {k: data[k] for k in list(data)[:40]}
    for date_key in ("startDate", "StartDate", "listedDate", "ListedDate", "datePosted", "publishedDate", "createdDate", "datePublished", "liveDate"):
        if date_key in data and date_key not in raw_subset:
            raw_subset[date_key] = data[date_key]

    return ListingDraft(
        source=source,
        external_id=external_id,
        url=url,
        title=title,
        address=address.strip(),
        suburb=suburb,
        city=city or region,
        region=region,
        bedrooms=bedrooms,
        bathrooms=bathrooms,
        parking=parking,
        rent_weekly=rent,
        property_type=ptype,
        description=description.strip(),
        photos=_photos(data),
        lat=lat,
        lng=lng,
        acquisition=acquisition,
        raw=raw_subset,
    )


def dedupe_drafts(drafts: list[ListingDraft]) -> list[ListingDraft]:
    seen: set[tuple[str, str]] = set()
    output: list[ListingDraft] = []
    for draft in drafts:
        if draft is None:
            continue
        key = (draft.source, draft.external_id)
        if key in seen:
            continue
        seen.add(key)
        output.append(draft)
    return output


def drafts_from_html(html: str, source: str) -> list[ListingDraft]:
    drafts: list[ListingDraft] = []
    for blob in script_json_blobs(html):
        for item in walk_listings(blob):
            draft = draft_from_mapping(item, source, acquisition="scraper")
            if draft:
                drafts.append(draft)
    return dedupe_drafts(drafts)
