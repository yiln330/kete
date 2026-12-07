from app.dedup import group_listings, should_merge
from app.drafts import ListingDraft
from app.normalize import parse_address, parse_rent_weekly


def _item(**kwargs):
    base = dict(
        source="trademe",
        external_id="1",
        address="12 Valley Road, Mount Eden, Auckland",
        suburb="Mount Eden",
        city="Auckland",
        bedrooms=2,
        bathrooms=1,
        parking=1,
        rent_weekly=700,
        property_type="house",
        photos=["https://images.example/a/valley-12.jpg"],
    )
    base.update(kwargs)
    return ListingDraft(**base)


def test_address_normalisation_collapses_street_and_suburb_aliases():
    left = parse_address("Flat 2, 45 John Street, Ponsonby, Auckland")
    right = parse_address("2/45 John St, Ponsonby")
    assert left.key == right.key
    mount = parse_address("12 Valley Road, Mt Eden, Auckland")
    saint = parse_address("4 St Marys Road, Saint Heliers, Auckland")
    assert mount.suburb == "mount eden"
    assert saint.street == "saint marys road"
    assert parse_address("10 Queen St, Auckland CBD").street == "queen street"


def test_same_home_merges_and_flags_rent():
    trade = _item(source="trademe", external_id="a", address="2/45 John St, Ponsonby, Auckland", suburb="Ponsonby", rent_weekly=720)
    other = _item(
        source="realestate",
        external_id="b",
        address="Flat 2, 45 John Street, Ponsonby, Auckland",
        suburb="Ponsonby",
        rent_weekly=735,
        photos=["https://cdn.example/john-45-a.jpg"],
    )
    trade.photos = ["https://images.example/john-45-a.jpg"]
    decision = should_merge(trade, other)
    assert decision.merge
    assert any(item["field"] == "rent_weekly" for item in decision.discrepancies)


def test_different_units_and_numbers_stay_apart():
    one = _item(external_id="1", address="Flat 2, 45 John Street, Ponsonby", suburb="Ponsonby", photos=["https://x/same.jpg"])
    two = _item(source="realestate", external_id="2", address="Flat 5, 45 John Street, Ponsonby", suburb="Ponsonby", photos=["https://y/same.jpg"])
    three = _item(source="realestate", external_id="3", address="46 John Street, Ponsonby", suburb="Ponsonby")
    assert not should_merge(one, two).merge
    assert "unit differs" in should_merge(one, two).reasons
    assert not should_merge(one, three).merge


def test_bedroom_mismatch_and_wild_rent_do_not_merge():
    base = _item(address="8 Brown Street, Grey Lynn", suburb="Grey Lynn")
    other_beds = _item(source="realestate", external_id="x", address="8 Brown St, Grey Lynn", suburb="Grey Lynn", bedrooms=4)
    other_rent = _item(source="realestate", external_id="y", address="8 Brown St, Grey Lynn", suburb="Grey Lynn", rent_weekly=2000)
    assert not should_merge(base, other_beds).merge
    assert not should_merge(base, other_rent).merge


def test_mount_eden_alias_groups_together():
    items = [
        _item(external_id="1", address="12 Valley Rd, Mt Eden, Auckland", suburb="Mt Eden"),
        _item(source="realestate", external_id="2", address="12 Valley Road, Mount Eden", suburb="Mount Eden", rent_weekly=710),
        _item(source="realestate", external_id="3", address="99 Dominion Road, Mount Eden", suburb="Mount Eden"),
    ]
    groups = group_listings(items)
    assert len(groups) == 2
    assert parse_rent_weekly("$2,600 per month") == 600
