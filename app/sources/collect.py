from __future__ import annotations

from urllib.parse import urlencode

from app.parsers.realestate import parse_realestate_html
from app.parsers.trademe import parse_trademe_api, parse_trademe_html
from app.paths import FIXTURES
from app.sources.http import USER_AGENT, fetch_html, is_blocked, polite_wait


def trademe_api_params(criteria: dict, page: int, rows: int) -> dict:
    params = {"page": page, "rows": rows, "photo_size": "Gallery"}
    areas = " ".join(criteria.get("areas") or [])
    if areas:
        params["search_string"] = areas
    if criteria.get("budget_max_weekly"):
        params["price_max"] = int(criteria["budget_max_weekly"])
    if criteria.get("budget_min_weekly"):
        params["price_min"] = int(criteria["budget_min_weekly"])
    if criteria.get("bedrooms_min") is not None:
        params["bedrooms_min"] = int(criteria["bedrooms_min"])
    if criteria.get("bedrooms_max") is not None:
        params["bedrooms_max"] = int(criteria["bedrooms_max"])
    if criteria.get("bathrooms_min") is not None:
        params["bathrooms_min"] = int(criteria["bathrooms_min"])
    types = criteria.get("property_types") or []
    # Trade Me accepts Apartment, House, Townhouse, Unit.
    mapped = []
    for item in types:
        if item == "studio":
            mapped.append("Apartment")
        elif item:
            mapped.append(item[:1].upper() + item[1:])
    if mapped:
        params["property_type"] = ",".join(mapped)
    return params


_TRADEME_REGION_SLUGS = {
    "auckland": "auckland",
    "wellington": "wellington",
    "christchurch": "canterbury/christchurch-city",
    "canterbury": "canterbury",
    "hamilton": "waikato/hamilton",
    "waikato": "waikato",
    "tauranga": "bay-of-plenty/tauranga",
    "dunedin": "otago/dunedin",
    "queenstown": "otago/queenstown-lakes",
    "nelson": "nelson-tasman/nelson",
    "napier": "hawkes-bay/napier",
}

_REALESTATE_REGION_SLUGS = {
    "auckland": "auckland",
    "wellington": "wellington",
    "christchurch": "canterbury/christchurch-city",
    "canterbury": "canterbury",
    "hamilton": "waikato/hamilton-city",
    "waikato": "waikato",
    "tauranga": "bay-of-plenty/tauranga-city",
    "dunedin": "otago/dunedin-city",
    "queenstown": "central-otago-lakes-district/queenstown-lakes",
    "nelson": "nelson-bays/nelson-city",
    "napier": "hawkes-bay/napier-city",
}


def _single_region_key(criteria: dict) -> str:
    raw = [str(a).strip().lower() for a in (criteria.get("areas") or []) if str(a).strip()]
    if len(raw) == 1:
        return raw[0]
    return ""


def trademe_page_url(criteria: dict, page: int = 1) -> str:
    params = {"page": page}
    if criteria.get("budget_max_weekly"):
        params["price_max"] = int(criteria["budget_max_weekly"])
    if criteria.get("budget_min_weekly"):
        params["price_min"] = int(criteria["budget_min_weekly"])
    if criteria.get("bedrooms_min") is not None:
        params["bedrooms_min"] = int(criteria["bedrooms_min"])
    if criteria.get("bedrooms_max") is not None:
        params["bedrooms_max"] = int(criteria["bedrooms_max"])
    if criteria.get("bathrooms_min") is not None:
        params["bathrooms_min"] = int(criteria["bathrooms_min"])
    region_slug = _TRADEME_REGION_SLUGS.get(_single_region_key(criteria))
    if region_slug:
        return f"https://www.trademe.co.nz/a/property/residential/rent/{region_slug}?" + urlencode(params)
    areas = " ".join(criteria.get("areas") or [])
    if areas:
        params["search_string"] = areas
    return "https://www.trademe.co.nz/a/property/residential/rent/search?" + urlencode(params)


def realestate_page_url(criteria: dict, page: int = 1) -> str:
    params = {"page": page}
    if criteria.get("budget_min_weekly"):
        params["minp"] = int(criteria["budget_min_weekly"])
    if criteria.get("budget_max_weekly"):
        params["maxp"] = int(criteria["budget_max_weekly"])
    if criteria.get("bedrooms_min") is not None:
        params["minbe"] = int(criteria["bedrooms_min"])
    if criteria.get("bedrooms_max") is not None:
        params["maxbe"] = int(criteria["bedrooms_max"])
    if criteria.get("bathrooms_min") is not None:
        params["minba"] = int(criteria["bathrooms_min"])
    region_slug = _REALESTATE_REGION_SLUGS.get(_single_region_key(criteria))
    if region_slug:
        return f"https://www.realestate.co.nz/residential/rental/{region_slug}?" + urlencode(params)
    areas = " ".join(criteria.get("areas") or [])
    if areas:
        params["keywords"] = areas
    return "https://www.realestate.co.nz/residential/rental?" + urlencode(params)


def load_fixture_drafts(source: str):
    if source == "trademe":
        html = (FIXTURES / "trademe_search.html").read_text(encoding="utf-8")
        drafts = parse_trademe_html(html)
    else:
        html = (FIXTURES / "realestate_search.html").read_text(encoding="utf-8")
        drafts = parse_realestate_html(html)
    for draft in drafts:
        draft.fixture = True
        draft.acquisition = "scraper"
    return drafts


def _note(transport: str, count: int, detail: str) -> dict:
    return {"transport": transport, "count": count, "detail": detail}


def _short_error(exc: Exception) -> str:
    text = str(exc).lower()
    if "timed out" in text or "timeout" in text:
        return "the site did not respond in time"
    if "unreachable" in text or "connection" in text or "failed to perform" in text:
        return "could not connect"
    return str(exc).split("See http")[0].strip()[:160]


def collect_trademe(criteria: dict, settings: dict, fetch=None, sleeper=None, api_get=None) -> tuple[list, dict]:
    mode = settings.get("fixture_mode") or "auto"
    if mode == "always":
        drafts = load_fixture_drafts("trademe")
        return drafts, _note("fixture", len(drafts), "Fixture mode is set to always.")

    fetch = fetch or fetch_html
    sleeper = sleeper or polite_wait
    delay = float(settings.get("scrape_delay_seconds") or 3)
    pages = max(1, int(settings.get("scrape_max_pages") or 1))
    key = (settings.get("trademe_consumer_key") or "").strip()

    if key:
        try:
            drafts = _api_pages(criteria, settings, pages, delay, sleeper, api_get)
            if drafts:
                return drafts, _note("api", len(drafts), "Trade Me Rental search API.")
            if mode == "never":
                return [], _note("api", 0, "Trade Me API returned no listings.")
        except Exception as exc:
            if mode == "never":
                return [], _note("error", 0, f"Trade Me API failed: {exc}")
            # Fall through to the scraper, then fixtures.
            api_error = str(exc)
        else:
            api_error = ""
    else:
        api_error = ""

    try:
        html_parts = []
        for page in range(1, pages + 1):
            sleeper(delay)
            html_parts.append(fetch(trademe_page_url(criteria, page)))
        html = "\n".join(html_parts)
        if is_blocked(html):
            raise RuntimeError("Trade Me returned a block or challenge page")
        drafts = parse_trademe_html(html, url=trademe_page_url(criteria), adaptive=True)
        for draft in drafts:
            draft.acquisition = "scraper"
        if drafts:
            return drafts, _note("scraper", len(drafts), "Scrapling fetch of Trade Me search HTML.")
        if len(html) > 20000:
            return [], _note(
                "scraper",
                0,
                "Trade Me responded, but the parser found no listings. Update app/parsers/trademe.py.",
            )
        raise RuntimeError("Trade Me HTML parsed to zero listings")
    except Exception as exc:
        if mode == "never":
            return [], _note("error", 0, str(exc))
        drafts = load_fixture_drafts("trademe")
        detail = "Live Trade Me fetch was blocked or empty, so recorded fixtures were used."
        if api_error:
            detail = f"API failed ({api_error}). {detail}"
        elif not key:
            detail = f"No Trade Me API key. {detail}"
        detail = f"{detail} ({_short_error(exc)}.)"
        return drafts, _note("fixture", len(drafts), detail)


def _api_pages(criteria, settings, pages, delay, sleeper, api_get) -> list:
    rows = 50 if (settings.get("trademe_consumer_secret") or "").strip() else 25
    found = []
    for page in range(1, pages + 1):
        params = trademe_api_params(criteria, page, rows)
        if api_get:
            payload = api_get("https://api.trademe.co.nz/v1/Search/Property/Rental.json", params)
        else:
            sleeper(delay)
            payload = _live_api(params, settings)
        batch = parse_trademe_api(payload if isinstance(payload, dict) else {})
        if not batch:
            break
        found.extend(batch)
    deduped = []
    seen = set()
    for draft in found:
        draft.acquisition = "api"
        draft.fixture = False
        if draft.external_id in seen:
            continue
        seen.add(draft.external_id)
        deduped.append(draft)
    return deduped


def _live_api(params: dict, settings: dict) -> dict:
    import requests
    from requests_oauthlib import OAuth1

    key = (settings.get("trademe_consumer_key") or "").strip()
    secret = (settings.get("trademe_consumer_secret") or "").strip()
    auth = None
    if key and secret:
        token = (settings.get("trademe_oauth_token") or "").strip() or None
        token_secret = (settings.get("trademe_oauth_token_secret") or "").strip() or None
        auth = OAuth1(key, secret, token, token_secret)
    response = requests.get(
        "https://api.trademe.co.nz/v1/Search/Property/Rental.json",
        params=params,
        auth=auth,
        timeout=30,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )
    response.raise_for_status()
    return response.json()


def collect_realestate(criteria: dict, settings: dict, fetch=None, sleeper=None) -> tuple[list, dict]:
    mode = settings.get("fixture_mode") or "auto"
    if mode == "always":
        drafts = load_fixture_drafts("realestate")
        return drafts, _note("fixture", len(drafts), "Fixture mode is set to always.")
    fetch = fetch or fetch_html
    sleeper = sleeper or polite_wait
    delay = float(settings.get("scrape_delay_seconds") or 3)
    pages = max(1, int(settings.get("scrape_max_pages") or 1))
    try:
        html_parts = []
        for page in range(1, pages + 1):
            sleeper(delay)
            html_parts.append(fetch(realestate_page_url(criteria, page)))
        html = "\n".join(html_parts)
        if is_blocked(html):
            raise RuntimeError("realestate.co.nz returned a block or challenge page")
        drafts = parse_realestate_html(html, url=realestate_page_url(criteria), adaptive=True)
        for draft in drafts:
            draft.acquisition = "scraper"
        if drafts:
            return drafts, _note("scraper", len(drafts), "Scrapling fetch of realestate.co.nz search HTML.")
        if len(html) > 20000:
            return [], _note(
                "scraper",
                0,
                "realestate.co.nz responded, but the parser found no listings. Update app/parsers/realestate.py.",
            )
        raise RuntimeError("realestate.co.nz HTML parsed to zero listings")
    except Exception as exc:
        if mode == "never":
            return [], _note("error", 0, str(exc))
        drafts = load_fixture_drafts("realestate")
        return drafts, _note(
            "fixture",
            len(drafts),
            f"Live realestate.co.nz fetch was blocked or empty, so recorded fixtures were used ({_short_error(exc)}).",
        )


def fetch_trademe_page(criteria: dict, settings: dict, page: int, *, fetch=None, sleeper=None, api_get=None) -> tuple[list, dict]:
    """Fetch and parse a single page of Trade Me rental results."""
    fetch = fetch or fetch_html
    sleeper = sleeper or polite_wait
    delay = float(settings.get("scrape_delay_seconds") or 3)
    key = (settings.get("trademe_consumer_key") or "").strip()

    if key:
        try:
            rows = 50 if (settings.get("trademe_consumer_secret") or "").strip() else 25
            params = trademe_api_params(criteria, page, rows)
            if api_get:
                payload = api_get("https://api.trademe.co.nz/v1/Search/Property/Rental.json", params)
            else:
                sleeper(delay)
                payload = _live_api(params, settings)
            batch = parse_trademe_api(payload if isinstance(payload, dict) else {})
            for draft in batch:
                draft.acquisition = "api"
                draft.fixture = False
            return batch, _note("api", len(batch), "Trade Me Rental search API.")
        except Exception as exc:
            if (settings.get("fixture_mode") or "never") == "never":
                return [], _note("error", 0, f"Trade Me API failed: {exc}")

    try:
        sleeper(delay)
        url = trademe_page_url(criteria, page)
        html = fetch(url)
        if is_blocked(html):
            raise RuntimeError("Trade Me returned a block or challenge page")
        drafts = parse_trademe_html(html, url=url, adaptive=True)
        for draft in drafts:
            draft.acquisition = "scraper"
        return drafts, _note("scraper", len(drafts), "Scrapling fetch of Trade Me search HTML.")
    except Exception as exc:
        return [], _note("error", 0, str(exc))


def fetch_realestate_page(criteria: dict, settings: dict, page: int, *, fetch=None, sleeper=None) -> tuple[list, dict]:
    """Fetch and parse a single page of realestate.co.nz rental results."""
    fetch = fetch or fetch_html
    sleeper = sleeper or polite_wait
    delay = float(settings.get("scrape_delay_seconds") or 3)
    try:
        sleeper(delay)
        url = realestate_page_url(criteria, page)
        html = fetch(url)
        if is_blocked(html):
            raise RuntimeError("realestate.co.nz returned a block or challenge page")
        drafts = parse_realestate_html(html, url=url, adaptive=True)
        for draft in drafts:
            draft.acquisition = "scraper"
        return drafts, _note("scraper", len(drafts), "Scrapling fetch of realestate.co.nz search HTML.")
    except Exception as exc:
        return [], _note("error", 0, str(exc))
