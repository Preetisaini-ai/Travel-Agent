"""Single-LLM baseline: one prompted call, no tools, no verifier.

Used by eval/run_eval.py to measure what the multi-agent + verifier system adds.
It gets the same output schema and the same written rules, so the comparison is fair.
"""
from langchain_core.messages import HumanMessage, SystemMessage

from agents.llm import structured
from agents.schemas import Itinerary

BASELINE_SYSTEM = """You are an expert Indian travel planner. Produce an Itinerary object for the user's request.
Rules: exactly the number of days asked; every amount_inr is for the whole group; day 1 has the outbound
'transport' cost and the last day the return 'transport' cost; every night except the last has a stay and an
'accommodation' cost; every day has a realistic 'food' cost; claimed_total_inr is the exact sum of all
amounts; the total must not exceed the user's budget."""


def baseline_plan(user_query: str) -> Itinerary:
    return structured(Itinerary).invoke([SystemMessage(content=BASELINE_SYSTEM), HumanMessage(content=user_query)])


if __name__ == "__main__":
    from agents.render import itinerary_to_markdown

    print(itinerary_to_markdown(baseline_plan(input("Enter travel request: "))))
