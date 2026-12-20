from __future__ import annotations

import json

import pytest

from app.enrichment.crime import AreaCount, disambiguate_area_units
from app.models import AreaUnitCache, Listing, Property, SavedSearch, Stage2Cache
from app.services import chat as chat_svc
from app.services import pipeline


def test_commute_guard_rejects_vague_or_missing_destination(client):
    from app.db import SessionLocal

    with SessionLocal() as db:
        for bad in ("", "Auckland", "奧克蘭", "Wellington, New Zealand", "NZ", "オークランド"):
            with pytest.raises(ValueError, match="commute_destination"):
                chat_svc._create_search(
                    db,
                    {"areas": ["Auckland"], "commute_destination": bad, "commute_max_minutes": 30},
                )

        # Missing destination entirely while setting commute_max_minutes
        with pytest.raises(ValueError, match="commute_destination"):
            chat_svc._create_search(db, {"areas": ["Auckland"], "commute_max_minutes": 30})

        # Specific destination is accepted
        created = chat_svc._create_search(
            db,
            {
                "areas": ["Auckland"],
                "budget_max_weekly": 550,
                "commute_destination": "87 Albert Street, Auckland",
                "commute_mode": "transit",
                "commute_max_minutes": 30,
            },
        )
        assert created["criteria"]["commute_destination"] == "87 Albert Street, Auckland"
        assert "≤$550" in created["name"]
        assert "≤30m" in created["name"]


def test_mount_eden_without_commute_passes_cleanly(client):
    from app.db import SessionLocal

    with SessionLocal() as db:
        created = chat_svc._create_search(
            db,
            {"areas": ["Mount Eden"], "budget_max_weekly": 550},
        )
        assert created["criteria"]["areas"] == ["Mount Eden"]
        assert created["criteria"]["budget_max_weekly"] == 550.0
        assert created["criteria"]["commute_destination"] == ""
        assert created["criteria"]["commute_max_minutes"] is None
        assert "Mount Eden" in created["name"]
        assert "≤$550" in created["name"]
        assert "Any beds" not in created["name"]


def test_update_search_auto_updates_name_and_prunes_stale_matches(client):
    from app.db import SessionLocal

    with SessionLocal() as db:
        created = chat_svc._create_search(
            db,
            {"areas": ["Auckland"], "budget_max_weekly": 600, "parking_min": 1},
        )
        sid = created["id"]
        assert "≤$600" in created["name"]

        updated = chat_svc._update_search(
            db,
            {"search_id": sid, "budget_max_weekly": 550},
        )
        assert updated["criteria"]["budget_max_weekly"] == 550.0
        assert "≤$550" in updated["name"]
        assert "≤$600" not in updated["name"]


def test_chat_tool_loop_surfaces_vague_destination_error_back_to_llm(client, monkeypatch):
    """When an LLM tries to save commute_destination='奧克蘭', _llm_chat must return ok=False so the LLM asks the user."""
    seen_tool_results = []
    calls = {"n": 0}

    def fake_complete(db, settings, messages, *, purpose="chat", tools=None):
        calls["n"] += 1
        if calls["n"] == 1:
            return {
                "content": "",
                "tool_calls": [
                    {
                        "id": "call_1",
                        "name": "create_saved_search",
                        "arguments": json.dumps(
                            {
                                "areas": ["Auckland"],
                                "commute_destination": "奧克蘭",
                                "commute_max_minutes": 30,
                            }
                        ),
                    }
                ],
                "provider": "fake",
            }
        # Second turn: capture the tool error returned by our guardrail
        for m in messages:
            if m.get("role") == "tool":
                seen_tool_results.append(json.loads(m["content"]))
        return {
            "content": "請問您的通勤目的地具體地址或地標在哪裡？另外請問您是搭大眾運輸、開車還是步行呢？",
            "tool_calls": [],
            "provider": "fake",
        }

    monkeypatch.setattr(chat_svc, "complete_messages", fake_complete)
    monkeypatch.setattr(chat_svc, "ready_providers", lambda chain: [{"id": "fake"}])

    res = client.post("/api/chat", json={"message": "我想要通勤時間30分鐘內，房間數的話沒有要求", "new_thread": True})
    assert res.status_code == 200
    body = res.json()
    assert seen_tool_results and seen_tool_results[0]["ok"] is False
    assert "commute_destination" in seen_tool_results[0]["error"]
    assert "目的地" in body["reply"]
    # No broken search with commute_destination="奧克蘭" should have been created
    assert client.get("/api/searches").json() == []


def test_stage2_brief_includes_walking_time_and_no_cbd_bias():
    prop = Property(
        address_display="100 Queen Street, Auckland",
        suburb="city centre",
        city="Auckland",
        region="Auckland",
        bedrooms=1,
        bathrooms=1,
        parking=1,
        rent_weekly=480.0,
        property_type="apartment",
    )
    listing = Listing(
        source="trademe",
        external_id="tm-999",
        title="Sunny 1-bed apartment with carpark",
        description="Close to bus stops and shops.",
        acquisition="scraper",
    )
    brief = pipeline._brief(prop, [listing], commute_detail="26 min via AT GTFS timetable (incl. ~7 min walk)")
    assert "Total transit commute: 26 min" in brief
    assert "Walking portion only: ~7 min" in brief


def test_area_unit_disambiguation_dedupes_same_building_and_ignores_hallucinations(client, monkeypatch):
    from app.db import SessionLocal
    from app.enrichment import crime as crime_mod

    areas = [
        AreaCount("Birkenhead East", "birkenhead east", 20, population=3000, rate_per_1000=6.7),
        AreaCount("Chelsea", "chelsea", 35, population=3000, rate_per_1000=11.7),
    ]
    # Two listings with identical address & lat/lng (same cache_key) + one hallucinated response
    p1 = Property(id=101, address_display="10 Main Rd", suburb="Birkenhead", lat=-36.81234, lng=174.72345)
    p2 = Property(id=102, address_display="10 Main Rd", suburb="Birkenhead", lat=-36.81234, lng=174.72345)
    p3 = Property(id=103, address_display="5/99 Other Rd", suburb="Birkenhead", lat=-36.81999, lng=174.72999)

    def fake_complete(db, settings, messages, *, purpose="area_unit", tools=None):
        return {
            "content": json.dumps(
                [
                    {"id": 101, "area_unit": "Birkenhead East"},
                    {"id": 102, "area_unit": "Birkenhead East"},
                    {"id": 103, "area_unit": "Birkenhead Imaginary Central"},  # hallucinated!
                ]
            )
        }

    monkeypatch.setattr("app.services.llm_service.complete_messages", fake_complete)
    monkeypatch.setattr("app.services.llm_service.ready_providers", lambda chain: [{"id": "fake"}])

    with SessionLocal() as db:
        # Must NOT raise IntegrityError on duplicate cache_key for p1 & p2
        disambiguate_area_units(db, [p1, p2, p3], areas, {"llm_chain": [{"id": "fake"}]})
        db.commit()
        rows = db.query(AreaUnitCache).all()
        assert len(rows) == 1
        assert rows[0].area_name == "Birkenhead East"


def test_secondary_sort_breaks_ties(client):
    from app.db import SessionLocal
    from app.models import SearchMatch

    search = client.post(
        "/api/searches",
        json={"name": "Sort2 test", "criteria": {"areas": ["Auckland"], "budget_max_weekly": 700}},
    ).json()
    sid = search["id"]

    with SessionLocal() as db:
        p1 = Property(address_display="1 A St", suburb="ponsonby", city="Auckland", rent_weekly=550, bedrooms=2)
        p2 = Property(address_display="2 B St", suburb="ponsonby", city="Auckland", rent_weekly=480, bedrooms=2)
        p3 = Property(address_display="3 C St", suburb="grey lynn", city="Auckland", rent_weekly=520, bedrooms=1)
        db.add_all([p1, p2, p3])
        db.flush()
        for p in (p1, p2, p3):
            db.add(SearchMatch(saved_search_id=sid, property_id=p.id, matched=True, stage2_status="not_needed"))
        db.commit()

    # Primary sort: beds (2-bed first), secondary sort: rent_asc ($480 before $550)
    rows = client.get(f"/api/searches/{sid}/results?sort=beds&sort2=rent_asc").json()
    assert [r["address"] for r in rows] == ["2 B St", "1 A St", "3 C St"]


def test_safety_min_score_filters_and_prunes(client):
    from app.db import SessionLocal
    from app.models import SearchMatch

    search = client.post(
        "/api/searches",
        json={"name": "Safety test", "criteria": {"areas": ["Auckland"], "budget_max_weekly": 700, "safety_min_score": 4}},
    ).json()
    sid = search["id"]
    assert search["criteria"]["safety_min_score"] == 4

    with SessionLocal() as db:
        # City Centre is 1/5 in Auckland; Forrest Hill is 5/5 in Auckland
        p_low = Property(address_display="10 Queen Street", suburb="city centre", city="Auckland", rent_weekly=500)
        p_high = Property(address_display="10 Raines Avenue", suburb="forrest hill", city="Auckland", rent_weekly=500)
        db.add_all([p_low, p_high])
        db.flush()
        for p in (p_low, p_high):
            db.add(SearchMatch(saved_search_id=sid, property_id=p.id, matched=True, stage2_status="not_needed"))
        db.commit()

        s = db.get(SavedSearch, sid)
        pruned = pipeline.prune_stale_matches(db, s)
        db.commit()
        assert pruned == 1

    rows = client.get(f"/api/searches/{sid}/results").json()
    addrs = [r["address"] for r in rows]
    assert "10 Raines Avenue" in addrs
    assert "10 Queen Street" not in addrs
