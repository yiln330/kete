"""CSS fallback for search-result cards.

Update SELECTORS when a site changes its markup. JSON-LD, __NEXT_DATA__, and
other embedded JSON are tried first (see parsers.common). Scrapling's adaptive
selectors are used only for live pages, and the fingerprints are stored under
the data directory so a small layout shift can still find the same fields.
"""

from __future__ import annotations

from app.drafts import ListingDraft
from app.normalize import as_float, as_int, norm_property_type, parse_parking, parse_rent_weekly
from app.paths import data_dir
from app.parsers.common import dedupe_drafts

# Trade Me search cards. Several selector alternatives are comma-separated.
TRADEME_SELECTORS = {
    "card": "article.tm-property-card, article.listing-card",
    "title": "a.listing-title, a.tm-listing-title",
    "address": "[data-field=address]",
    "price": "[data-field=price]",
    "bedrooms": "[data-field=bedrooms]",
    "bathrooms": "[data-field=bathrooms]",
    "parking": "[data-field=parking]",
    "type": "[data-field=type]",
    "description": "[data-field=description]",
    "photo": "img.listing-photo, img.tm-listing-photo",
}

# realestate.co.nz search cards.
REALESTATE_SELECTORS = {
    "card": "article.re-listing-card, article.listing-card",
    "title": "a.listing-title, a.re-listing-title",
    "address": "[data-field=address]",
    "price": "[data-field=price]",
    "bedrooms": "[data-field=bedrooms]",
    "bathrooms": "[data-field=bathrooms]",
    "parking": "[data-field=parking]",
    "type": "[data-field=type]",
    "description": "[data-field=description]",
    "photo": "img.listing-photo, img.re-listing-photo",
}


def _selector(html: str, url: str, adaptive: bool):
    from scrapling.parser import Selector

    if not adaptive:
        return Selector(html, url=url or "")
    storage = data_dir() / "scrapling_adaptive.db"
    return Selector(
        html,
        url=url or "https://localhost/kete",
        adaptive=True,
        storage_args={"storage_file": str(storage), "url": url or "https://localhost/kete"},
    )


def _text(node) -> str:
    if node is None:
        return ""
    return str(node.get_all_text(separator=" ", strip=True)).strip()


def _first(card, selector: str, identifier: str, adaptive: bool):
    try:
        found = card.css(selector, identifier=identifier, adaptive=adaptive, auto_save=adaptive) if adaptive else card.css(selector)
    except Exception:
        found = card.css(selector)
    return found[0] if found else None


def _attr(node, name: str) -> str:
    if node is None:
        return ""
    try:
        value = node.attrib.get(name)
    except Exception:
        value = None
    return "" if value is None else str(value)


def parse_cards(html: str, source: str, selectors: dict, url: str = "", adaptive: bool = False) -> list[ListingDraft]:
    if not html:
        return []
    page = _selector(html, url, adaptive)
    drafts: list[ListingDraft] = []
    try:
        cards = page.css(selectors["card"], identifier=f"{source}:card", adaptive=adaptive, auto_save=adaptive) if adaptive else page.css(selectors["card"])
    except Exception:
        cards = page.css(selectors["card"])
    for card in cards:
        external_id = _attr(card, "data-listing-id")
        title_node = _first(card, selectors["title"], f"{source}:title", adaptive)
        address = _text(_first(card, selectors["address"], f"{source}:address", adaptive))
        if not address:
            continue
        price = _text(_first(card, selectors["price"], f"{source}:price", adaptive))
        href = _attr(title_node, "href")
        if source == "trademe":
            if href.startswith("/"):
                href = "https://www.trademe.co.nz" + href
            if not href and external_id:
                href = f"https://www.trademe.co.nz/a/property/residential/rent/listing/{external_id}"
        elif source == "realestate" and href.startswith("/"):
            href = "https://www.realestate.co.nz" + href
        photos = []
        try:
            images = card.css(selectors["photo"], identifier=f"{source}:photo", adaptive=adaptive, auto_save=adaptive) if adaptive else card.css(selectors["photo"])
        except Exception:
            images = card.css(selectors["photo"])
        for image in images:
            src = _attr(image, "src")
            if src:
                photos.append(src)
        if not external_id:
            external_id = href or address
        suburb = _attr(card, "data-suburb")
        city = _attr(card, "data-city")
        lat = as_float(_attr(card, "data-lat") or None)
        lng = as_float(_attr(card, "data-lng") or None)
        drafts.append(
            ListingDraft(
                source=source,
                external_id=str(external_id),
                url=href,
                title=_text(title_node),
                address=address,
                suburb=suburb,
                city=city,
                region=city,
                bedrooms=as_int(_text(_first(card, selectors["bedrooms"], f"{source}:beds", adaptive)) or None),
                bathrooms=as_float(_text(_first(card, selectors["bathrooms"], f"{source}:baths", adaptive)) or None),
                parking=parse_parking(_text(_first(card, selectors["parking"], f"{source}:parking", adaptive))),
                rent_weekly=parse_rent_weekly(price),
                property_type=norm_property_type(_text(_first(card, selectors["type"], f"{source}:type", adaptive))),
                description=_text(_first(card, selectors["description"], f"{source}:description", adaptive)),
                photos=photos,
                lat=lat,
                lng=lng,
                acquisition="scraper",
            )
        )
    return dedupe_drafts(drafts)
