from app.budget import decide_budget, estimate_cost
from app.filters import passes_hard_filters, stage2_visible


def prop(**kwargs):
    base = {
        "address": "8 Brown Street, Grey Lynn, Auckland",
        "suburb": "Grey Lynn",
        "city": "Auckland",
        "region": "Auckland",
        "bedrooms": 2,
        "bathrooms": 1,
        "parking": 1,
        "rent_weekly": 690,
        "property_type": "house",
        "flood_risk": "unknown",
        "title": "House",
    }
    base.update(kwargs)
    return base


CRITERIA = {
    "budget_min_weekly": None,
    "budget_max_weekly": 750,
    "areas": ["Ponsonby", "Grey Lynn"],
    "bedrooms_min": 2,
    "bedrooms_max": None,
    "bathrooms_min": 1,
    "parking_min": 1,
    "property_types": [],
    "flood_risk_preference": "any",
    "subjective_notes": "",
}


def test_hard_filters_accept_a_matching_home():
    assert passes_hard_filters(prop(), CRITERIA)


def test_budget_area_rooms_type_and_flood():
    assert not passes_hard_filters(prop(rent_weekly=900), CRITERIA)
    assert not passes_hard_filters(prop(suburb="Parnell", address="1 Birdwood Crescent, Parnell"), CRITERIA)
    assert not passes_hard_filters(prop(bedrooms=1), CRITERIA)
    assert not passes_hard_filters(prop(bathrooms=0), CRITERIA)
    assert not passes_hard_filters(prop(parking=0), CRITERIA)
    typed = dict(CRITERIA, property_types=["apartment"])
    assert not passes_hard_filters(prop(property_type="house"), typed)
    assert passes_hard_filters(prop(property_type=""), typed)
    high = dict(CRITERIA, flood_risk_preference="avoid_high")
    assert not passes_hard_filters(prop(flood_risk="high"), high)
    assert passes_hard_filters(prop(flood_risk="unknown"), high)
    medium = dict(CRITERIA, flood_risk_preference="avoid_medium_and_high")
    assert not passes_hard_filters(prop(flood_risk="medium"), medium)
    assert passes_hard_filters(prop(rent_weekly=None), CRITERIA)


def test_mount_alias_matches_area_text():
    assert passes_hard_filters(prop(suburb="Mt Eden", address="12 Valley Road, Mt Eden"), {"areas": ["Mount Eden"], "flood_risk_preference": "any"})


def test_stage2_visibility_and_budget_math():
    assert stage2_visible("pass")
    assert stage2_visible("skipped_budget")
    assert not stage2_visible("fail")
    assert stage2_visible("fail", include_rejected=True)
    open_cap = decide_budget(50, 0)
    assert open_cap.allow_stage2 and not open_cap.paused
    warn = decide_budget(8, 10, 0.8)
    assert warn.warn and warn.allow_stage2
    assert not decide_budget(8, 10, 0.8, warn_sent=True).warn
    paused = decide_budget(10, 10, 0.8, warn_sent=True)
    assert paused.paused and paused.pause_notice and not paused.allow_stage2
    assert not decide_budget(10, 10, pause_sent=True).pause_notice
    assert estimate_cost({"treat_as_free": True, "input_cost_per_million": 5}, 1000, 1000) == 0
    paid = estimate_cost(
        {"treat_as_free": False, "provider": "openai", "model": "gpt-4o-mini", "input_cost_per_million": 0.15, "output_cost_per_million": 0.6},
        1_000_000,
        1_000_000,
    )
    assert paid == 0.75
