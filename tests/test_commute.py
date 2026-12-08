from app.db import SessionLocal
from app.enrichment.commute import CommuteResult, parse_duration_minutes
from app.services.pipeline import run_saved_search


def test_parse_duration_minutes():
    assert parse_duration_minutes("1800s") == 30
    assert parse_duration_minutes("1801s") == 31
    assert parse_duration_minutes("45s") == 1
    assert parse_duration_minutes("") is None


def test_commute_chat_extraction_settings_and_strict_prefilter(client):
    # 1. Chat requires a configured AI model key (no offline parser fallback)
    res = client.post(
        "/api/chat",
        json={"message": "我預算是600以內，距離87 albert street auckland central 30分鐘內可以坐公車到達"},
    )
    assert res.status_code == 200
    assert res.json()["mode"] == "error"

    created = client.post(
        "/api/searches",
        json={
            "name": "Commute test",
            "criteria": {
                "areas": ["Ponsonby", "Grey Lynn"],
                "bedrooms_min": 2,
                "budget_max_weekly": 800,
                "commute_destination": "87 Albert Street, Auckland",
                "commute_mode": "transit",
                "commute_max_minutes": 30,
            },
            "email_alerts": False,
        },
    )
    assert created.status_code == 200
    search_id = created.json()["id"]

    # 2. Missing Google Maps API key blocks unfiltered listings and reports missing_key
    client.put(
        "/api/settings",
        json={"values": {"fixture_mode": "always", "enrich_on_run": False}},
    )
    client.put(
        f"/api/searches/{search_id}",
        json={
            "criteria": {
                "areas": ["Ponsonby", "Grey Lynn"],
                "bedrooms_min": 2,
                "budget_max_weekly": 800,
                "commute_destination": "87 Albert Street, Auckland",
                "commute_mode": "transit",
                "commute_max_minutes": 30,
            },
            "email_alerts": False,
        },
    )
    run_no_key = client.post(f"/api/searches/{search_id}/run")
    assert run_no_key.status_code == 200
    assert run_no_key.json()["summary"]["commute"]["status"] == "missing_key"
    assert client.get(f"/api/searches/{search_id}/results").json() == []

    # 3. Saving Google Maps API key masks it in public settings
    saved = client.put("/api/settings", json={"values": {"google_maps_api_key": "AIzaSyTEST123456"}}).json()
    assert saved["google_maps_api_key_set"] is True
    assert saved["google_maps_api_key"].startswith("••••")

    # 4. With commute lookup, only <= 30 min listings appear, and second run uses cache
    calls = {"n": 0}

    def fake_lookup(prop, destination, mode):
        calls["n"] += 1
        assert destination == "87 Albert Street, Auckland"
        assert mode == "transit"
        if "John" in (prop.address_display or ""):
            return CommuteResult(18, "ok", "18 min")
        return CommuteResult(42, "ok", "42 min")

    db = SessionLocal()
    try:
        summary1 = run_saved_search(db, search_id, sleeper=lambda _d: None, commute_lookup=fake_lookup)
        db.commit()
        first_calls = calls["n"]
        assert first_calls > 0
        assert summary1["commute"]["status"] == "ok"
        assert summary1["commute"]["filtered_out"] > 0

        # Second run should hit CommuteCache and make 0 additional lookups
        run_saved_search(db, search_id, sleeper=lambda _d: None, commute_lookup=fake_lookup)
        db.commit()
        assert calls["n"] == first_calls
    finally:
        db.close()

    rows = client.get(f"/api/searches/{search_id}/results").json()
    assert rows
    assert all("John" in row["address"] for row in rows)
    assert all(row["commute_minutes"] == 18 for row in rows)
    assert all("google.com/maps/dir/" in (row.get("commute_maps_url") or "") for row in rows)


def test_at_gtfs_build_and_estimate(tmp_path):
    import zipfile

    from app.enrichment.at_gtfs import build_gtfs_index, estimate_auckland_transit_minutes

    zip_path = tmp_path / "gtfs.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr(
            "stops.txt",
            "stop_id,stop_name,stop_lat,stop_lon\n"
            "S1,Ponsonby Rd,-36.8560,174.7460\n"
            "S2,K Rd,-36.8580,174.7580\n"
            "S3,Albert St,-36.8464,174.7641\n"
            "S4,Far South,-36.9800,174.8800\n",
        )
        zf.writestr("calendar.txt", "service_id,monday,tuesday,wednesday\nWK,1,1,1\n")
        zf.writestr("routes.txt", "route_id,route_short_name\nR1,INN\n")
        zf.writestr("trips.txt", "trip_id,route_id,service_id\nT1,R1,WK\n")
        zf.writestr(
            "stop_times.txt",
            "trip_id,arrival_time,departure_time,stop_id,stop_sequence\n"
            "T1,08:00:00,08:00:00,S1,1\n"
            "T1,08:06:00,08:06:00,S2,2\n"
            "T1,08:12:00,08:12:00,S3,3\n",
        )

    db_path = tmp_path / "at_gtfs.sqlite"
    stats = build_gtfs_index(zip_path, db_path)
    assert stats["stops"] == 3
    assert stats["edges"] == 2

    # Near S1 (Ponsonby) -> near S3 (87 Albert St): ~12 min ride + walk + wait => well under 30 min
    mins = estimate_auckland_transit_minutes(db_path, -36.8562, 174.7462, -36.8464, 174.7641)
    assert mins is not None and 10 <= mins <= 25

    # Far away from any stop -> None
    far = estimate_auckland_transit_minutes(db_path, -37.05, 174.95, -36.8464, 174.7641)
    assert far is None
