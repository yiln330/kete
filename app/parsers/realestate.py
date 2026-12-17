from __future__ import annotations

import re

from app.drafts import ListingDraft
from app.normalize import as_float, as_int, norm_property_type, parse_parking, parse_rent_weekly
from app.parsers.common import dedupe_drafts, drafts_from_html
from app.parsers.html_cards import REALESTATE_SELECTORS, _attr, _first, _selector, _text, parse_cards

# Live realestate.co.nz tiles (checked December 2026) expose data-test hooks.
# Class names on that site are utility CSS and change often; prefer these.
TILE_LINK = 'a[data-test="external-listing-link"]'
TILE_ADDRESS = '[data-test$="address"]'
TILE_PRICE = '[data-test="price-display__price-method"]'
TILE_BEDS = '[data-test="bedroom"]'
TILE_BATHS = '[data-test="bathroom"]'
TILE_PARKING = '[data-test="parking"], [data-test="carpark"], [data-test="garage"]'
TILE_TYPE = '[data-test="tile__search-result__content__features__divider"]'


_PHOTO_SRC_RE = re.compile(r'src=["\'](https://mediaserver\.realestate\.co\.nz/listings/(\d+)/[^"\']+)["\']')


def _extract_photos_by_id(html: str) -> dict[str, list[str]]:
    photos: dict[str, list[str]] = {}
    for match in _PHOTO_SRC_RE.finditer(html):
        photo_url, ext_id = match.group(1), match.group(2)
        bucket = photos.setdefault(ext_id, [])
        if photo_url not in bucket:
            bucket.append(photo_url)
    return photos


def parse_realestate_tiles(html: str, url: str = "", adaptive: bool = False) -> list[ListingDraft]:
    if not html or "external-listing-link" not in html:
        return []
    # Use direct data-test selectors without adaptive relocation:
    # adaptive=True on optional fields (like parking) triggers noisy relocations
    # and can crash with "'NoneType' object is not subscriptable" on stale adaptive DBs.
    page = _selector(html, url, False)
    photos_by_id = _extract_photos_by_id(html)
    drafts: list[ListingDraft] = []
    seen: set[str] = set()
    links = page.css(TILE_LINK)
    for link in links:
        address_node = _first(link, TILE_ADDRESS, "realestate:tile-address", False)
        address = _text(address_node)
        href = _attr(link, "href")
        if not address or not href or href in seen:
            continue
        seen.add(href)
        if href.startswith("/"):
            href = "https://www.realestate.co.nz" + href
        match = re.search(r"/(\d+)/", href)
        external_id = match.group(1) if match else href.rstrip("/").split("/")[-1]
        type_node = _first(link, TILE_TYPE, "realestate:tile-type", False)
        drafts.append(
            ListingDraft(
                source="realestate",
                external_id=str(external_id),
                url=href,
                title=_text(_first(link, "h4", "realestate:tile-title", False)),
                address=address,
                bedrooms=as_int(_text(_first(link, TILE_BEDS, "realestate:tile-beds", False)) or None),
                bathrooms=as_float(_text(_first(link, TILE_BATHS, "realestate:tile-baths", False)) or None),
                parking=parse_parking(_text(_first(link, TILE_PARKING, "realestate:tile-parking", False))),
                rent_weekly=parse_rent_weekly(_text(_first(link, TILE_PRICE, "realestate:tile-price", False))),
                property_type=norm_property_type(_attr(type_node, "title") or _text(type_node)),
                photos=photos_by_id.get(str(external_id), []),
                acquisition="scraper",
            )
        )
    return dedupe_drafts(drafts)


def parse_realestate_html(html: str, url: str = "", adaptive: bool = False) -> list[ListingDraft]:
    from_json = drafts_from_html(html, "realestate")
    if from_json:
        return from_json
    tiles = parse_realestate_tiles(html, url=url, adaptive=adaptive)
    if tiles:
        return tiles
    return parse_cards(html, "realestate", REALESTATE_SELECTORS, url=url, adaptive=adaptive)
