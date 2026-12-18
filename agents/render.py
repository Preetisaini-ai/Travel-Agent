"""Markdown renderers for the Streamlit UI and saved plans."""
from __future__ import annotations
from collections import defaultdict
from typing import List

from .schemas import HotelOption, Itinerary, TransportOption, TripRequest


def trip_to_markdown(t: TripRequest) -> str:
    budget = f"₹{t.budget_inr:,}" if t.budget_inr is not None else "not specified"
    lines = [
        f"- **Route:** {t.origin} → {t.destination}",
        f"- **Duration:** {t.days} day(s) · **Travellers:** {t.travelers} · **Budget:** {budget}",
        f"- **Start date:** {t.start_date or 'flexible'}",
        f"- **Interests:** {', '.join(t.interests) or '—'}",
        f"- **Airports:** {t.origin_iata or '—'} → {t.destination_iata or '—'} · "
        f"**Decision:** {'✈️ flight route' if t.needs_flight else '🚌 ground transport route'}",
    ]
    if t.assumptions:
        lines.append("- **Assumptions:** " + "; ".join(t.assumptions))
    return "\n".join(lines)


def transport_to_markdown(options: List[TransportOption]) -> str:
    if not options:
        return "_No fares found in search results._"
    rows = ["| Mode | Route | Fare / person | Duration | Source |", "|---|---|---|---|---|"]
    for o in options:
        fare = f"₹{o.approx_fare_inr_per_person:,}" if o.approx_fare_inr_per_person else "—"
        src = f"[link]({o.source_url})" if o.source_url else "—"
        rows.append(f"| {o.mode} | {o.route} | {fare} | {o.duration or '—'} | {src} |")
    return "\n".join(rows)


def hotels_to_markdown(hotels: List[HotelOption]) -> str:
    if not hotels:
        return "_No hotels with evidence found._"
    rows = ["| Hotel | Area | Price / night | Source |", "|---|---|---|---|"]
    for h in hotels:
        price = f"₹{h.price_per_night_inr:,}" if h.price_per_night_inr else "—"
        src = f"[link]({h.source_url})" if h.source_url else "—"
        rows.append(f"| {h.name} | {h.area or '—'} | {price} | {src} |")
    return "\n".join(rows)


def itinerary_to_markdown(it: Itinerary) -> str:
    out = []
    for d in sorted(it.days, key=lambda x: x.day):
        out.append(f"**Day {d.day}: {d.title}**")
        out += [f"- {a}" for a in d.activities]
        if d.stay:
            out.append(f"- 🛏️ Stay: {d.stay}")
        day_total = sum(c.amount_inr for c in d.costs)
        costs = ", ".join(f"{c.item} ₹{c.amount_inr:,}" for c in d.costs)
        out.append(f"- 💰 ₹{day_total:,} — {costs}")
        out.append("")
    out.append(f"**Model-claimed total:** ₹{it.claimed_total_inr:,}")
    if it.notes:
        out.append("\n" + "\n".join(f"> {n}" for n in it.notes))
    return "\n".join(out)


def cost_breakdown_markdown(it: Itinerary, budget: int | None) -> str:
    by_cat = defaultdict(int)
    for d in it.days:
        for c in d.costs:
            by_cat[c.category] += c.amount_inr
    total = sum(by_cat.values())
    rows = ["| Category | Amount |", "|---|---|"]
    for cat, amt in sorted(by_cat.items(), key=lambda x: -x[1]):
        rows.append(f"| {cat.replace('_', ' ').title()} | ₹{amt:,} |")
    rows.append(f"| **Total (verified)** | **₹{total:,}** |")
    if budget is not None:
        rows.append(f"| Budget | ₹{budget:,} |")
        rows.append(f"| {'Remaining' if total <= budget else 'Over by'} | ₹{abs(budget - total):,} |")
    return "\n".join(rows)
