import io
import json
from pathlib import Path

from openpyxl import load_workbook

from app.db import SessionLocal
from app.services.pipeline import run_saved_search
from app.services.settings_store import get_settings, save_settings
from app.sources.collect import collect_trademe

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


def _always_fixtures(client):
    client.put("/api/settings", json={"values": {"fixture_mode": "always", "enrich_on_run": False}})


def test_chat_form_run_merge_star_and_export(client, monkeypatch):
    sent = {}

    def fake_send(settings, subject, body):
        sent["subject"] = subject
        sent["body"] = body

    monkeypatch.setattr("app.services.pipeline.send_email", fake_send)
    no_key = client.post(
        "/api/chat",
        json={"message": "2 bedrooms in Ponsonby and Grey Lynn under $750 a week"},
    )
    assert no_key.status_code == 200
    assert no_key.json()["mode"] == "error"

    created = client.post(
        "/api/searches",
        json={
            "name": "Ponsonby 2 bed",
            "criteria": {
                "areas": ["Ponsonby", "Grey Lynn"],
                "bedrooms_min": 2,
                "budget_max_weekly": 750,
            },
            "email_alerts": True,
        },
    )
    assert created.status_code == 200
    search_id = created.json()["id"]
    criteria = created.json()["criteria"]
    assert criteria["bedrooms_min"] == 2
    assert criteria["budget_max_weekly"] == 750
    assert "Ponsonby" in criteria["areas"]
    assert "Grey Lynn" in criteria["areas"]

    _always_fixtures(client)
    run = client.post(f"/api/searches/{search_id}/run")
    assert run.status_code == 200
    summary = run.json()["summary"]
    assert summary["trademe"]["transport"] == "fixture"
    assert summary["realestate"]["transport"] == "fixture"
    assert summary["email_sent"] is True
    assert "Ponsonby" in sent["subject"] or "new rental" in sent["subject"].lower() or "Kete" in sent["subject"]
    assert "John" in sent["body"]

    results = client.get(f"/api/searches/{search_id}/results").json()
    assert len(results) == 5
    merged = next(row for row in results if "John" in row["address"] and len(row["listings"]) == 2)
    assert {item["source"] for item in merged["listings"]} == {"trademe", "realestate"}
    assert any(item["field"] == "rent_weekly" for item in merged["discrepancies"])
    assert all(row["is_new"] for row in results)
    assert all("John" not in row["address"] or "Flat 5" in row["address"] or len(row["listings"]) == 2 for row in results)
    flats = [row for row in results if "John" in row["address"]]
    assert len(flats) == 2

    starred = client.post("/api/favorites", json={"property_id": merged["id"]})
    assert starred.status_code == 200
    favorite = starred.json()
    assert "John" in favorite["snapshot"]["property"]["address"]
    updated = client.put(f"/api/favorites/{favorite['id']}", json={"notes": "Landlord replied quickly", "status": "viewed"})
    assert updated.json()["status"] == "viewed"
    exported = client.get("/api/favorites/export.xlsx")
    assert exported.status_code == 200
    book = load_workbook(io.BytesIO(exported.content))
    sheet = book.active
    assert "Landlord replied quickly" in [cell.value for row in sheet.iter_rows() for cell in row]
    results_xlsx = client.get(f"/api/searches/{search_id}/export.xlsx")
    assert results_xlsx.content[:2] == b"PK"

    paused = client.post(f"/api/searches/{search_id}/pause")
    assert paused.json()["paused"] is True

    updated_search = client.put(
        f"/api/searches/{search_id}",
        json={
            "name": "Newmarket 2 bed",
            "criteria": {
                "areas": ["Newmarket"],
                "bedrooms_min": 2,
                "budget_max_weekly": 800,
                "subjective_notes": "quiet, natural light",
            },
        },
    ).json()
    assert "Newmarket" in " ".join(updated_search["criteria"]["areas"])
    assert updated_search["criteria"]["bedrooms_min"] == 2
    assert updated_search["criteria"]["budget_max_weekly"] == 800
    assert updated_search["criteria"]["subjective_notes"]


def test_manual_form_and_blocked_fetch_falls_back(client):
    made = client.post(
        "/api/searches",
        json={
            "name": "Grey Lynn walk-up",
            "criteria": {"areas": ["Grey Lynn"], "bedrooms_min": 2, "budget_max_weekly": 800},
            "interval_minutes": 360,
            "email_alerts": False,
        },
    )
    assert made.status_code == 200
    drafts, note = collect_trademe(
        {"areas": ["Grey Lynn"], "bedrooms_min": 2, "budget_max_weekly": 800},
        {"fixture_mode": "auto", "scrape_delay_seconds": 1, "scrape_max_pages": 1, "trademe_consumer_key": ""},
        fetch=lambda url: (FIXTURES / "blocked.html").read_text(encoding="utf-8"),
        sleeper=lambda _delay: None,
    )
    assert note["transport"] == "fixture"
    assert drafts

    payload = json.loads((FIXTURES / "trademe_api.json").read_text(encoding="utf-8"))
    api_drafts, api_note = collect_trademe(
        {"areas": ["Newmarket"]},
        {"fixture_mode": "auto", "scrape_delay_seconds": 1, "scrape_max_pages": 1, "trademe_consumer_key": "key", "trademe_consumer_secret": "secret"},
        api_get=lambda url, params: payload,
        sleeper=lambda _delay: None,
    )
    assert api_note["transport"] == "api"
    assert api_drafts[0].acquisition == "api"


def test_stage2_cache_and_budget_skip(client):
    _always_fixtures(client)
    made = client.post(
        "/api/searches",
        json={
            "name": "Subjective",
            "criteria": {
                "areas": ["Ponsonby", "Grey Lynn"],
                "bedrooms_min": 2,
                "budget_max_weekly": 750,
                "subjective_notes": "quiet and good natural light",
            },
            "email_alerts": False,
        },
    )
    search_id = made.json()["id"]
    calls = {"n": 0}

    def judge(text, subjective):
        calls["n"] += 1
        assert "quiet" in subjective
        return True, "Looks quiet with daylight.", "fake-model"

    db = SessionLocal()
    try:
        settings = get_settings(db)
        settings["fixture_mode"] = "always"
        settings["enrich_on_run"] = False
        save_settings(db, settings)
        db.commit()
        run_saved_search(db, search_id, sleeper=lambda _delay: None, judge=judge)
        db.commit()
        first = calls["n"]
        assert first == 5
        run_saved_search(db, search_id, sleeper=lambda _delay: None, judge=judge)
        db.commit()
        assert calls["n"] == first
        results = client.get(f"/api/searches/{search_id}/results?include_rejected=true").json()
        assert results
        assert all(row["stage2_status"] == "pass" for row in results)
    finally:
        db.close()

    db = SessionLocal()
    try:
        settings = get_settings(db)
        settings["monthly_budget_usd"] = 0.01
        settings["fixture_mode"] = "always"
        settings["enrich_on_run"] = False
        from app.models import LlmCall

        db.add(LlmCall(provider="paid", model="gpt-4o-mini", purpose="stage2", cost_usd=1, status="ok", prompt_tokens=10, completion_tokens=10))
        save_settings(db, settings)
        db.commit()
        other = client.post(
            "/api/searches",
            json={
                "name": "Over budget",
                "criteria": {
                    "areas": ["Ponsonby"],
                    "bedrooms_min": 2,
                    "budget_max_weekly": 800,
                    "subjective_notes": "quiet",
                },
                "email_alerts": False,
            },
        ).json()["id"]
        run_saved_search(db, other, sleeper=lambda _delay: None, judge=judge)
        db.commit()
    finally:
        db.close()
    rejected = client.get(f"/api/searches/{other}/results").json()
    assert rejected
    assert all(row["stage2_status"] == "skipped_budget" for row in rejected)


def test_delisted_hidden_in_results_and_flagged_in_favorites(client, monkeypatch):
    from app.drafts import ListingDraft
    from app.services import pipeline

    search = client.post(
        "/api/searches",
        json={
            "name": "Delist test",
            "criteria": {"areas": ["Auckland"], "budget_max_weekly": 800, "bedrooms_min": 1},
            "interval_minutes": 1440,
        },
    ).json()
    sid = search["id"]

    draft_a = ListingDraft(
        source="trademe",
        external_id="tm-1",
        url="https://www.trademe.co.nz/a/property/residential/rent/auckland/listing/1",
        title="Flat A",
        address="10 Queen Street, Auckland",
        suburb="Auckland CBD",
        city="Auckland",
        bedrooms=2,
        bathrooms=1,
        parking=1,
        rent_weekly=550,
        property_type="apartment",
    )
    draft_b = ListingDraft(
        source="trademe",
        external_id="tm-2",
        url="https://www.trademe.co.nz/a/property/residential/rent/auckland/listing/2",
        title="Flat B",
        address="20 Queen Street, Auckland",
        suburb="Auckland CBD",
        city="Auckland",
        bedrooms=2,
        bathrooms=1,
        parking=1,
        rent_weekly=560,
        property_type="apartment",
    )

    pages_tm = {1: [draft_a, draft_b]}

    def fake_tm(criteria, settings, page, sleeper=None):
        return pages_tm.get(page, []), {"transport": "scraper", "count": len(pages_tm.get(page, [])), "detail": "ok"}

    def fake_re(criteria, settings, page, sleeper=None):
        return [], {"transport": "scraper", "count": 0, "detail": "ok"}

    monkeypatch.setattr(pipeline, "fetch_trademe_page", fake_tm)
    monkeypatch.setattr(pipeline, "fetch_realestate_page", fake_re)

    # Run 1: both A and B appear
    r1 = client.post(f"/api/searches/{sid}/run")
    assert r1.status_code == 200
    res1 = client.get(f"/api/searches/{sid}/results").json()
    assert len(res1) == 2
    prop_a = next(item for item in res1 if "10 Queen" in item["address"])
    # Star Flat A
    fav = client.post("/api/favorites", json={"property_id": prop_a["id"]}).json()
    assert fav["id"]

    # Run 2: Flat A (starred) and Flat B (unstarred) disappear while a new Flat C appears
    draft_c = ListingDraft(
        source="trademe",
        external_id="tm-3",
        url="https://www.trademe.co.nz/a/property/residential/rent/auckland/listing/3",
        title="Flat C",
        address="30 Queen Street, Auckland",
        suburb="Auckland CBD",
        city="Auckland",
        bedrooms=2,
        bathrooms=1,
        parking=1,
        rent_weekly=570,
        property_type="apartment",
    )
    prop_b = next(item for item in res1 if "20 Queen" in item["address"])
    pages_tm[1] = [draft_c]
    r2 = client.post(f"/api/searches/{sid}/run")
    assert r2.status_code == 200
    res2 = client.get(f"/api/searches/{sid}/results").json()
    assert len(res2) == 1
    assert "30 Queen" in res2[0]["address"]

    # Starred Flat A is kept and flagged delisted=True in Favourites
    favs = client.get("/api/favorites").json()
    assert len(favs) == 1
    assert favs[0]["delisted"] is True

    # Unstarred Flat B was permanently deleted from properties & listings
    from app.db import SessionLocal
    from app.models import Listing, Property

    with SessionLocal() as db:
        assert db.get(Property, prop_b["id"]) is None
        assert db.query(Listing).filter(Listing.property_id == prop_b["id"]).count() == 0
        assert db.get(Property, prop_a["id"]) is not None
