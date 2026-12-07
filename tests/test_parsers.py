import json
from pathlib import Path

from app.parsers.realestate import parse_realestate_html
from app.parsers.trademe import parse_trademe_api, parse_trademe_html
from app.sources.http import is_blocked

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def test_trademe_jsonld_fixture():
    drafts = parse_trademe_html((FIXTURES / "trademe_search.html").read_text(encoding="utf-8"))
    by_id = {item.external_id: item for item in drafts}
    assert set(by_id) >= {"4001001", "4001002", "4001005", "4001006", "4001007"}
    flat = by_id["4001001"]
    assert flat.rent_weekly == 720
    assert flat.bedrooms == 2
    assert flat.suburb == "Ponsonby"
    assert flat.property_type == "apartment"
    assert flat.acquisition == "scraper"
    assert by_id["4001007"].lat == -36.859
    assert by_id["4001007"].property_type == "townhouse"
    assert by_id["4001006"].parking == 0


def test_trademe_card_selectors_and_monthly_rent():
    drafts = parse_trademe_html((FIXTURES / "trademe_cards.html").read_text(encoding="utf-8"))
    assert len(drafts) == 1
    assert drafts[0].external_id == "88001"
    assert drafts[0].rent_weekly == 600
    assert drafts[0].address.startswith("9 Example Road")
    assert "example-9.jpg" in drafts[0].photos[0]


def test_realestate_next_data_and_cards():
    drafts = parse_realestate_html((FIXTURES / "realestate_search.html").read_text(encoding="utf-8"))
    by_id = {item.external_id: item for item in drafts}
    assert by_id["RE9001"].rent_weekly == 735
    assert by_id["RE9001"].url.startswith("https://www.realestate.co.nz/")
    assert by_id["RE9003"].parking == 0
    cards = parse_realestate_html((FIXTURES / "realestate_cards.html").read_text(encoding="utf-8"))
    assert cards[0].suburb == "Takapuna"
    assert cards[0].bedrooms == 2
    assert cards[0].rent_weekly == 800


def test_trademe_api_shape():
    payload = json.loads((FIXTURES / "trademe_api.json").read_text(encoding="utf-8"))
    drafts = parse_trademe_api(payload)
    assert len(drafts) == 1
    listing = drafts[0]
    assert listing.acquisition == "api"
    assert listing.external_id == "555001"
    assert listing.rent_weekly == 610
    assert listing.lat == -36.87
    assert listing.suburb == "Newmarket"
    assert "trademe.co.nz" in listing.url


def test_realestate_live_tile_hooks():
    drafts = parse_realestate_html((FIXTURES / "realestate_tiles.html").read_text(encoding="utf-8"))
    assert len(drafts) == 1
    assert drafts[0].external_id == "43182301"
    assert drafts[0].rent_weekly == 600
    assert drafts[0].bedrooms == 2
    assert drafts[0].bathrooms == 1
    assert drafts[0].property_type == "apartment"
    assert drafts[0].address.startswith("411/147 Nelson Street")
    assert drafts[0].url.startswith("https://www.realestate.co.nz/")


def test_block_page_detection():
    assert is_blocked((FIXTURES / "blocked.html").read_text(encoding="utf-8"))
    assert not is_blocked((FIXTURES / "trademe_search.html").read_text(encoding="utf-8"))
    # A normal page can mention reCAPTCHA in config without being a challenge.
    assert not is_blocked("<html><head><title>Rentals</title></head><body>" + ("recaptchaSiteKey " * 80) + "</body></html>")
