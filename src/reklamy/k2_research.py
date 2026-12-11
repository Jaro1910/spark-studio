from __future__ import annotations

from datetime import datetime

import requests

from src.common.config import load_config
from src.common.errors import hard_stop
from src.reklamy import common
from src.reklamy.episodes import read_form, write_artifact
from src.reklamy.k1_brief import _norm

PHASE = "K2"
TOPICS = ("category", "competitor_message", "pain_point", "keyword", "legal")

QUERY_SYSTEM = (
    "You plan web research for an advertising campaign. Produce short, specific "
    "search queries (2-8 words). Cover: the product category, how competitors "
    "advertise similar products, customer pain points in reviews and forums, "
    "search keywords in each target language, and advertising rules or legal "
    "limits for claims in this category and market. Respond with JSON only."
)

QUERY_PROMPT = """PRODUCT: {name}
CATEGORY: {category}
PRODUCT PROFILE (recognised from the episode data):
{profile}
KEY FACTS:
{facts}
TARGET LANGUAGES: {languages}
PLATFORMS: {platforms}

Return at most {max_queries} queries:
{{"queries": [{{"topic": "category|competitor_message|pain_point|keyword|legal",
               "q": "...", "language": "<language code of the query>"}}]}}"""

FINDINGS_SYSTEM = (
    "You extract research findings for an ad campaign from ONE web page. Use only "
    "what the page says. Every finding MUST include a verbatim quote (3-25 words) "
    "copied exactly from the page — findings without an exact quote are discarded. "
    "Write the finding text in concise English. Skip anything unrelated to the "
    "topic. Respond with JSON only."
)

FINDINGS_PROMPT = """RESEARCH TOPIC: {topic}
PRODUCT CATEGORY: {category}

PAGE ({url}):
{text}

Return JSON:
{{"findings": [{{"topic": "category|competitor_message|pain_point|keyword|legal",
                 "text": "...", "quote": "<exact words from the page>"}}]}}"""


def _cfg() -> dict:
    return load_config().get("ads_research") or {}


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def search(query: str, language: str, cfg: dict) -> list[dict]:
    url = cfg.get("searxng_url", "http://localhost:7000").rstrip("/") + "/search"
    resp = requests.get(url, params={"q": query, "format": "json", "language": language or "all"},
                        timeout=cfg.get("timeout_s", 20))
    resp.raise_for_status()
    return (resp.json().get("results") or [])[: int(cfg.get("results_per_query", 4))]


def fetch_text(url: str, cfg: dict) -> str:
    import trafilatura
    resp = requests.get(url, headers={"User-Agent": cfg.get("user_agent", "")},
                        timeout=cfg.get("timeout_s", 20))
    resp.raise_for_status()
    return (trafilatura.extract(resp.text, include_comments=True, favor_recall=True) or "").strip()


def run(episode_id: str) -> dict:
    cfg = _cfg()
    brief = common.require_ready(episode_id, PHASE)
    product = brief.get("product") or {}
    market = brief.get("market") or {}
    facts = common.facts_with_ids(brief, confirmed_only=False)
    category = common.category(read_form(episode_id), brief)

    max_queries = int(cfg.get("max_queries", 8))
    data = common.call_json(PHASE, episode_id, QUERY_PROMPT.format(
        name=product.get("name", ""), category=category, profile=common.render_profile(brief),
        facts=common.render_facts(facts[:20]), languages=", ".join(market.get("languages") or ["en"]),
        platforms=", ".join(market.get("platforms") or []), max_queries=max_queries,
    ), QUERY_SYSTEM, "K2")
    queries = []
    for q in data.get("queries") or []:
        text = str(q.get("q") or "").strip()
        if text and q.get("topic") in TOPICS:
            queries.append({"topic": q["topic"], "q": text, "language": str(q.get("language") or "all")})
    queries = queries[:max_queries]
    if not queries:
        hard_stop(PHASE, "queries", data, "model nie zwrócił żadnego poprawnego zapytania")
    print(f"[{PHASE}] zapytań: {len(queries)} (SearXNG: {cfg.get('searxng_url')})", flush=True)

    sources, seen, errors = [], set(), []
    for q in queries:
        try:
            results = search(q["q"], q["language"], cfg)
        except (requests.RequestException, ValueError) as exc:
            errors.append(f"SearXNG '{q['q']}': {exc}")
            continue
        print(f"[{PHASE}] [{q['topic']}] {q['q']} -> {len(results)} wyników", flush=True)
        for r in results:
            url = r.get("url")
            if url and url not in seen:
                seen.add(url)
                sources.append({"id": f"s{len(sources) + 1}", "url": url, "title": r.get("title", ""),
                                "snippet": str(r.get("content") or "").strip(),
                                "topic": q["topic"], "query": q["q"], "language": q["language"]})
    if not sources and errors:
        hard_stop(PHASE, "searxng_url", cfg.get("searxng_url"),
                  "SearXNG nie odpowiada albo odrzuca zapytania: " + "; ".join(errors[:3]))

    findings: list[dict] = []
    counters = {"rejected": 0}

    def extract(topic: str, text: str, label: str, url_of_quote) -> int:
        result = common.call_json(PHASE, episode_id, FINDINGS_PROMPT.format(
            topic=topic, category=category, url=label, text=text,
        ), FINDINGS_SYSTEM, "K2")
        kept = 0
        for f in result.get("findings") or []:
            quote = str(f.get("quote") or "").strip()
            body = str(f.get("text") or "").strip()
            src = url_of_quote(quote) if quote and body else None
            if src is None:
                counters["rejected"] += 1
                continue
            findings.append({"id": f"w{len(findings) + 1}",
                             "topic": f.get("topic") if f.get("topic") in TOPICS else topic,
                             "text": body, "quote": quote, "url": src["url"],
                             "fetched_at": src.get("fetched_at") or fetched_at, "language": src["language"],
                             "from": src.get("from", "page")})
            kept += 1
        return kept

    fetched_at = _now()
    for q in queries:
        group = [s for s in sources if s["query"] == q["q"] and s.get("snippet")]
        if not group:
            continue
        text = "\n\n".join(f"[{s['url']}]\n{s['snippet']}" for s in group)

        def by_snippet(quote: str, group=group):
            for s in group:
                if _norm(quote) in _norm(s["snippet"]):
                    return {**s, "from": "snippet"}
            return None

        kept = extract(q["topic"], text, "search result snippets", by_snippet)
        print(f"[{PHASE}] fragmenty wyników '{q['q']}' -> ustaleń: {kept}", flush=True)

    page_chars = int(cfg.get("page_chars", 6000))
    for src in sources[: int(cfg.get("max_pages", 12))]:
        try:
            text = fetch_text(src["url"], cfg)
            src["fetched_at"] = _now()
        except requests.RequestException as exc:
            src["status"] = f"błąd: {exc}"
            print(f"[{PHASE}] strona niepobrana: {src['url']} — {str(exc)[:160]}", flush=True)
            continue
        if len(text) < 200:
            src["status"] = f"za mało treści ({len(text)} znaków — blokada automatów albo strona w JS)"
            print(f"[{PHASE}] strona pominięta: {src['url']} — {src['status']}", flush=True)
            continue
        src["status"] = "ok"
        page = text[:page_chars]
        kept = extract(src["topic"], page, src["url"],
                       lambda quote, src=src, page=page: src if _norm(quote) in _norm(page) else None)
        print(f"[{PHASE}] {src['url']} -> ustaleń: {kept}", flush=True)
    rejected = counters["rejected"]

    dossier = {
        "generated_at": _now(),
        "model": common.llm.model_name("ads_llm", common.model_for(episode_id, "K2")),
        "queries": queries,
        "sources": sources,
        "client_facts": facts,
        "web_findings": findings,
        "rejected_findings": rejected,
        "errors": errors,
    }
    write_artifact(episode_id, "dossier", dossier)
    by_topic = {t: sum(1 for f in findings if f["topic"] == t) for t in TOPICS}
    print(f"[{PHASE}] OK — źródeł: {len(sources)}, ustaleń: {len(findings)} "
          f"(odrzucone bez cytatu: {rejected}) — {by_topic}", flush=True)
    return dossier


def main() -> None:
    common.phase_main(PHASE, run, "K2 — research (tryb Reklamy)")


if __name__ == "__main__":
    main()
