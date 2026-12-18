from agents.schemas import CostItem, DayPlan, HotelOption, Itinerary, TransportOption, TripRequest
from agents.verifier import verify_itinerary


def trip(**kw):
    base = dict(origin="Delhi", destination="Manali", days=3, budget_inr=10000, travelers=1, needs_flight=False)
    base.update(kw)
    return TripRequest(**base)


def good_itinerary():
    days = [
        DayPlan(day=1, title="Arrive", activities=["Mall Road"], stay="Zostel Manali", costs=[
            CostItem(category="transport", item="Volvo bus", amount_inr=1500),
            CostItem(category="accommodation", item="Zostel", amount_inr=800),
            CostItem(category="food", item="meals", amount_inr=500)]),
        DayPlan(day=2, title="Solang", activities=["Solang Valley"], stay="Zostel Manali", costs=[
            CostItem(category="accommodation", item="Zostel", amount_inr=800),
            CostItem(category="food", item="meals", amount_inr=500),
            CostItem(category="local_travel", item="shared cab", amount_inr=600)]),
        DayPlan(day=3, title="Return", activities=["Hadimba temple"], stay=None, costs=[
            CostItem(category="food", item="meals", amount_inr=400),
            CostItem(category="transport", item="Volvo bus", amount_inr=1500)]),
    ]
    return Itinerary(days=days, claimed_total_inr=6600)


def codes(report):
    return {v.code for v in report.violations if v.severity == "error"}


def test_good_plan_passes():
    r = verify_itinerary(good_itinerary(), trip(), hotels=[HotelOption(name="Zostel Manali")])
    assert r.passed, r.violations
    assert r.computed_total_inr == 6600


def test_over_budget():
    r = verify_itinerary(good_itinerary(), trip(budget_inr=5000))
    assert "OVER_BUDGET" in codes(r) and not r.passed


def test_arithmetic_error_detected():
    it = good_itinerary()
    it.claimed_total_inr = 5000
    assert "ARITHMETIC" in codes(verify_itinerary(it, trip()))


def test_wrong_day_count():
    assert "DAY_COUNT" in codes(verify_itinerary(good_itinerary(), trip(days=5)))


def test_missing_stay_and_return():
    it = good_itinerary()
    it.days[1].costs = [c for c in it.days[1].costs if c.category != "accommodation"]
    it.days[2].costs = [c for c in it.days[2].costs if c.category != "transport"]
    it.claimed_total_inr = sum(c.amount_inr for d in it.days for c in d.costs)
    assert {"MISSING_STAY", "MISSING_RETURN"} <= codes(verify_itinerary(it, trip()))


def test_unrealistic_food_for_group():
    # 500/day of food is fine for 1 person but not for 4
    assert "UNREALISTIC_FOOD" in codes(verify_itinerary(good_itinerary(), trip(travelers=4, budget_inr=None)))


def test_fare_below_evidence():
    evidence = [TransportOption(mode="bus", route="Delhi-Manali", approx_fare_inr_per_person=2000, source_url="u")]
    assert "FARE_BELOW_EVIDENCE" in codes(verify_itinerary(good_itinerary(), trip(), transport=evidence))


def test_ungrounded_stay_is_only_warning():
    it = good_itinerary()
    for d in it.days[:2]:
        d.stay = "The Grand Imaginary Palace"
    r = verify_itinerary(it, trip(), hotels=[HotelOption(name="Zostel Manali")])
    assert r.passed
    assert any(v.code == "UNGROUNDED_STAY" for v in r.violations)
