from app.enrichment.crime import PoliceCrimeEnricher, level_for_count, load_crime_csv
from app.enrichment.flood import AucklandFloodEnricher, classify_flood, in_auckland


def test_flood_classes():
    assert classify_flood(1, 0, 0)[0] == "high"
    assert classify_flood(0, 2, 0)[0] == "medium"
    assert classify_flood(0, 0, 3)[0] == "low"
    assert classify_flood(0, 0, 0)[0] == "low"
    assert classify_flood(None, None, None, outside=True)[0] == "not_applicable"
    assert classify_flood(None, None, None, failed=True)[0] == "unknown"
    assert in_auckland(-36.85, 174.76)
    assert not in_auckland(-41.29, 174.77)


def test_flood_enricher_uses_client_counts():
    calls = []

    def client(url, params):
        calls.append(params["geometry"])
        if "Flood_Plains" in url:
            return {"count": 0}
        if "Flood_Prone" in url:
            return {"count": 1}
        return {"count": 0}

    result = AucklandFloodEnricher(client=client).enrich({"lat": -36.86, "lng": 174.75, "city": "Auckland"})
    assert result.level == "medium"
    assert result.status == "ok"
    assert calls


def test_crime_csv_and_missing_file(tmp_path):
    path = tmp_path / "crime.csv"
    path.write_text("suburb,victimisations\nPonsonby,10\nGrey Lynn,40\nManukau,90\n", encoding="utf-8")
    counts = load_crime_csv(path)
    assert counts["ponsonby"] == 10
    assert level_for_count(10, list(counts.values())) == "low"
    assert level_for_count(90, list(counts.values())) == "high"
    found = PoliceCrimeEnricher(str(path)).enrich({"suburb": "Grey Lynn"})
    assert found.status == "ok"
    assert "Grey Lynn" in found.detail
    assert "New Zealand Police" in found.detail
    assert "not this house" in found.detail
    missing = PoliceCrimeEnricher("").enrich({"suburb": "Ponsonby"})
    assert missing.level == "unknown"
    assert "policedata" in missing.detail
