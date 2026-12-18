"""Benchmark: single LLM vs multi-agent vs multi-agent + verify-repair loop.

Usage (from the project folder):
    python -m eval.run_eval                 # all 30 queries, all 3 systems
    python -m eval.run_eval --limit 5       # quick smoke test
    python -m eval.run_eval --systems full  # only one system

Every plan is checked against the GOLD constraints in eval/queries.json (not against the
planner's own parse), using the same symbolic verifier. Results are appended to
eval/results/runs.jsonl (re-running skips finished items, so it survives Groq rate limits)
and summarised in eval/results/summary.md.
"""
import argparse
import json
import os
import sys
import time
import uuid
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["DATABASE_URL"] = ""

from agents import nodes  # noqa: E402
from agents.schemas import HotelOption, Itinerary, TransportOption, TripRequest  # noqa: E402
from agents.verifier import verify_itinerary  # noqa: E402
from baseline import baseline_plan  # noqa: E402

RESULTS = ROOT / "eval" / "results"
SYSTEMS = {
    "baseline": "Single LLM (1 call, no tools, no verifier)",
    "agents_no_repair": "Multi-agent + tools, verifier runs once (no repair)",
    "full": "Multi-agent + tools + verify→repair loop (ours)",
}


def run_agents(query: str, max_revisions: int):
    from main import build_graph
    from langgraph.checkpoint.memory import MemorySaver

    nodes.MAX_REVISIONS = max_revisions
    app = build_graph().compile(checkpointer=MemorySaver())
    s = app.invoke({"user_query": query, "messages": [], "llm_calls": 0},
                   {"configurable": {"thread_id": str(uuid.uuid4())}})
    return (Itinerary(**s["itinerary_data"]), s.get("llm_calls", 0), s.get("attempts", 1) - 1,
            [HotelOption(**h) for h in s.get("hotel_options", [])],
            [TransportOption(**o) for o in s.get("transport_options", [])],
            s.get("trip", {}))


def evaluate_one(item: dict, system: str) -> dict:
    gold = TripRequest(**item["gold"])
    t0 = time.time()
    hotels, transport, parsed = [], [], {}
    if system == "baseline":
        it, calls, revisions = baseline_plan(item["query"]), 1, 0
    else:
        it, calls, revisions, hotels, transport, parsed = run_agents(item["query"], 2 if system == "full" else 0)
    report = verify_itinerary(it, gold, hotels=hotels, transport=transport)
    row = {
        "id": item["id"], "system": system, "passed": report.passed,
        "errors": sorted({v.code for v in report.violations if v.severity == "error"}),
        "warnings": sorted({v.code for v in report.violations if v.severity == "warning"}),
        "total_inr": report.computed_total_inr, "budget_inr": gold.budget_inr,
        "llm_calls": calls, "revisions": revisions, "latency_s": round(time.time() - t0, 1),
    }
    if parsed:  # planner parsing accuracy vs gold
        row["parse_ok"] = all(parsed.get(k) == getattr(gold, k) for k in ("days", "budget_inr", "travelers"))
    return row


def summarise(rows):
    by = defaultdict(list)
    for r in rows:
        by[r["system"]].append(r)
    codes = sorted({c for r in rows for c in r["errors"]})
    lines = ["# Evaluation summary", "",
             "| System | N | Pass rate ↑ | Over-budget ↓ | Arithmetic err ↓ | Avg LLM calls | Avg revisions | Avg latency (s) |",
             "|---|---|---|---|---|---|---|---|"]
    for sys_name in SYSTEMS:
        rs = by.get(sys_name)
        if not rs:
            continue
        n = len(rs)
        pct = lambda f: f"{100 * sum(f(r) for r in rs) / n:.0f}%"  # noqa: E731
        lines.append(
            f"| {SYSTEMS[sys_name]} | {n} | {pct(lambda r: r['passed'])} | {pct(lambda r: 'OVER_BUDGET' in r['errors'])} | "
            f"{pct(lambda r: 'ARITHMETIC' in r['errors'])} | {sum(r['llm_calls'] for r in rs) / n:.1f} | "
            f"{sum(r['revisions'] for r in rs) / n:.2f} | {sum(r['latency_s'] for r in rs) / n:.1f} |")
    lines += ["", "## Violation rate by type (% of plans)", "",
              "| Code | " + " | ".join(s for s in SYSTEMS if s in by) + " |",
              "|---|" + "---|" * len([s for s in SYSTEMS if s in by])]
    for c in codes:
        cells = []
        for s in SYSTEMS:
            if s in by:
                cnt = Counter(c in r["errors"] for r in by[s])[True]
                cells.append(f"{100 * cnt / len(by[s]):.0f}%")
        lines.append(f"| {c} | " + " | ".join(cells) + " |")
    parse = [r["parse_ok"] for r in rows if "parse_ok" in r]
    if parse:
        lines += ["", f"Planner parsing accuracy (days, budget, travellers all correct): "
                      f"**{100 * sum(parse) / len(parse):.0f}%** over {len(parse)} runs."]
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--systems", nargs="+", default=list(SYSTEMS), choices=list(SYSTEMS))
    ap.add_argument("--sleep", type=float, default=2.0, help="seconds between runs (Groq rate limit)")
    args = ap.parse_args()

    items = json.loads((ROOT / "eval" / "queries.json").read_text(encoding="utf-8"))[: args.limit]
    RESULTS.mkdir(parents=True, exist_ok=True)
    runs_file = RESULTS / "runs.jsonl"
    done = set()
    if runs_file.exists():
        for line in runs_file.read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            done.add((r["id"], r["system"]))

    with runs_file.open("a", encoding="utf-8") as f:
        for item in items:
            for system in args.systems:
                if (item["id"], system) in done:
                    continue
                try:
                    row = evaluate_one(item, system)
                except Exception as e:  # keep going; record the failure
                    row = {"id": item["id"], "system": system, "passed": False, "errors": ["CRASH"],
                           "warnings": [], "error_msg": str(e)[:300], "llm_calls": 0, "revisions": 0, "latency_s": 0}
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
                f.flush()
                print(f"{item['id']:>4} {system:<17} passed={row['passed']} errors={row['errors']}")
                time.sleep(args.sleep)

    rows = [json.loads(x) for x in runs_file.read_text(encoding="utf-8").splitlines()]
    summary = summarise(rows)
    (RESULTS / "summary.md").write_text(summary, encoding="utf-8")
    print("\n" + summary)


if __name__ == "__main__":
    main()
