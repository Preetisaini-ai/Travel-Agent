import os
from typing import List

from dotenv import load_dotenv
from tavily import TavilyClient

load_dotenv()

_client = None


def _get_client() -> TavilyClient:
    global _client
    if _client is None:
        _client = TavilyClient(api_key=os.getenv("TAVILY_API_KEY"))
    return _client


def tavily_search_raw(query: str, max_results: int = 6) -> List[dict]:
    """Return [{title, url, content}] from Tavily web search."""
    response = _get_client().search(query=query, max_results=max_results)
    return [
        {"title": r.get("title", "Unknown"), "url": r.get("url", ""), "content": (r.get("content") or "").strip()}
        for r in response.get("results", [])
    ]


def results_to_context(results: List[dict], max_chars: int = 700) -> str:
    """Compact text block for an LLM prompt (each result keeps its URL as evidence)."""
    blocks = []
    for i, r in enumerate(results, 1):
        snippet = r["content"][:max_chars]
        blocks.append(f"[{i}] {r['title']}\nURL: {r['url']}\n{snippet}")
    return "\n\n".join(blocks)


def tavily_search(query: str) -> str:
    """Markdown list of results (kept for backward compatibility)."""
    out = []
    for i, r in enumerate(tavily_search_raw(query, max_results=5), 1):
        snippet = r["content"]
        if len(snippet) > 300:
            snippet = snippet[:300].rsplit(" ", 1)[0] + "..."
        out.append(f"{i}. **{r['title']}**\n   {r['url']}\n   {snippet}")
    return "\n\n".join(out)
