from __future__ import annotations

import json
import math
import uuid

import requests

from src.common import backends
from src.common.config import load_config
from src.common.errors import hard_stop
from src.reklamy import store

CARD_NAMES = {"k1": "Materiały", "k2": "Cięcie wideo", "k3": "Zrozumienie", "k4": "Koncepcje", "k5": "Scenariusz",
              "k6": "Obsada", "k7": "Audio", "k8": "Klatki", "k9": "Wideo", "k10": "Montaż"}
TASKS = {
    "K3": "card 3 — understand the product and the client's materials (facts with sources, assumptions, questions)",
    "K4": "card 4 — ad concepts: generator writes concepts, critic scores catchiness and consistency",
    "K5": "card 5 — the script of the chosen concept: scenes, narration, speech, slogans; critic reviews it",
    "K6": "card 6 — cast: portrait prompts for the characters of the chosen script",
    "K7": "card 7 — narration direction (tone per scene) and the background music prompt",
    "K8": "card 8 — keyframes (first frame of every generated scene) and motion prompts for WAN",
}


def _cfg() -> dict:
    return load_config().get("reklamy_memory") or {}


def enabled() -> bool:
    return bool(_cfg().get("enabled", True))


def _dir(episode_id: str):
    d = store.episode_dir(episode_id) / "memory"
    d.mkdir(parents=True, exist_ok=True)
    return d


def log(episode_id: str, card: str, text: str, kind: str = "action") -> None:
    text = " ".join(str(text or "").split())
    if not text:
        return
    item = {"at": store.now(), "card": card, "kind": kind, "text": text[:int(_cfg().get("entry_max_chars", 600))]}
    with (_dir(episode_id) / "journal.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(item, ensure_ascii=False) + "\n")


def journal(episode_id: str) -> list[dict]:
    path = _dir(episode_id) / "journal.jsonl"
    if not path.is_file():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def notes(episode_id: str) -> list[dict]:
    path = _dir(episode_id) / "notes.json"
    return (json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}).get("notes", [])


def _write_notes(episode_id: str, items: list[dict]) -> list[dict]:
    (_dir(episode_id) / "notes.json").write_text(json.dumps({"notes": items}, ensure_ascii=False, indent=1),
                                                encoding="utf-8")
    return items


def add_note(episode_id: str, text: str, card: str) -> list[dict]:
    text = str(text or "").strip()
    if not text:
        raise ValueError("pusta uwaga")
    items = notes(episode_id)
    items.append({"id": uuid.uuid4().hex[:8], "text": text, "card": card or "", "at": store.now(), "active": True})
    log(episode_id, card or "-", f"Twoja uwaga: {text}", "note")
    return _write_notes(episode_id, items)


def set_note(episode_id: str, note_id: str, active: bool | None = None, delete: bool = False) -> list[dict]:
    items = notes(episode_id)
    n = next((x for x in items if x["id"] == note_id), None)
    if n is None:
        raise FileNotFoundError(note_id)
    if delete:
        items = [x for x in items if x["id"] != note_id]
        log(episode_id, n.get("card") or "-", f"Usunięto uwagę: {n['text']}", "note")
    elif active is not None:
        n["active"] = bool(active)
        log(episode_id, n.get("card") or "-", f"Uwaga {'włączona' if active else 'wyłączona'}: {n['text']}", "note")
    return _write_notes(episode_id, items)


def _chosen(items: list[dict], chosen: str | None) -> dict | None:
    return next((x for x in items if x.get("id") == chosen), None) if chosen else None


def brief(episode_id: str, phase: str | None = None) -> str:
    from src.reklamy.k3_understand import production_settings

    ep = store.read_episode(episode_id)
    form = store.read_form(episode_id)
    lines = ["GOAL: one short vertical video ad for the product below — it must hold the viewer to the end and "
             "make them act on the call to action. Every stage serves this goal and stays consistent with "
             "what was already decided (see the journal)."]
    if phase in TASKS:
        lines.append(f"CURRENT TASK: {TASKS[phase]}.")
    done = [f"{c} {CARD_NAMES[c]}" for c in store.CARDS if ep["approvals"].get(c)]
    lines.append("APPROVED CARDS: " + (", ".join(done) if done else "none yet"))
    prod = [f"{k}: {form[k]['value']}" for k in ("product_name", "product_use", "price", "url")
            if form.get(k, {}).get("use") and form[k].get("value")]
    if prod:
        lines.append("PRODUCT: " + "; ".join(prod))
    lines.append("PRODUCTION SETTINGS:\n" + production_settings(episode_id))
    und = (store.read_understanding(episode_id).get("result") or {})
    if und.get("summary"):
        lines.append(f"UNDERSTANDING (card 3): {und['summary']} — facts: {len(und.get('facts') or [])}")
    cd = store.read_concepts(episode_id)
    c = _chosen(cd["concepts"], cd["chosen"])
    if c:
        state = "approved" if ep["approvals"].get("k4") else "chosen, not approved yet"
        lines.append(f"CHOSEN CONCEPT ({state}): „{c.get('title')}” — hook: {c.get('hook')} | idea: {c.get('idea')} "
                     f"| flow: {c.get('flow')} | call to action: {c.get('cta')}")
    sd = store.read_scripts(episode_id)
    s = _chosen(sd["scripts"], sd["chosen"])
    if s:
        state = "approved" if ep["approvals"].get("k5") else "chosen, not approved yet"
        scenes = "; ".join(f"{x['id']} [{x['kind']}, ~{x.get('duration_s', '?')} s] "
                           f"{x.get('narration') or x.get('speech') or x.get('visual') or ''}"[:220]
                           for x in s.get("scenes") or [])
        lines.append(f"CHOSEN SCRIPT ({state}): „{s.get('title')}”, ~{s.get('total_s')} s — {scenes}")
    return "\n".join(lines)


def _embed(texts: list[str], phase: str) -> list[list[float]]:
    cfg = _cfg()
    if backends.is_api("text"):
        return backends.embed(texts, float(cfg.get("embed_timeout_s", 300)), phase)
    model = str(cfg.get("embed_model") or "nomic-embed-text")
    base = str(cfg.get("embed_url") or load_config()["reklamy_llm"]["base_url"]).rstrip("/")
    out: list[list[float]] = []
    batch = int(cfg.get("embed_batch", 32))
    for i in range(0, len(texts), batch):
        try:
            r = requests.post(f"{base}/api/embed", json={"model": model, "input": texts[i:i + batch]},
                              timeout=float(cfg.get("embed_timeout_s", 300)))
            r.raise_for_status()
            vecs = r.json().get("embeddings") or []
        except (requests.RequestException, ValueError) as exc:
            hard_stop(phase, "reklamy_memory.embed_model", model,
                      f"embeddingi pamięci odcinka nie działają ({exc}) — sprawdź `ollama list` "
                      f"(np. `ollama pull {model}`) albo wyłącz reklamy_memory.enabled")
        if len(vecs) != len(texts[i:i + batch]):
            hard_stop(phase, "reklamy_memory.embed_model", model, "Ollama zwróciła inną liczbę embeddingów niż tekstów")
        out += vecs
    return out


def _chunks(text: str) -> list[str]:
    size, overlap = int(_cfg().get("chunk_chars", 900)), int(_cfg().get("chunk_overlap", 150))
    text = str(text or "").strip()
    if len(text) <= size:
        return [text] if text else []
    out, start = [], 0
    while start < len(text):
        end = min(len(text), start + size)
        if end < len(text):
            cut = max(text.rfind("\n", start + size // 2, end), text.rfind(". ", start + size // 2, end))
            end = cut + 1 if cut > 0 else end
        out.append(text[start:end].strip())
        if end >= len(text):
            break
        start = max(end - overlap, start + 1)
    return [c for c in out if c]


def index_sources(episode_id: str, sources: list[dict], phase: str, log_fn=print) -> int:
    if not enabled():
        return 0
    items = [{"source": s["id"], "label": s.get("label") or s["id"], "text": ch}
             for s in sources for ch in _chunks(s.get("text", ""))]
    if not items:
        return 0
    log_fn(f"pamięć odcinka: indeksuję {len(items)} kawałków materiałów ({_cfg().get('embed_model', 'nomic-embed-text')})")
    vecs = _embed([f"search_document: {x['text']}" for x in items], phase)
    for x, v in zip(items, vecs):
        x["vec"] = [round(float(a), 6) for a in v]
    (_dir(episode_id) / "index.json").write_text(json.dumps(
        {"model": _cfg().get("embed_model", "nomic-embed-text"), "built_at": store.now(), "chunks": items},
        ensure_ascii=False), encoding="utf-8")
    return len(items)


def _cos(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def retrieve(episode_id: str, query: str, phase: str, k: int | None = None) -> list[dict] | None:
    path = _dir(episode_id) / "index.json"
    if not path.is_file():
        return None
    chunks = json.loads(path.read_text(encoding="utf-8")).get("chunks") or []
    if not chunks or not query.strip():
        return []
    q = _embed([f"search_query: {query[:4000]}"], phase)[0]
    ranked = sorted(chunks, key=lambda c: -_cos(q, c["vec"]))
    return ranked[:int(k or _cfg().get("top_k", 6))]


def _query(episode_id: str, phase: str) -> str:
    parts = [TASKS.get(phase, "")]
    form = store.read_form(episode_id)
    if form.get("product_name", {}).get("value"):
        parts.append(form["product_name"]["value"])
    cd = store.read_concepts(episode_id)
    c = _chosen(cd["concepts"], cd["chosen"])
    if c:
        parts += [c.get("hook") or "", c.get("idea") or "", c.get("cta") or ""]
    sd = store.read_scripts(episode_id)
    s = _chosen(sd["scripts"], sd["chosen"])
    if s:
        parts += [x.get("narration") or x.get("speech") or x.get("visual") or "" for x in s.get("scenes") or []]
    return "\n".join(p for p in parts if p)


def block(episode_id: str, phase: str, log_fn=print, rag: bool = True) -> str:
    if not enabled():
        return ""
    cfg = _cfg()
    head = ["=== EPISODE MEMORY (context of the whole ad production — keep every answer consistent with it) ===",
            brief(episode_id, phase)]
    active = [n for n in notes(episode_id) if n.get("active")]
    if active:
        head.append("CLIENT'S NOTES (always respect them in this and every later stage):\n"
                    + "\n".join(f"- {n['text']}" for n in active))
    j = [e for e in journal(episode_id) if e.get("kind") != "note"][-int(cfg.get("journal_last", 40)):]
    hits: list[dict] = []
    if rag and phase != "K3":
        found = retrieve(episode_id, _query(episode_id, phase), phase)
        if found is None:
            log_fn("  pamięć odcinka: brak indeksu materiałów — przelicz kartę 3, żeby go zbudować")
        hits = found or []

    def render() -> str:
        parts = list(head)
        if j:
            parts.append("JOURNAL (what was done and decided so far, oldest first):\n"
                         + "\n".join(f"- [{e['card']}] {e['text']}" for e in j))
        if hits:
            parts.append("RELEVANT CLIENT MATERIAL (retrieved excerpts; facts still need the fact list):\n"
                         + "\n".join(f"[{h['source']}] {h['text']}" for h in hits))
        parts.append("=== END OF EPISODE MEMORY ===")
        return "\n\n".join(parts)

    limit = int(cfg.get("max_chars", 16000))
    text = render()
    while len(text) > limit and (len(j) > 5 or hits):
        if len(j) > 5:
            j.pop(0)
        else:
            hits.pop()
        text = render()
    log_fn(f"  pamięć odcinka: {len(text)} zn. (uwag {len(active)}, wpisów dziennika {len(j)}, "
           f"kawałków materiałów {len(hits)})")
    return text + "\n\n"


def view(episode_id: str) -> dict:
    idx = _dir(episode_id) / "index.json"
    meta = {}
    if idx.is_file():
        d = json.loads(idx.read_text(encoding="utf-8"))
        meta = {"built_at": d.get("built_at"), "model": d.get("model"), "chunks": len(d.get("chunks") or [])}
    return {"enabled": enabled(), "notes": notes(episode_id), "journal": journal(episode_id)[-200:],
            "brief": brief(episode_id), "index": meta}
