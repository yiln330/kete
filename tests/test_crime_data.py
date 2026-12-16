import json
import time
import zipfile
from datetime import date
from pathlib import Path

from app.enrichment.crime import PoliceCrimeEnricher, load_crime_areas
from app.enrichment.crime_match import AreaCount, match_areas
from app.enrichment.police_extract import (
    clean_name,
    filter_area_rows,
    find_hyper,
    last_12_months,
    split_auckland,
    write_csv,
)
from app.services import crime_update

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "crime"


def test_clean_name_strips_trailing_periods_and_drops_unassigned():
    assert clean_name("Ponsonby East.") == "Ponsonby East"
    assert clean_name("999999.") == "999999"
    assert clean_name(None) == ""
    rows, dropped = filter_area_rows(
        [
            ("Ponsonby East.", "Auckland.", 10),
            ("Ponsonby West.", "Auckland.", 5),
            ("999999.", "Auckland.", 99),
            ("999999", "Wellington.", 3),
            ("", "Auckland.", 1),
            ("Te Aro.", "Wellington.", 7),
        ]
    )
    assert dropped == 103
    assert rows == [
        ("Ponsonby East", "Auckland", 10),
        ("Ponsonby West", "Auckland", 5),
        ("Te Aro", "Wellington", 7),
    ]
    auckland, nz = split_auckland(rows)
    assert auckland == [("Ponsonby East", 10), ("Ponsonby West", 5)]
    assert [name for name, _count in nz] == ["Ponsonby East", "Ponsonby West", "Te Aro"]


def test_last_12_months_and_hyper_choice(tmp_path):
    assert last_12_months(date(2026, 10, 1)) == (date(2025, 11, 1), date(2026, 10, 1))
    workbook = tmp_path / "book.twb"
    with zipfile.ZipFile(workbook, "w") as archive:
        archive.writestr("Data/Tableau Data/geometry.hyper", b"big")
        archive.writestr("Data/Victim TimePlace/VICTIM_TIMEPLACE.hyper", b"small")
    found = find_hyper(workbook, tmp_path / "out")
    assert found.name == "VICTIM_TIMEPLACE.hyper"
    assert found.read_bytes() == b"small"
    dest = tmp_path / "out.csv"
    write_csv(dest, [("Te Aro", 7)])
    assert "Te Aro,7" in dest.read_text(encoding="utf-8")


def test_listing_suburbs_match_area_units_or_stay_unknown():
    areas = load_crime_areas(FIXTURES / "auckland_suburb_victimisations.csv")
    ponsonby = match_areas("Ponsonby", areas)
    assert ponsonby is not None
    assert ponsonby.how == "prefix"
    assert len(ponsonby.areas) == 2
    assert ponsonby.rate_per_1000 is not None and ponsonby.rate_per_1000 > 0
    assert "Ponsonby East" in ponsonby.label
    grey = match_areas("Grey Lynn", areas)
    assert grey is not None and len(grey.areas) == 2
    eden = match_areas("Mt Eden", areas)
    assert eden is not None and eden.how == "prefix" and len(eden.areas) == 3
    # Multi-area match uses median rather than summing all sub-areas
    assert eden.count <= max(a.count for a in eden.areas)
    assert eden.count >= min(a.count for a in eden.areas)
    heliers = match_areas("St Heliers", areas)
    assert heliers is not None and heliers.how == "exact"
    spaced = match_areas("New Market", areas)
    assert spaced is not None and spaced.areas[0].name == "Newmarket"
    cbd = match_areas("Auckland CBD", areas)
    assert cbd is not None and cbd.how == "alias" and len(cbd.areas) == 3
    assert match_areas("Atlantis", areas) is None
    result = PoliceCrimeEnricher(str(FIXTURES / "auckland_suburb_victimisations.csv")).enrich({"suburb": "Ponsonby"})
    assert result.level in {"low", "medium", "high"}
    assert "Area Unit" in result.detail
    assert "Source: New Zealand Police, CC BY 4.0" in result.detail
    assert "Nov 2025" in result.detail


def test_update_skips_current_workbook_and_deletes_a_new_one(client, monkeypatch, tmp_path):
    crime_update._job.update(state="idle", progress="", error="")
    current = tmp_path / "nz_suburb_victimisations.csv"
    write_csv(current, [("Te Aro", 4)])
    crime_update.save_stored_meta(
        {
            "period_start": "2025-11-01",
            "period_end": "2026-10-01",
            "rows": 1,
            "victimisations": 4,
            "scope": "new zealand",
            "origin": "nz_police_workbook",
            "csv_path": str(current),
            "source_etag": '"abc"',
            "updated_at": "2026-11-30T00:00:00Z",
        }
    )
    downloads = {"n": 0}

    def identity():
        return {"etag": '"abc"', "last_modified": "", "content_length": "10"}

    def download(dest, on_progress=None):
        downloads["n"] += 1
        dest.write_bytes(b"should-not-run")

    monkeypatch.setattr(crime_update, "remote_identity", identity)
    monkeypatch.setattr(crime_update, "download_workbook", download)
    response = client.post("/api/crime/update")
    assert response.status_code == 200
    for _ in range(40):
        status = client.get("/api/crime/status").json()
        if status["state"] != "running":
            break
        time.sleep(0.05)
    assert status["state"] == "current"
    assert downloads["n"] == 0

    crime_update._job.update(state="idle", progress="", error="")

    def changed():
        return {"etag": '"new"', "last_modified": "Mon, 30 Nov 2026 20:02:00 GMT", "content_length": "3"}

    def download_new(dest, on_progress=None):
        downloads["n"] += 1
        dest.write_bytes(b"workbook-bytes")
        if on_progress:
            on_progress(1, 1)

    def build(workbook, outdir):
        assert workbook.read_bytes() == b"workbook-bytes"
        write_csv(outdir / "nz_suburb_victimisations.csv", [("Te Aro", 9), ("Ponsonby East", 2)])
        return {
            "period_start": "2025-11-01",
            "period_end": "2026-10-01",
            "nz_rows": 2,
            "nz_victimisations": 11,
            "auckland_rows": 1,
            "auckland_victimisations": 2,
            "unassigned_victimisations_excluded": 4,
        }

    monkeypatch.setattr(crime_update, "remote_identity", changed)
    monkeypatch.setattr(crime_update, "download_workbook", download_new)
    monkeypatch.setattr(crime_update, "build_from_workbook", build)
    assert client.post("/api/crime/update").status_code == 200
    for _ in range(40):
        status = client.get("/api/crime/status").json()
        if status["state"] not in {"running", "idle"}:
            break
        time.sleep(0.05)
    assert status["state"] == "ok"
    assert downloads["n"] == 1
    assert not (crime_update.crime_dir() / "VictimisationsTimeandPlace.twb").exists()
    saved = json.loads((crime_update.crime_dir() / "crime_meta.json").read_text(encoding="utf-8"))
    assert saved["source_etag"] == '"new"'
    assert saved["rows"] == 2
    areas = load_crime_areas(saved["csv_path"])
    assert any(area.name == "Te Aro" and area.count == 9 for area in areas)
    settings = client.get("/api/settings").json()
    assert settings["crime_csv_path"] == saved["csv_path"]


def test_scoped_1_to_5_safety_score():
    from app.enrichment.crime import resolve_scoped_crime_areas, score_for_count, score_suburb_in_scope

    # 5 = safest (lowest victimisations), 1 = highest crime
    sample = [10, 50, 100, 300, 1000]
    assert score_for_count(10, sample) == 5
    assert score_for_count(50, sample) == 4
    assert score_for_count(100, sample) == 3
    assert score_for_count(300, sample) == 2
    assert score_for_count(1000, sample) == 1

    # Auckland search uses Auckland-only Area Units (excluding oceanic/inlet)
    areas, scope, _ = resolve_scoped_crime_areas({}, {"areas": ["Auckland"]})
    assert scope == "Auckland"
    assert 400 <= len(areas) <= 420
    assert all(not a.name.lower().startswith(("oceanic-", "inlet-")) for a in areas)
    cbd = score_suburb_in_scope("Auckland CBD", areas, scope)
    heliers = score_suburb_in_scope("St Heliers", areas, scope)
    assert cbd["crime_score"] == 1
    assert heliers["crime_score"] >= 4
    assert heliers["crime_score"] > cbd["crime_score"]
