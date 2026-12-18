"""End-to-end graph run with a fake LLM and fake tools (no network, no keys)."""
import uuid

import pytest

from agents import llm as llm_module
from agents import nodes
from agents.schemas import CostItem, DayPlan, HotelOptions, HotelOption, Itinerary, TransportOptions, TripRequest
from tests.fakes import FakeLLM

SEARCH = [{"title": "Delhi Manali bus", "url": "https://ex.com/bus", "content": "Volvo fare ₹1,400"}]


def _plan(bus: int, claimed: int) -> Itinerary:
    return Itinerary(claimed_total_inr=claimed, days=[
        DayPlan(day=1, title="Go", activities=["Mall Road"], stay="Zostel Manali", costs=[
            CostItem(category="transport", item="bus", amount_inr=bus),
            CostItem(category="accommodation", item="stay", amount_inr=900),
            CostItem(category="food", item="food", amount_inr=500)]),
        DayPlan(day=2, title="Back", activities=["Hadimba"], costs=[
            CostItem(category="food", item="food", amount_inr=500),
            CostItem(category="transport", item="bus", amount_inr=bus)]),
    ])


@pytest.fixture
def graph(monkeypatch):
    monkeypatch.setattr(nodes, "tavily_search_raw", lambda q, max_results=6: SEARCH)
    monkeypatch.setattr(nodes, "search_flights", lambda *a, **k: [])
    from main import build_graph
    from langgraph.checkpoint.memory import MemorySaver
    return build_graph().compile(checkpointer=MemorySaver())


def run(graph, fake):
    llm_module.set_llm(fake)
    cfg = {"configurable": {"thread_id": str(uuid.uuid4())}}
    nodes_seen = []
    for chunk in graph.stream({"user_query": "2 day manali trip under 6000", "messages": [], "llm_calls": 0},
                              cfg, stream_mode="updates"):
        nodes_seen += list(chunk)
    return graph.get_state(cfg).values, nodes_seen


def test_verify_repair_loop(graph):
    trip = TripRequest(origin="Delhi", destination="Manali", days=2, budget_inr=6000, needs_flight=False)
    fake = FakeLLM({
        "TripRequest": [trip],
        "TransportOptions": [TransportOptions(options=[])],
        "HotelOptions": [HotelOptions(hotels=[HotelOption(name="Zostel Manali", price_per_night_inr=900)])],
        # first draft blows the budget (and lies about the total) -> second draft fixes it
        "Itinerary": [_plan(bus=2500, claimed=5000), _plan(bus=1500, claimed=4900)],
    })
    state, seen = run(graph, fake)
    assert seen.count("itinerary_agent") == 2 and seen.count("budget_verifier") == 2
    assert "ground_transport_agent" in seen and "flight_agent" not in seen
    assert state["verification"]["passed"] is True
    assert state["attempts"] == 2
    assert "Verified cost breakdown" in state["messages"][-1].content


def test_flight_route_and_retry_cap(graph):
    trip = TripRequest(origin="Delhi", destination="Goa", days=2, budget_inr=1000, needs_flight=True,
                       origin_iata="DEL", destination_iata="GOI")
    fake = FakeLLM({
        "TripRequest": [trip], "TransportOptions": [TransportOptions(options=[])],
        "HotelOptions": [HotelOptions(hotels=[])],
        "Itinerary": [_plan(bus=6000, claimed=13900)],  # always over budget
    })
    state, seen = run(graph, fake)
    assert "flight_agent" in seen
    assert seen.count("budget_verifier") == nodes.MAX_REVISIONS + 1  # stops, no infinite loop
    assert state["verification"]["passed"] is False
    assert "⚠️" in state["messages"][-1].content
