"""LangGraph nodes (agents).

Pipeline:
  planner -> (router) -> flight_agent | ground_transport_agent -> hotel_agent
          -> itinerary_agent -> budget_verifier --(fail, retries left)--> itinerary_agent
                                                \\--(pass / out of retries)--> final_agent
"""
from __future__ import annotations

import json
import operator
import os
from datetime import date
from typing import Annotated, List, TypedDict

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, SystemMessage

from tools.flight_tool import flights_to_markdown, search_flights
from tools.tavily_tool import results_to_context, tavily_search_raw

from .llm import get_llm, structured
from .render import (
    cost_breakdown_markdown,
    hotels_to_markdown,
    itinerary_to_markdown,
    transport_to_markdown,
    trip_to_markdown,
)
from .schemas import HotelOption, HotelOptions, Itinerary, TransportOption, TransportOptions, TripRequest
from .verifier import feedback_for_llm, report_to_markdown, verify_itinerary

MAX_REVISIONS = int(os.getenv("MAX_REVISIONS", "2"))


class TravelState(TypedDict, total=False):
    messages: Annotated[List[AnyMessage], operator.add]
    user_query: str
    trip: dict
    trip_summary: str
    flight_results: str
    transport_results: str
    transport_options: List[dict]
    hotel_results: str
    hotel_options: List[dict]
    itinerary: str
    itinerary_data: dict
    verification: dict
    verification_report: str
    verifier_feedback: str
    attempts: int
    llm_calls: int


def _calls(state: TravelState, n: int = 1) -> int:
    return state.get("llm_calls", 0) + n


def _trip(state: TravelState) -> TripRequest:
    return TripRequest(**state["trip"])


# ── 1. Planner ────────────────────────────────────────────────────────────────
PLANNER_SYSTEM = """You are the planner of a multi-agent travel system for Indian travellers.
Convert the user's request into the TripRequest schema. Today is {today}.
- budget_inr is the TOTAL for the whole group. Convert '10k' -> 10000, '1.5 lakh' -> 150000.
- Pick the nearest commercial airport IATA codes (Manali->KUU, Kedarnath->DED, Leh->IXL, Goa->GOI, Shimla->SLV).
- needs_flight = true only when the journey is long (roughly > 600 km by road) AND an airport is near the
  destination AND the budget per person can realistically absorb a round-trip flight.
- Record every default you assumed in `assumptions`."""


def planner_agent(state: TravelState) -> dict:
    trip: TripRequest = structured(TripRequest).invoke([
        SystemMessage(content=PLANNER_SYSTEM.format(today=date.today().isoformat())),
        HumanMessage(content=state["user_query"]),
    ])
    summary = trip_to_markdown(trip)
    # reset per-run fields (the Postgres checkpointer keeps state across runs of a thread)
    return {
        "trip": trip.model_dump(),
        "trip_summary": summary,
        "flight_results": "",
        "transport_results": "",
        "transport_options": [],
        "hotel_results": "",
        "hotel_options": [],
        "itinerary": "",
        "itinerary_data": {},
        "verification": {},
        "verification_report": "",
        "verifier_feedback": "",
        "attempts": 0,
        "messages": [AIMessage(content=f"Planner parsed the request:\n{summary}", name="planner_agent")],
        "llm_calls": _calls(state),
    }


def route_transport(state: TravelState) -> str:
    t = _trip(state)
    if t.needs_flight and t.origin_iata and t.destination_iata:
        return "flight_agent"
    return "ground_transport_agent"


# ── 2. Transport (grounded fare extraction shared by both branches) ─────────
EXTRACT_TRANSPORT = """From the search results below, list realistic intercity options from {origin} to {destination}.
Only fill approx_fare_inr_per_person when a rupee amount for THAT route appears in the text, and set
source_url to the URL of that result. Never guess a fare. Prefer modes: {modes}. Max 5 options.

SEARCH RESULTS:
{context}"""


def _extract_transport(trip: TripRequest, query: str, modes: str) -> List[TransportOption]:
    results = tavily_search_raw(query, max_results=6)
    if not results:
        return []
    out: TransportOptions = structured(TransportOptions).invoke(
        EXTRACT_TRANSPORT.format(origin=trip.origin, destination=trip.destination, modes=modes,
                                 context=results_to_context(results))
    )
    valid_urls = {r["url"] for r in results}
    for o in out.options:  # drop fares whose "source" is not a real search result
        if o.source_url not in valid_urls:
            o.source_url = None
            o.approx_fare_inr_per_person = None
    return out.options


def flight_agent(state: TravelState) -> dict:
    t = _trip(state)
    try:
        flights = search_flights(t.origin_iata, t.destination_iata, t.start_date)
        schedule_md = flights_to_markdown(flights, t.origin_iata, t.destination_iata)
    except Exception as e:  # API down / quota / key missing -> degrade gracefully
        schedule_md = f"_Flight schedule unavailable: {e}_"

    options = _extract_transport(t, f"{t.origin} to {t.destination} flight ticket price INR one way", "flight")
    md = f"{schedule_md}\n\n**Fares found on the web**\n\n{transport_to_markdown(options)}"
    return {
        "flight_results": md,
        "transport_options": [o.model_dump() for o in options],
        "messages": [AIMessage(content="Flight agent fetched schedules and fares.", name="flight_agent")],
        "llm_calls": _calls(state),
    }


def ground_transport_agent(state: TravelState) -> dict:
    t = _trip(state)
    options = _extract_transport(
        t, f"{t.origin} to {t.destination} bus train taxi fare INR travel time", "bus, train, taxi"
    )
    md = transport_to_markdown(options)
    return {
        "transport_results": md,
        "transport_options": [o.model_dump() for o in options],
        "messages": [AIMessage(content="Ground transport agent fetched bus/train/taxi options.",
                               name="ground_transport_agent")],
        "llm_calls": _calls(state),
    }


# ── 3. Hotels ─────────────────────────────────────────────────────────────────
EXTRACT_HOTELS = """From the search results, list up to 6 specific places to stay in {destination}
(hotels, homestays, hostels). Only include a price_per_night_inr if the number is written in the text;
set source_url to the URL where you saw it. Do not invent hotels that are not in the text.
Target: about ₹{target}/night for {travelers} traveller(s).

SEARCH RESULTS:
{context}"""


def hotel_agent(state: TravelState) -> dict:
    t = _trip(state)
    nights = max(t.days - 1, 1)
    target = int(t.budget_inr * 0.35 / nights) if t.budget_inr else 2500
    results = tavily_search_raw(f"budget hotels homestays in {t.destination} price per night under ₹{target}", max_results=6)
    hotels: List[HotelOption] = []
    if results:
        out: HotelOptions = structured(HotelOptions).invoke(EXTRACT_HOTELS.format(
            destination=t.destination, target=target, travelers=t.travelers, context=results_to_context(results)))
        urls = {r["url"] for r in results}
        for h in out.hotels:
            if h.source_url not in urls:
                h.source_url, h.price_per_night_inr = None, None
        hotels = out.hotels
    return {
        "hotel_results": hotels_to_markdown(hotels),
        "hotel_options": [h.model_dump() for h in hotels],
        "messages": [AIMessage(content=f"Hotel agent found {len(hotels)} grounded options.", name="hotel_agent")],
        "llm_calls": _calls(state) if results else state.get("llm_calls", 0),
    }


# ── 4. Itinerary (proposer) ───────────────────────────────────────────────────
ITINERARY_SYSTEM = """You are an expert Indian travel planner. Produce an Itinerary object.
HARD RULES (a verifier will check them):
1. Exactly {days} days, numbered 1..{days}.
2. Every amount_inr is for the WHOLE group of {travelers}.
3. Day 1 includes a 'transport' cost {origin} -> {destination}; the last day includes the return 'transport' cost.
4. Every day except the last has `stay` and an 'accommodation' cost (an overnight bus/train may replace a night).
5. Every day has a 'food' cost (realistic: at least ₹250 per person per day).
6. claimed_total_inr = the exact sum of all amount_inr.
7. Total must be <= budget ({budget}). If the budget is tight, remove paid activities or pick cheaper
   stays/transport — never under-price items.
8. Use the fares and hotels from the evidence below when available; prefer their prices."""


def itinerary_agent(state: TravelState) -> dict:
    t = _trip(state)
    budget = f"₹{t.budget_inr:,}" if t.budget_inr else "no fixed budget, keep it reasonable"
    evidence = (
        f"TRIP: {json.dumps(state['trip'], ensure_ascii=False)}\n\n"
        f"TRANSPORT OPTIONS: {json.dumps(state.get('transport_options', []), ensure_ascii=False)}\n\n"
        f"HOTEL OPTIONS: {json.dumps(state.get('hotel_options', []), ensure_ascii=False)}\n\n"
        f"USER REQUEST: {state['user_query']}"
    )
    msgs = [
        SystemMessage(content=ITINERARY_SYSTEM.format(days=t.days, travelers=t.travelers, origin=t.origin,
                                                      destination=t.destination, budget=budget)),
        HumanMessage(content=evidence),
    ]
    if state.get("verifier_feedback"):
        msgs.append(HumanMessage(content=(
            "PREVIOUS ITINERARY:\n" + json.dumps(state.get("itinerary_data", {}), ensure_ascii=False)
            + "\n\n" + state["verifier_feedback"])))

    it: Itinerary = structured(Itinerary).invoke(msgs)
    md = itinerary_to_markdown(it)
    return {
        "itinerary": md,
        "itinerary_data": it.model_dump(),
        "messages": [AIMessage(content=f"Itinerary draft #{state.get('attempts', 0) + 1} ready.",
                               name="itinerary_agent")],
        "llm_calls": _calls(state),
    }


# ── 5. Verifier (symbolic, no LLM) ────────────────────────────────────────────
def budget_verifier(state: TravelState) -> dict:
    t = _trip(state)
    it = Itinerary(**state["itinerary_data"])
    report = verify_itinerary(
        it, t,
        hotels=[HotelOption(**h) for h in state.get("hotel_options", [])],
        transport=[TransportOption(**o) for o in state.get("transport_options", [])],
    )
    attempt = state.get("attempts", 0)
    md = report_to_markdown(report, attempt)
    return {
        "verification": report.model_dump(),
        "verification_report": md,
        "verifier_feedback": "" if report.passed else feedback_for_llm(report),
        "attempts": attempt + 1,
        "messages": [AIMessage(content=md, name="budget_verifier")],
    }


def route_after_verify(state: TravelState) -> str:
    if state["verification"]["passed"] or state["attempts"] > MAX_REVISIONS:
        return "final_agent"
    return "itinerary_agent"


# ── 6. Final response ─────────────────────────────────────────────────────────
FINAL_PROMPT = """Write a short, friendly overview (max 120 words) of this trip plus 4 practical tips
(packing, booking, local transport, safety) for {destination}. Do NOT mention any prices — the verified
cost table is added separately.

ITINERARY:
{itinerary}"""


def final_agent(state: TravelState) -> dict:
    t = _trip(state)
    it = Itinerary(**state["itinerary_data"])
    overview = get_llm().invoke(FINAL_PROMPT.format(destination=t.destination, itinerary=state["itinerary"])).content
    passed = state["verification"]["passed"]
    badge = ("✅ **All budget & feasibility checks passed.**" if passed else
             "⚠️ **Some checks still fail after the maximum number of revisions — see the verifier report.**")
    final = (
        f"### {t.destination} · {t.days} days · {t.travelers} traveller(s)\n\n{overview}\n\n"
        f"#### 🗓️ Day-by-day plan\n\n{state['itinerary']}\n\n"
        f"#### 💰 Verified cost breakdown\n\n{cost_breakdown_markdown(it, t.budget_inr)}\n\n{badge}\n"
        f"_Revisions needed: {state['attempts'] - 1}_"
    )
    return {"messages": [AIMessage(content=final, name="final_agent")], "llm_calls": _calls(state)}
