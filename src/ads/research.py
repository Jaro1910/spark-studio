from __future__ import annotations

import re

import requests

from src.ads import ai, sources, store
from src.common.config import load_config
from src.common.errors import PipelineStopError

PAGE_PROMPT = """PURPOSE OF THE RESEARCH: {purpose}
SEARCH QUERY: {query}
PAGE: {url}
TEXT:
<<<
{text}
>>>

Extract only what serves the purpose above (how people describe the problem, what they care about,
the language they use, the market situation). Nothing about the client's own product counts as a
fact here. Write findings in {lang}; the quote stays in the page's original language. Return JSON:
{{"findings": [{{"finding": "<finding>", "quote": "<exact supporting fragment copied from the text>"}}]}}"""


def _cfg() -> dict:
    return load_config().get("ads_research") or {}


def search(query: str) -> list[dict]:
    cfg = _cfg()
    resp = requests.get(f"{cfg.get('searxng_url', 'http://localhost:7000').rstrip('/')}/search",
                        params={"q": query, "format": "json"}, timeout=int(cfg.get("timeout_s", 20)))
    resp.raise_for_status()
    out = []
    for r in (resp.json().get("results") or [])[: int(cfg.get("results_per_query", 3))]:
        if r.get("url"):
            out.append({"url": r["url"], "title": r.get("title", ""), "snippet": r.get("content", "")})
    return out


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").lower()).strip()


def run(episode_id: str, purpose: str, queries: list[str], system: str) -> dict:
    cfg = _cfg()
    queries = [q for q in (str(x).strip() for x in queries) if q][: int(cfg.get("max_queries", 8))]
    result = {"purpose": purpose, "queries": [], "findings": [], "errors": [], "done_at": None}
    seen_urls: set[str] = set()
    for q in queries:
        entry = {"query": q, "results": []}
        result["queries"].append(entry)
        try:
            hits = search(q)
        except (requests.RequestException, ValueError) as exc:
            result["errors"].append(f"wyszukiwanie „{q}”: {exc}")
            print(f"[AD3] research: wyszukiwanie nieudane ({q}): {exc}", flush=True)
            continue
        entry["results"] = hits
        for hit in hits:
            if hit["url"] in seen_urls:
                continue
            seen_urls.add(hit["url"])
            try:
                page = sources.page_text(hit["url"])
            except PipelineStopError as exc:
                result["errors"].append(f"{hit['url']}: {exc.report.reason}")
                continue
            except Exception as exc:
                result["errors"].append(f"{hit['url']}: {exc}")
                continue
            text = page["text"][: int(cfg.get("page_chars", 8000))]
            data = ai.ask_json("llm", PAGE_PROMPT.format(purpose=purpose, query=q, url=hit["url"], text=text,
                                                        lang=ai.working_language()),
                               system, episode_id=episode_id, tag="research_page", phase="AD3")
            norm = _norm(text)
            for f in data.get("findings") or []:
                quote = str(f.get("quote") or "").strip()
                result["findings"].append({"finding": str(f.get("finding") or "").strip(), "quote": quote,
                                           "quote_found": bool(quote) and _norm(quote) in norm,
                                           "url": hit["url"], "title": page.get("title") or hit["title"]})
        print(f"[AD3] research „{q}”: stron {len(entry['results'])}", flush=True)
    result["done_at"] = store.now()
    return result
