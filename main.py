"""Verifier-in-the-loop multi-agent travel planner (LangGraph).

    START -> planner_agent --router--> flight_agent ----------\\
                                 \\--> ground_transport_agent --> hotel_agent -> itinerary_agent
                                                                                  ^        |
                                                         (violations, retries left)        v
                                                                  \\------------ budget_verifier
                                                                                           | (passed)
                                                                                     final_agent -> END
"""
import os

from dotenv import load_dotenv
from langchain_core.messages import HumanMessage
from langgraph.graph import END, START, StateGraph

from agents.nodes import (
    TravelState,
    budget_verifier,
    final_agent,
    flight_agent,
    ground_transport_agent,
    hotel_agent,
    itinerary_agent,
    planner_agent,
    route_after_verify,
    route_transport,
)

load_dotenv()


def build_graph() -> StateGraph:
    g = StateGraph(TravelState)
    g.add_node("planner_agent", planner_agent)
    g.add_node("flight_agent", flight_agent)
    g.add_node("ground_transport_agent", ground_transport_agent)
    g.add_node("hotel_agent", hotel_agent)
    g.add_node("itinerary_agent", itinerary_agent)
    g.add_node("budget_verifier", budget_verifier)
    g.add_node("final_agent", final_agent)

    g.add_edge(START, "planner_agent")
    g.add_conditional_edges("planner_agent", route_transport, ["flight_agent", "ground_transport_agent"])
    g.add_edge("flight_agent", "hotel_agent")
    g.add_edge("ground_transport_agent", "hotel_agent")
    g.add_edge("hotel_agent", "itinerary_agent")
    g.add_edge("itinerary_agent", "budget_verifier")
    g.add_conditional_edges("budget_verifier", route_after_verify, ["itinerary_agent", "final_agent"])
    g.add_edge("final_agent", END)
    return g


def _make_checkpointer():
    """Postgres if DATABASE_URL is set (persistent history), otherwise in-memory."""
    url = os.getenv("DATABASE_URL")
    if url:
        import psycopg
        from langgraph.checkpoint.postgres import PostgresSaver

        conn = psycopg.connect(url, autocommit=True)
        saver = PostgresSaver(conn)
        saver.setup()
        return saver
    from langgraph.checkpoint.memory import MemorySaver

    return MemorySaver()


app = build_graph().compile(checkpointer=_make_checkpointer())


def initial_state(user_query: str) -> dict:
    return {"messages": [HumanMessage(content=user_query)], "user_query": user_query, "llm_calls": 0}


if __name__ == "__main__":
    query = input("Enter travel request: ")
    result = app.invoke(initial_state(query), config={"configurable": {"thread_id": "cli_user"}})
    print("\n" + result["verification_report"])
    print("\nFINAL RESPONSE:\n")
    print(result["messages"][-1].content)
