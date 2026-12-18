"""Symbolic constraint verifier (no LLM).

The LLM proposes an itinerary; this module checks it with plain Python rules
and returns machine-readable violations. The violations are fed back to the
itinerary agent so it can repair the plan (verify -> repair loop).

Why rules and not another LLM? LLMs are known to make arithmetic mistakes and
to "fit" a budget by quietly dropping or under-pricing items. Deterministic
checks catch that every time and are fully explainable.
"""
from __future__ import annotations

import re
from typing import Iterable, List, Optional

from .schemas import (
    HotelOption,
    Itinerary,
    TransportOption,
    TripRequest,
    VerificationReport,
    Violation,
)

# Realism floors (INR). Below these, a cost is almost certainly an
# under-estimate the model used to squeeze the plan under the budget.
MIN_FOOD_PER_PERSON_PER_DAY = 250
MIN_STAY_PER_PERSON_PER_NIGHT = 250
ARITHMETIC_TOLERANCE_ABS = 100   # INR
ARITHMETIC_TOLERANCE_REL = 0.02  # 2 %

GENERIC_STAY_WORDS = ("hostel", "homestay", "guest house", "guesthouse", "dorm", "camp",
                      "dharamshala", "budget hotel", "lodge", "zostel", "tent", "train", "bus", "overnight")


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9 ]", " ", text.lower()).strip()


def _stay_is_grounded(stay: str, hotels: Iterable[HotelOption]) -> bool:
    s = _norm(stay)
    for h in hotels:
        name = _norm(h.name)
        if name and (name in s or s in name):
            return True
        # token overlap (at least 2 meaningful tokens shared)
        tokens = {t for t in name.split() if len(t) > 3 and t != "hotel"}
        if tokens and len(tokens & set(s.split())) >= min(2, len(tokens)):
            return True
    return False


def compute_total(itinerary: Itinerary) -> int:
    return sum(c.amount_inr for d in itinerary.days for c in d.costs)


def verify_itinerary(
    itinerary: Itinerary,
    trip: TripRequest,
    hotels: Optional[List[HotelOption]] = None,
    transport: Optional[List[TransportOption]] = None,
) -> VerificationReport:
    hotels = hotels or []
    transport = transport or []
    v: List[Violation] = []
    days = sorted(itinerary.days, key=lambda d: d.day)
    n = len(days)
    people = trip.travelers

    # 1. Trip length
    if n != trip.days:
        v.append(Violation(code="DAY_COUNT", severity="error",
                           message=f"Plan has {n} days but the user asked for {trip.days}."))
    if [d.day for d in days] != list(range(1, n + 1)):
        v.append(Violation(code="DAY_SEQUENCE", severity="error",
                           message="Day numbers must run 1, 2, 3 ... without gaps or repeats."))

    # 2. Arithmetic: model's own total vs real sum
    total = compute_total(itinerary)
    tol = max(ARITHMETIC_TOLERANCE_ABS, int(ARITHMETIC_TOLERANCE_REL * max(total, 1)))
    if abs(itinerary.claimed_total_inr - total) > tol:
        v.append(Violation(code="ARITHMETIC", severity="error",
                           message=f"claimed_total_inr is ₹{itinerary.claimed_total_inr:,} but the items add up to ₹{total:,}."))

    # 3. Budget
    if trip.budget_inr is not None and total > trip.budget_inr:
        v.append(Violation(code="OVER_BUDGET", severity="error",
                           message=f"Total ₹{total:,} exceeds the budget ₹{trip.budget_inr:,} by ₹{total - trip.budget_inr:,}. "
                                   "Cut paid activities, switch to cheaper stays/transport, or shorten expensive legs — "
                                   "do NOT just lower prices below realistic levels."))

    # 4. Getting there and back
    def has_transport(day) -> bool:
        return any(c.category == "transport" for c in day.costs)

    if n >= 1:
        if not has_transport(days[0]):
            v.append(Violation(code="MISSING_OUTBOUND", severity="error",
                               message=f"Day 1 has no 'transport' cost for travelling {trip.origin} -> {trip.destination}."))
        if n > 1 and not has_transport(days[-1]):
            v.append(Violation(code="MISSING_RETURN", severity="error",
                               message=f"Day {n} has no 'transport' cost for the return trip to {trip.origin}."))
        if n == 1 and sum(c.category == "transport" for c in days[0].costs) < 2:
            v.append(Violation(code="MISSING_RETURN", severity="error",
                               message="A one-day trip needs both outbound and return transport costs."))

    # 5. Accommodation for every night
    for d in days[:-1]:
        stay_cost = sum(c.amount_inr for c in d.costs if c.category == "accommodation")
        if not d.stay or stay_cost == 0:
            # an overnight bus/train counts as the stay if it is paid as transport
            if d.stay and any(w in d.stay.lower() for w in ("overnight", "train", "bus")) and has_transport(d):
                continue
            v.append(Violation(code="MISSING_STAY", severity="error",
                               message=f"Day {d.day}: no paid accommodation for the night."))
        elif stay_cost < MIN_STAY_PER_PERSON_PER_NIGHT * people:
            v.append(Violation(code="UNREALISTIC_STAY", severity="error",
                               message=f"Day {d.day}: ₹{stay_cost} for {people} person(s) is below a realistic floor "
                                       f"of ₹{MIN_STAY_PER_PERSON_PER_NIGHT}/person/night."))

    # 6. Food every day
    for d in days:
        food = sum(c.amount_inr for c in d.costs if c.category == "food")
        if food < MIN_FOOD_PER_PERSON_PER_DAY * people:
            v.append(Violation(code="UNREALISTIC_FOOD", severity="error",
                               message=f"Day {d.day}: food ₹{food} for {people} person(s) is below "
                                       f"₹{MIN_FOOD_PER_PERSON_PER_DAY}/person/day."))

    # 7. Evidence-grounded transport price: plan must not be cheaper than the
    #    cheapest fare actually found by the transport agent (round trip).
    sourced = [o.approx_fare_inr_per_person for o in transport if o.approx_fare_inr_per_person]
    if sourced:
        floor = min(sourced) * people * 2
        planned = sum(c.amount_inr for d in days for c in d.costs if c.category == "transport")
        if planned < floor * 0.8:
            v.append(Violation(code="FARE_BELOW_EVIDENCE", severity="error",
                               message=f"Planned intercity transport ₹{planned:,} is below the cheapest sourced round-trip fare "
                                       f"(₹{min(sourced):,} × {people} × 2 = ₹{floor:,})."))

    # 8. Soft checks (warnings do not trigger a revision)
    if hotels:
        for d in days[:-1]:
            if d.stay and not _stay_is_grounded(d.stay, hotels) and not any(w in d.stay.lower() for w in GENERIC_STAY_WORDS):
                v.append(Violation(code="UNGROUNDED_STAY", severity="warning",
                                   message=f"Day {d.day}: '{d.stay}' was not in the hotel search results."))
    for d in days:
        if not d.activities:
            v.append(Violation(code="EMPTY_DAY", severity="warning", message=f"Day {d.day} has no activities."))

    passed = not any(x.severity == "error" for x in v)
    return VerificationReport(passed=passed, computed_total_inr=total, budget_inr=trip.budget_inr, violations=v)


def feedback_for_llm(report: VerificationReport) -> str:
    errors = [x for x in report.violations if x.severity == "error"]
    lines = [f"- [{x.code}] {x.message}" for x in errors]
    return "The previous itinerary FAILED verification:\n" + "\n".join(lines) + \
        "\nFix every issue above and return the full corrected itinerary."


def report_to_markdown(report: VerificationReport, revision: int) -> str:
    status = "✅ **PASSED**" if report.passed else "❌ **FAILED**"
    budget = f"₹{report.budget_inr:,}" if report.budget_inr is not None else "not given"
    out = [f"{status} (attempt {revision + 1})",
           f"- Computed total: **₹{report.computed_total_inr:,}** · Budget: **{budget}**"]
    if not report.violations:
        out.append("- All constraints satisfied.")
    for x in report.violations:
        icon = "🔴" if x.severity == "error" else "🟡"
        out.append(f"- {icon} `{x.code}` {x.message}")
    return "\n".join(out)
