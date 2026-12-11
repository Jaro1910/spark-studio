from __future__ import annotations

import argparse
import copy
import html
import re
import sys
from html.parser import HTMLParser
from pathlib import Path

import requests

from src.common.config import load_config
from src.common.errors import PipelineStopError, hard_stop
from src.reklamy import memory, store
from src.reklamy.llm_json import ask_json

PHASE = "K3"

PIPELINE = (
    "You work inside an automated, local video-advertising production pipeline. It makes one video ad "
    "per episode in these stages: 1 materials from the client, 2 client-selected fragments of the "
    "client's videos (described by a vision model), 3 understanding of the product (this stage), "
    "4 ad concepts judged by a separate critic model, 5 script, 6 cast (portraits generated with "
    "Qwen-Image), 7 voice-over (XTTS) and music, 8 frames (Qwen-Image), 9 video clips (WAN 2.2 "
    "image-to-video, and speech-to-video for an actor talking to camera), 10 montage with captions. "
    "The client's product photos and actor photo are used only as references for image generation; "
    "only the logo and the selected video fragments appear in the ad as they are."
)

SYSTEM = PIPELINE + (
    "\n\nYour stage: read all sources about the product and show the client what you understood, so "
    "they can verify it before any creative work starts. Your result becomes the only factual basis "
    "for every later stage. Rules:\n"
    "- A FACT about the product must come from the sources. Every fact lists the ids of the sources "
    "that state it. Never add facts from your own knowledge, never embellish, never merge sources "
    "into a claim none of them makes.\n"
    "- Things you infer (who the product is for, what benefits matter, the tone that fits, how the "
    "video fragments could be used) go to ASSUMPTIONS, with the reasoning behind them.\n"
    "- Ask QUESTIONS about whatever is missing, unclear or contradictory and matters for making the ad. "
    "The client answers them and you will be run again with the answers as sources.\n"
    "- Web search results (web:*) may describe a different product; use them only when they clearly "
    "refer to this one.\n"
    "Write all texts in {lang}. Respond with a JSON object only."
)

PROMPT = """PRODUCTION SETTINGS (context, not product facts):
{settings}

SOURCES (id — content):
{sources}

Return JSON:
{{"summary": "<what the product is and what this ad is about, in a few sentences>",
  "facts": [{{"fact": "<one fact about the product>", "sources": ["<source id>"]}}],
  "assumptions": [{{"assumption": "<your inference>", "basis": "<why you think so>"}}],
  "video_use": "<how the selected video fragments relate to the product, or empty>",
  "questions": [{{"question": "<question to the client>", "why": "<why it matters for the ad>"}}]}}"""

QUERY_PROMPT = """PRODUCTION SETTINGS (context):
{settings}

SOURCES (id — content):
{sources}

The client enabled web research for this product. Propose web search queries that would find
facts about THIS exact product (not about the product category in general). Return JSON:
{{"queries": ["<query>"]}}"""


def _read_txt(path: Path) -> str:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "cp1250", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _read_docx(path: Path) -> str:
    import docx
    d = docx.Document(str(path))
    parts = [p.text for p in d.paragraphs if p.text.strip()]
    for table in d.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells]
            if any(cells):
                parts.append(" | ".join(cells))
    return "\n".join(parts)


def _read_pdf(path: Path) -> str:
    try:
        from pypdf import PdfReader
    except ImportError:
        hard_stop(PHASE, "pakiet", "pypdf", "zainstaluj: pip install pypdf (tekst z PDF karty produktu)")
    return "\n".join((page.extract_text() or "") for page in PdfReader(str(path)).pages)


def card_text(path: Path) -> str:
    ext = path.suffix.lower()
    text = _read_docx(path) if ext == ".docx" else _read_pdf(path) if ext == ".pdf" else _read_txt(path)
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


class _PageText(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "template", "iframe"}
    BLOCK = {"p", "div", "br", "li", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "section", "article", "td"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.title = ""
        self.description = ""
        self._skip = 0
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in self.SKIP:
            self._skip += 1
        elif tag == "title":
            self._in_title = True
        elif tag == "meta" and (a.get("name") or a.get("property") or "").lower() in ("description", "og:description"):
            self.description = self.description or (a.get("content") or "")
        if tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self._skip:
            self._skip -= 1
        elif tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif not self._skip:
            self.parts.append(data)


def page_text(url: str) -> str:
    cfg = load_config().get("reklamy_sources") or {}
    if not re.match(r"https?://", url, re.I):
        url = "https://" + url
    try:
        resp = requests.get(url, timeout=cfg.get("url_timeout_s", 30),
                            headers={"User-Agent": "Mozilla/5.0 (spark-studio)"})
    except requests.RequestException as exc:
        hard_stop(PHASE, "URL", url, f"nie udało się pobrać strony: {exc}")
    if resp.status_code != 200:
        hard_stop(PHASE, "URL", url, f"strona zwróciła HTTP {resp.status_code}")
    parser = _PageText()
    parser.feed(resp.text)
    body = re.sub(r"[ \t\r\f\v]+", " ", "".join(parser.parts))
    body = re.sub(r"\s*\n\s*", "\n", body).strip()
    text = "\n".join(x for x in (f"Title: {parser.title.strip()}" if parser.title.strip() else "",
                                 f"Description: {html.unescape(parser.description).strip()}" if parser.description else "",
                                 body) if x)
    limit = int(cfg.get("url_max_chars", 20000))
    if len(text) > limit:
        text = text[:limit] + "\n[... page text cut]"
    if not body:
        hard_stop(PHASE, "URL", url, "strona nie zawiera tekstu (może być generowana skryptem)")
    return f"URL: {url}\n{text}"


FIELD_LABELS = {"product_name": "product name", "product_use": "what the product is used for",
                "price": "price", "url": "product page address"}


def production_settings(episode_id: str) -> str:
    form = store.read_form(episode_id)
    settings = [f"Ad language: {store.LANGUAGES.get(form['language'], 'not chosen')}"]
    if form["style"]["use"] and form["style"]["value"]:
        settings.append(f"Narration and video style (from the client): {form['style']['value']}")
    if form["colors"]:
        settings.append(f"Colors to use: {', '.join(form['colors'])}")
    if form["screen_url"]["use"] and form["screen_url"]["value"]:
        settings.append(f"Web address to show on screen: {form['screen_url']['value']}")
    photos = [p for p in form["product_photos"] if p.get("use")]
    settings.append(f"Product reference photos: {len(photos)}")
    settings.append("Actor reference photo: " + ("yes" if form["actor_photo"] and form["actor_photo"].get("use") else "no"))
    settings.append("Logo: " + ("yes" if form["logo"] and form["logo"].get("use") else "no"))
    return "\n".join(settings)


def video_sources(episode_id: str) -> list[dict]:
    out: list[dict] = []
    vn = 0
    for v in store.cut_videos(episode_id):
        vn += 1
        for f in v["fragments"]:
            an = f.get("analysis") or {}
            lines = [f"(client video \"{v['name']}\", fragment {f['start']:.1f}-{f['end']:.1f} s, "
                     f"{f['end'] - f['start']:.1f} s long, selected by the client for the ad)",
                     f"Summary: {an.get('summary', '')}"]
            for e in an.get("events") or []:
                lines.append(f"- {e.get('start')}-{e.get('end')} s: {e.get('what_happens', '')}")
            for k in ("people", "setting", "camera", "quality", "notes"):
                if an.get(k):
                    lines.append(f"{k}: {an[k]}")
            lines.append(f"Product visible: {an.get('product_visible')}")
            segs = (f.get("transcript") or {}).get("segments") or []
            if segs:
                lines.append("Speech:")
                lines += [f"  {s['start']}-{s['end']} s: {s['text']}" for s in segs]
            out.append({"id": f"video:{vn}#{f['id']}", "label": f"wideo: {v['name']} {f['id']}",
                        "text": "\n".join(lines)})
    return out


def collect(episode_id: str, log) -> tuple[str, list[dict]]:
    form = store.read_form(episode_id)
    d = store.episode_dir(episode_id)
    sources: list[dict] = []
    for key, label in FIELD_LABELS.items():
        item = form[key]
        if item["use"] and item["value"]:
            sources.append({"id": f"form:{key}", "label": f"karta 1: {label}", "text": f"{label}: {item['value']}"})

    n = 0
    for item in form["product_cards"]:
        if not item.get("use"):
            continue
        n += 1
        text = card_text(d / item["file"])
        if not text:
            hard_stop(PHASE, "karta produktu", item["name"],
                      "plik nie zawiera tekstu (PDF ze skanu?) — odznacz go jako źródło albo wgraj wersję tekstową")
        log(f"karta produktu {item['name']}: {len(text)} znaków")
        sources.append({"id": f"card:{n}", "label": f"karta produktu: {item['name']}",
                        "text": f"(file {item['name']})\n{text}"})

    if form["url"]["use"] and form["url"]["value"]:
        log(f"pobieram stronę {form['url']['value']}")
        text = page_text(form["url"]["value"])
        log(f"strona: {len(text)} znaków")
        sources.append({"id": "url", "label": f"strona: {form['url']['value']}", "text": text})

    sources += video_sources(episode_id)

    for a in store.read_understanding(episode_id)["answers"]:
        sources.append({"id": f"answer:{a['id']}", "label": f"Twoja odpowiedź {a['id']}",
                        "text": f"Question: {a['question']}\nClient's answer: {a['answer']}"})
    return production_settings(episode_id), sources


def render_sources(sources: list[dict]) -> str:
    return "\n\n".join(f"[{s['id']}]\n{s['text']}" for s in sources) or "(no sources)"


def _llm_key(episode_id: str) -> str:
    model = store.read_episode(episode_id)["models"].get("llm")
    if not model:
        hard_stop(PHASE, "model LLM", None, "wybierz model LLM w karcie 3 (lista z ollama list)")
    cfg = load_config()
    runtime = copy.deepcopy(cfg["reklamy_llm"])
    runtime["model"] = model
    cfg["_reklamy_llm_runtime"] = runtime
    return "_reklamy_llm_runtime"


def _check_budget(prompt: str, sources: list[dict]) -> None:
    opts = load_config()["reklamy_llm"]["options"]
    ctx, out = int(opts["num_ctx"]), int(opts.get("num_predict") or 0)
    need = len(prompt) // 3 + out
    if need > ctx:
        big = ", ".join(f"{s['label']} ({len(s['text'])} zn.)"
                        for s in sorted(sources, key=lambda s: -len(s["text"]))[:3])
        hard_stop(PHASE, "reklamy_llm.options.num_ctx", ctx,
                  f"materiały nie mieszczą się w oknie modelu (~{need} tokenów z odpowiedzią); "
                  f"największe źródła: {big} — odznacz część źródeł albo zwiększ num_ctx")


def ask(episode_id: str, prompt: str, log_dir: Path, name: str) -> dict:
    key = _llm_key(episode_id)
    system = SYSTEM.format(lang=load_config()["reklamy_llm"].get("working_language", "Polish"))
    return ask_json(PHASE, key, system, prompt, log_dir, name, episode_id=episode_id)


def searx(query: str) -> list[dict]:
    cfg = load_config().get("reklamy_research") or {}
    base = str(cfg.get("searxng_url") or "").rstrip("/")
    if not base:
        hard_stop(PHASE, "reklamy_research.searxng_url", None, "brak adresu SearXNG w configu")
    try:
        resp = requests.get(f"{base}/search", params={"q": query, "format": "json"},
                            timeout=cfg.get("timeout_s", 30))
    except requests.RequestException as exc:
        hard_stop(PHASE, "reklamy_research.searxng_url", base, f"SearXNG nie odpowiada: {exc}")
    if resp.status_code == 403:
        hard_stop(PHASE, "SearXNG", base, "format json wyłączony — w settings.yml SearXNG dodaj 'json' do search.formats")
    if resp.status_code != 200:
        hard_stop(PHASE, "SearXNG", base, f"HTTP {resp.status_code}: {resp.text[:200]}")
    return (resp.json().get("results") or [])[: int(cfg.get("results_per_query", 5))]


def research(episode_id: str, settings: str, sources: list[dict], log_dir: Path, log) -> list[dict]:
    prompt = QUERY_PROMPT.format(settings=settings, sources=render_sources(sources))
    _check_budget(prompt, sources)
    queries = [str(q).strip() for q in (ask(episode_id, prompt, log_dir, "zapytania").get("queries") or []) if str(q).strip()]
    log(f"research: {len(queries)} zapytań")
    results, seen = [], set()
    for q in queries:
        found = searx(q)
        log(f"  „{q}” — {len(found)} wyników")
        for r in found:
            url = r.get("url") or ""
            if not url or url in seen:
                continue
            seen.add(url)
            results.append({"id": f"web:{len(results) + 1}", "query": q, "url": url,
                            "title": (r.get("title") or "").strip(), "snippet": (r.get("content") or "").strip()})
    return results


def _clean_result(data: dict, valid: set[str], log) -> dict:
    facts, rejected = [], []
    for f in data.get("facts") or []:
        if not isinstance(f, dict) or not str(f.get("fact") or "").strip():
            continue
        cited = [str(s).strip().strip("[]") for s in (f.get("sources") or [])]
        good = [s for s in cited if s in valid]
        bad = [s for s in cited if s not in valid]
        if good and not bad:
            facts.append({"fact": f["fact"].strip(), "sources": good})
        else:
            reason = f"źródła spoza listy: {', '.join(bad)}" if bad else "bez źródła"
            rejected.append({"fact": f["fact"].strip(), "sources": cited, "reason": reason})
            log(f"odrzucony fakt ({reason}): {f['fact'][:120]}")
    assumptions = [{"assumption": str(a.get("assumption") or "").strip(), "basis": str(a.get("basis") or "").strip()}
                   for a in data.get("assumptions") or [] if isinstance(a, dict) and str(a.get("assumption") or "").strip()]
    questions = [{"question": str(q.get("question") or "").strip(), "why": str(q.get("why") or "").strip()}
                 for q in data.get("questions") or [] if isinstance(q, dict) and str(q.get("question") or "").strip()]
    return {"summary": str(data.get("summary") or "").strip(), "facts": facts, "rejected_facts": rejected,
            "assumptions": assumptions, "video_use": str(data.get("video_use") or "").strip(), "questions": questions}


def run(episode_id: str) -> int:
    ep = store.read_episode(episode_id)
    if not ep["approvals"].get("k2"):
        hard_stop(PHASE, "karta 2", None, "najpierw zatwierdź kartę 2 (Cięcie wideo)")
    _llm_key(episode_id)
    log_dir = store.episode_dir(episode_id) / "understanding"
    log = lambda msg: print(msg, flush=True)

    settings, sources = collect(episode_id, log)
    if not sources:
        hard_stop(PHASE, "źródła", None, "żaden materiał nie jest zaznaczony jako źródło (karta 1 / karta 2)")
    log(f"źródła: {', '.join(s['id'] for s in sources)}")

    data = store.read_understanding(episode_id)
    web: list[dict] = []
    if data["research"]:
        web = research(episode_id, settings, sources, log_dir, log)
        sources += [{"id": r["id"], "label": f"web: {r['title'] or r['url']}",
                     "text": f"{r['title']}\n{r['url']}\n{r['snippet']}"} for r in web]

    memory.index_sources(episode_id, sources, PHASE, log)
    prompt = PROMPT.format(settings=settings, sources=render_sources(sources))
    _check_budget(prompt, sources)
    rt = load_config()["_reklamy_llm_runtime"]
    log(f"model {rt['model']}: zrozumienie ({len(prompt)} znaków promptu) — wysyłane do Ollamy: "
        f"num_ctx {rt['options']['num_ctx']}, num_predict {rt['options'].get('num_predict')}, "
        f"timeout {rt['request_timeout_s']} s")
    result = _clean_result(ask(episode_id, prompt, log_dir, "zrozumienie"), {s["id"] for s in sources}, log)
    result.update({"sources": [{"id": s["id"], "label": s["label"], "chars": len(s["text"])} for s in sources],
                   "research_results": web, "model": load_config()["_reklamy_llm_runtime"]["model"],
                   "generated_at": store.now(), "k2_rev": ep["revisions"].get("k2"),
                   "answers_rev": data["answers_rev"]})
    data = store.read_understanding(episode_id)
    data["result"] = result
    store.write_understanding(episode_id, data)
    store.clear_approvals_from(episode_id, "k3")
    memory.log(episode_id, "k3", f"Zrozumienie przeliczone ({len(sources)} źródeł{', z researchem' if web else ''}): "
               f"{result.get('summary', '')} — faktów {len(result['facts'])}, założeń {len(result['assumptions'])}, "
               f"pytań {len(result['questions'])}")
    log(f"fakty: {len(result['facts'])}, odrzucone: {len(result['rejected_facts'])}, "
        f"założenia: {len(result['assumptions'])}, pytania: {len(result['questions'])}")
    return 0


def main() -> None:
    ap = argparse.ArgumentParser(description="Reklamy — karta 3: Zrozumienie")
    ap.add_argument("episode_id")
    args = ap.parse_args()
    try:
        sys.exit(run(args.episode_id))
    except PipelineStopError as exc:
        print(str(exc), flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
