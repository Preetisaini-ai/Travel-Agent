# ✈️ VeriTrip — Verifier-in-the-Loop Multi-Agent Travel Planner

A LangGraph multi-agent system that turns a free-text request ("7 day Manali trip from Delhi in ₹10,000")
into a day-by-day plan whose **budget and feasibility are checked by a symbolic verifier** before the
user sees it. If the plan breaks a constraint, the verifier's violations are fed back to the itinerary
agent, which repairs the plan (up to `MAX_REVISIONS` times).

## Why this is more than "an LLM writes an itinerary"

LLM travel planners commonly fail in quiet ways:

| Failure | Example |
|---|---|
| Arithmetic hallucination | Items add up to ₹11,400 but the plan says "Total: ₹9,800" |
| Budget "fitting" | Food priced at ₹50/day so the total squeezes under budget |
| Missing legs | No return journey, or a night with nowhere to sleep |
| Ungrounded prices | Bus fare invented, lower than any real fare |

**Contribution:** a *propose → verify → repair* loop where an LLM proposes a structured itinerary and a
**deterministic, explainable verifier** checks it against hard constraints, including **evidence-grounded
price floors** taken from the transport agent's web search results. The verifier's machine-readable
violations become targeted repair instructions for the LLM.

## Architecture

```mermaid
graph TD
    S([START]) --> P[🧭 Planner Agent<br/>free text → TripRequest]
    P -.needs flight.-> F[✈️ Flight Agent<br/>AviationStack route + web fares]
    P -.ground route.-> G[🚌 Ground Transport Agent<br/>bus/train/taxi fares]
    F --> H[🏨 Hotel Agent<br/>grounded hotel extraction]
    G --> H
    H --> I[🗓️ Itinerary Agent<br/>structured Itinerary]
    I --> V{✅ Budget Verifier<br/>symbolic rules, no LLM}
    V -.violations & retries left.-> I
    V -.passed / retries exhausted.-> Fin[🧠 Final Agent<br/>overview + verified cost table]
    Fin --> E([END])
```

| Agent | What it does | LLM? |
|---|---|---|
| Planner | Parses the request into a typed `TripRequest` (origin, destination, days, budget, travellers, nearest IATA codes, `needs_flight`, assumptions) and routes the graph | ✅ structured output |
| Flight | AviationStack schedules filtered to the planner's IATA route + web fares | ✅ extraction |
| Ground transport | Bus / train / taxi options with fares from web search | ✅ extraction |
| Hotel | Hotels/homestays near a computed per-night target; drops prices with no source URL | ✅ extraction |
| Itinerary | Produces a typed `Itinerary` (per-day activities, stay, cost items) | ✅ structured output |
| Budget Verifier | Rule checks below; writes repair feedback | ❌ pure Python |
| Final | Short overview + tips; cost table is computed, not generated | ✅ |

### Verifier rules (`agents/verifier.py`)

| Code | Check | Severity |
|---|---|---|
| `DAY_COUNT`, `DAY_SEQUENCE` | Exactly N days, numbered 1..N | error |
| `ARITHMETIC` | Model's claimed total = real sum of items (±2%) | error |
| `OVER_BUDGET` | Real total ≤ budget | error |
| `MISSING_OUTBOUND`, `MISSING_RETURN` | Transport cost on day 1 and on the last day | error |
| `MISSING_STAY`, `UNREALISTIC_STAY` | Paid stay every night, ≥ ₹250/person/night | error |
| `UNREALISTIC_FOOD` | Food ≥ ₹250/person/day | error |
| `FARE_BELOW_EVIDENCE` | Intercity transport ≥ 80% of cheapest **sourced** round-trip fare | error |
| `UNGROUNDED_STAY` | Named hotel not found in hotel search results | warning |
| `EMPTY_DAY` | Day with no activities | warning |

Every extracted fare/hotel price must carry the URL of a real search result; otherwise it is discarded.

## Evaluation

`eval/queries.json` holds 30 Indian trip requests with **gold constraints** (days, budget, travellers).
Three systems are compared with the same verifier against the gold constraints:

1. **Single LLM** — one prompted call, same schema and same written rules, no tools, no verifier
2. **Multi-agent, no repair** — full pipeline, verifier runs once
3. **Multi-agent + verify→repair (ours)**

```bash
python -m eval.run_eval --limit 5     # quick check
python -m eval.run_eval               # full benchmark → eval/results/summary.md
```

Metrics: constraint pass rate, per-violation rates, planner parsing accuracy, LLM calls, revisions, latency.
Runs are saved to `eval/results/runs.jsonl` and resumed automatically (useful with Groq free-tier limits).

> Results: _run the benchmark and paste `eval/results/summary.md` here._

## Setup

```bash
python -m venv venv && venv\Scripts\activate        # Windows
pip install -r requirements.txt
copy .env.example .env                               # then add your keys
streamlit run frontend.py                            # UI
python main.py                                       # CLI
pytest -q                                            # offline tests (no keys needed)
```

`DATABASE_URL` is optional: with it, conversation state is persisted in PostgreSQL (LangGraph
`PostgresSaver`); without it, an in-memory checkpointer is used.

## Project structure

```
agents/
  schemas.py     Pydantic models shared by all agents
  nodes.py       LangGraph nodes + routing functions
  verifier.py    Symbolic constraint verifier + repair feedback
  render.py      Markdown rendering for UI / saved plans
  llm.py         Groq model factory (swappable for tests)
tools/
  flight_tool.py AviationStack route lookup (filtered by IATA)
  tavily_tool.py Tavily web search
main.py          Graph definition + checkpointer
baseline.py      Single-LLM baseline
frontend.py      Streamlit UI (live agent trace, verifier report, download)
eval/            Benchmark queries + evaluation script
tests/           Offline unit + end-to-end graph tests (fake LLM)
```

## Limitations

- AviationStack's free plan gives schedules/status, not ticket prices; fares come from web search snippets.
- Price floors (₹250 food/stay) are heuristics for Indian budget travel, configurable in `verifier.py`.
- Seasonal feasibility (e.g. Rohtang Pass closed in winter) and opening hours are not checked yet — natural next rules.
