from __future__ import annotations

from app.drafts import ListingDraft
from app.parsers.common import dedupe_drafts, draft_from_mapping, drafts_from_html
from app.parsers.html_cards import TRADEME_SELECTORS, parse_cards


def parse_trademe_api(payload: dict) -> list[ListingDraft]:
    items = []
    if isinstance(payload, dict):
        items = payload.get("List") or payload.get("list") or []
    drafts = []
    for item in items:
        draft = draft_from_mapping(item, "trademe", acquisition="api")
        if draft:
            draft.acquisition = "api"
            drafts.append(draft)
    return dedupe_drafts(drafts)


def parse_trademe_html(html: str, url: str = "", adaptive: bool = False) -> list[ListingDraft]:
    from_json = drafts_from_html(html, "trademe")
    if from_json:
        return from_json
    return parse_cards(html, "trademe", TRADEME_SELECTORS, url=url, adaptive=adaptive)
