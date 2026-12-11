from __future__ import annotations

import argparse
import re
import sys
import unicodedata
from datetime import datetime

from src.common.config import load_config
from src.common.errors import PipelineStopError, hard_stop
from src.reklamy import llm
from src.reklamy.common import PROFILE_FIELDS
from src.reklamy.episodes import (
    PHOTO_TAGS,
    dump_debug,
    episode_dir,
    read_episode,
    read_form,
    read_scrape,
    resolve_input,
    write_brief,
)

PHASE = "K1"

FACT_KINDS = ("feature", "benefit", "proof", "spec", "usage", "warning", "review", "offer")

FACTS_SYSTEM = (
    "You extract product facts for advertising production. Use ONLY information "
    "stated in the provided SOURCES. Never infer, generalise, embellish or add "
    "knowledge from outside the sources. Every fact MUST include a verbatim quote "
    "(3-25 words) copied exactly from the source it comes from, in the source's "
    "original language — facts without an exact quote are discarded. Write the "
    "fact text itself in concise English. Classify each fact with one kind: "
    + ", ".join(FACT_KINDS) + ". Report gaps that would weaken an ad (no proof, "
    "unclear benefit, missing usage context, claims needing legal care such as "
    "health or 'best'), taking into account BOTH the sources and the KNOWN FACTS "
    "from the client form — never report as missing something the known facts "
    "already cover. Write gap messages in Polish. KNOWN FACTS are context only: "
    "do not extract facts from them. Respond with JSON only."
)

FACTS_PROMPT = """PRODUCT: {name}

KNOWN FACTS (client form — context for gaps only, not a source):
{known}

SOURCES:
{sources}

Return JSON:
{{
  "facts": [
    {{"text": "...", "kind": "feature|benefit|proof|spec|usage|warning|review|offer",
      "source_id": "<id of the source block>", "quote": "<exact words from that source>"}}
  ],
  "gaps": [{{"field": "...", "message": "..."}}]
}}"""

PHOTO_SYSTEM = (
    "You analyse product photos for ad production. Describe only what is visible. "
    "Copy text printed on the product exactly as visible, including cut-off words. "
    "Respond with JSON only."
)

PHOTO_PROMPT = """Classify this photo of the product "{name}" with one tag:
- "packshot": product alone, clean or plain background
- "in_use": product being used or shown in a real setting / in hands
- "detail_label": close-up of a detail, label or packaging text

Return JSON:
{{"tag": "packshot|in_use|detail_label", "description": "<one sentence>",
  "visible_text": "<text printed on the product, or empty>"}}"""


PROFILE_SYSTEM = (
    "You identify what product an ad is being made for, using ONLY the data given "
    "(client form, extracted facts, photo and footage descriptions). Do not assume "
    "any brand, niche or category that the data does not indicate. Client form "
    "fields take priority: if the client gave a category, keep it. Keep every field "
    "short (a phrase or one sentence), concrete and visual. Leave a field empty when "
    "the data gives no basis for it. Write in English. Respond with JSON only."
)

PROFILE_PROMPT = """CLIENT FORM:
  name: {name}
  category: {category}
  USP: {usp}
  dimensions: {dimensions}
  brand: {brand}

FACTS:
{facts}

PHOTOS:
{photos}

Return JSON:
{{"product_type": "<what the product is, a few words>",
  "category": "<product category>",
  "physical_form": "<how the product physically looks: shape, packaging, material>",
  "use_context": "<where and when it is used>",
  "audience": "<who typically uses it>",
  "demonstration": "<what showing the product working looks like on camera>",
  "visual_setting": "<typical setting for scenes with this product>",
  "presenter_persona": "<who would credibly present it on camera: age range, look, style>"}}"""


def product_profile(form: dict, facts: list[dict], photos: list[dict], model: str | None) -> dict:
    p = form["product"]
    photo_text = "\n".join(
        f"- [{ph.get('tag') or 'untagged'}] {ph.get('description') or ''}"
        + (f" | text on product: {ph['visible_text']}" if ph.get("visible_text") else "")
        for ph in photos if ph.get("description") or ph.get("visible_text")) or "- (none)"
    prompt = PROFILE_PROMPT.format(
        name=p["name"] or "-", category=p["category"] or "-", usp=p["usp"] or "-",
        dimensions=p["dimensions"] or "-", brand=form["brand"].get("name") or "-",
        facts="\n".join(f"- ({f.get('kind', '?')}) {f['text']}" for f in facts) or "- (none)",
        photos=photo_text)
    print(f"[{PHASE}] profil produktu (model {llm.model_name('ads_llm', model)})", flush=True)
    try:
        data, _raw = llm.generate_json(prompt, PROFILE_SYSTEM, model)
    except ValueError as exc:
        hard_stop(PHASE, "llm_response", None, f"profil produktu: odpowiedź LLM nie jest poprawnym JSON: {exc}")
        raise AssertionError("unreachable")
    prof = {k: str(data.get(k) or "").strip() for k in PROFILE_FIELDS}
    if p["category"]:
        prof["category"] = p["category"]
    for k, v in prof.items():
        if v:
            print(f"[{PHASE}]   {k}: {v}", flush=True)
    return prof


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "").lower()
    text = re.sub(r"[\u2018\u2019\u201c\u201d\"'`]", "", text)
    return re.sub(r"\s+", " ", text).strip()


def deterministic_gaps(form: dict, ep_photos: list[dict]) -> list[dict]:
    gaps: list[dict] = []

    def add(severity: str, field: str, message: str, blocks: str | None = None) -> None:
        gap = {"severity": severity, "field": field, "message": message, "by": "rules"}
        if blocks:
            gap["blocks"] = blocks
        gaps.append(gap)

    p = form["product"]
    if not p["name"]:
        add("blocker", "product.name", "Brak nazwy produktu.", "K2")
    if not ep_photos:
        add("blocker", "photos", "Brak zdjęć produktu — reklama nie powstanie bez prawdziwego zdjęcia.", "K6")
    elif not any(ph.get("tag") == "packshot" for ph in ep_photos):
        add("warn", "photos", "Żadne zdjęcie nie ma tagu packshot (produkt na czystym tle) — "
                              "najlepszy materiał do wklejania produktu w scenę.")
    elif len(ep_photos) < 3:
        add("warn", "photos", "Mniej niż 3 zdjęcia — zalecane 3-8 (różne kąty, w użyciu).")
    if not p["usp"]:
        add("warn", "product.usp", "Brak USP — strategia będzie zgadywać, co wyróżnia produkt.")
    if not p["price"] and not p["offer"]:
        add("warn", "product.price", "Brak ceny i oferty — CTA bez konkretu.")
    if p["price"] and form.get("provenance", {}).get("product.price") == "web" \
            and not form.get("price_confirmed"):
        add("blocker", "product.price", "Cena pochodzi ze strony i nie jest potwierdzona — "
                                        "potwierdź w formularzu, zanim trafi do reklamy.", "K4")
    m = form["market"]
    if not m["languages"]:
        add("blocker", "market.languages", "Nie wybrano żadnego języka.", "K4")
    if not m["platforms"]:
        add("blocker", "market.platforms", "Nie wybrano żadnej platformy.", "K4")
    v = form["voice"]
    if v["kind"] == "builtin" and not v["builtin"]:
        add("blocker", "voice.builtin", "Nie wpisano opisu głosu lektora.", "K7")
    if v["kind"] == "clone":
        if not v["clone_file"]:
            add("blocker", "voice.clone_file", "Wybrano klon głosu, ale bez próbki.", "K7")
        if not v["consent"]:
            add("blocker", "voice.consent", "Brak potwierdzenia zgody właściciela głosu na klonowanie.", "K7")
    pr = form["presenter"]
    if pr["mode"] == "upload" and not pr["portrait_file"]:
        add("blocker", "presenter.portrait_file", "Wybrano wgranego prezentera, ale bez portretu.", "K6")
    if form["ad_type"] == "presenter" and pr["mode"] == "none":
        add("blocker", "presenter.mode", "Typ reklamy „prezenter” wymaga prezentera (wygeneruj albo wgraj).", "K5")
    return gaps


def form_facts(form: dict) -> list[dict]:
    p = form["product"]
    prov = form.get("provenance") or {}
    facts = []

    def add(text: str, kind: str, field: str) -> None:
        if text:
            source = prov.get(field, "client")
            facts.append({"text": text, "kind": kind, "source": source, "field": field,
                          "confirmed": source == "client" or (field == "product.price"
                                                              and form.get("price_confirmed"))})

    add(p["name"] and f"Product name: {p['name']}", "spec", "product.name")
    add(p["category"] and f"Category: {p['category']}", "spec", "product.category")
    add(p["usp"], "benefit", "product.usp")
    add(p["price"] and f"Price: {p['price']}", "offer", "product.price")
    add(p["offer"], "offer", "product.offer")
    add(p["dimensions"] and f"Dimensions: {p['dimensions']}", "spec", "product.dimensions")
    for claim in p["claims_required"]:
        add(claim, "proof", "product.claims_required")
    for disclaimer in p["disclaimers"]:
        add(disclaimer, "warning", "product.disclaimers")
    return facts


def text_sources(episode_id: str, form: dict) -> list[dict]:
    from src.rolki_wan_audio.w1_analysis import load_source_document

    blocks: list[dict] = []
    if form["sources"].get("documents"):
        docs_dir = episode_dir(episode_id) / "inputs" / "docs"
        for path in sorted(docs_dir.glob("*")) if docs_dir.exists() else []:
            if path.is_file():
                blocks.append({"id": f"doc:{path.name}", "source": f"doc:{path.name}",
                               "text": load_source_document(path)})
    if form["sources"].get("url"):
        try:
            scrape = read_scrape(episode_id)
        except FileNotFoundError:
            scrape = None
        if scrape:
            parts = []
            desc = (scrape.get("fields") or {}).get("description", {}).get("value")
            if desc:
                parts.append(desc)
            if scrape.get("page_text"):
                parts.append(scrape["page_text"])
            if parts:
                blocks.append({"id": "web", "source": "web", "text": "\n\n".join(parts),
                               "url": scrape.get("final_url"), "fetched_at": scrape.get("fetched_at")})
            reviews = scrape.get("reviews") or []
            if reviews:
                blocks.append({"id": "web_reviews", "source": "web",
                               "text": "\n".join(f"- {r['text']}" for r in reviews),
                               "url": scrape.get("final_url"), "fetched_at": scrape.get("fetched_at")})
    return blocks


def extract_facts(episode_id: str, name: str, blocks: list[dict], model: str | None,
                  max_chars: int, known: list[dict]) -> tuple[list[dict], list[dict], list[dict]]:
    budget = max_chars
    rendered = []
    for block in blocks:
        text = block["text"][: max(0, budget)]
        budget -= len(text)
        if text.strip():
            rendered.append(f"[SOURCE id={block['id']}]\n{text}\n[/SOURCE]")
    if not rendered:
        return [], [], []

    known_text = "\n".join(f"- {f['text']}" for f in known) or "- (none)"
    prompt = FACTS_PROMPT.format(name=name or "(unknown)", known=known_text,
                                 sources="\n\n".join(rendered))
    print(f"[{PHASE}] ekstrakcja faktów: {len(rendered)} źródeł, "
          f"model {llm.model_name('ads_llm', model)}", flush=True)
    try:
        data, raw = llm.generate_json(prompt, FACTS_SYSTEM, model)
    except ValueError as exc:
        hard_stop(PHASE, "llm_response", None, f"odpowiedź LLM nie jest poprawnym JSON: {exc}")
        raise AssertionError("unreachable")

    by_id = {b["id"]: b for b in blocks}
    accepted, rejected = [], []
    for fact in data.get("facts") or []:
        block = by_id.get(str(fact.get("source_id") or ""))
        quote = str(fact.get("quote") or "").strip()
        text = str(fact.get("text") or "").strip()
        kind = fact.get("kind") if fact.get("kind") in FACT_KINDS else "feature"
        if not block or not quote or not text or _norm(quote) not in _norm(block["text"]):
            rejected.append({"text": text, "quote": quote, "source_id": fact.get("source_id"),
                             "reason": "cytatu nie ma w źródle" if block else "nieznane źródło"})
            continue
        entry = {"text": text, "kind": kind, "source": block["source"], "quote": quote,
                 "confirmed": False}
        if block.get("url"):
            entry["url"] = block["url"]
            entry["fetched_at"] = block.get("fetched_at")
        accepted.append(entry)
    if rejected:
        path = dump_debug(episode_id, PHASE, raw)
        print(f"[{PHASE}] odrzucone fakty bez potwierdzenia w źródle: {len(rejected)} "
              f"(surowa odpowiedź: {path})", flush=True)
    gaps = [{"severity": "warn", "field": str(g.get("field") or ""),
             "message": str(g.get("message") or ""), "by": "llm"}
            for g in data.get("gaps") or [] if g.get("message")]
    return accepted, rejected, gaps


def footage_facts(episode_id: str, form: dict) -> list[dict]:
    from src.reklamy.episodes import read_artifact
    if not form["sources"].get("footage"):
        return []
    try:
        videos = read_artifact(episode_id, "footage").get("videos") or []
    except FileNotFoundError:
        return []
    out, seen = [], set()
    for v in videos:
        for s in v.get("segments") or []:
            text = str(s.get("demonstrates") or "").strip()
            if not text or not s.get("usable") or text.lower() in seen:
                continue
            seen.add(text.lower())
            out.append({"text": text, "kind": "proof", "confirmed": False,
                        "source": f"footage:{v['file'].split('/')[-1]}@{s['start']:.1f}-{s['end']:.1f}s",
                        "segment": s["id"]})
    if out:
        print(f"[{PHASE}] fakty z nagrań (KV): {len(out)} — do potwierdzenia", flush=True)
    return out


def analyse_photos(episode_id: str, form: dict, model: str | None) -> list[dict]:
    out = []
    for photo in form.get("photos") or []:
        path = resolve_input(episode_id, photo["file"])
        entry = {"file": photo["file"], "from_web": bool(photo.get("from_web")),
                 "tag": photo.get("tag") or "", "tag_source": "client" if photo.get("tag") else "",
                 "description": "", "visible_text": ""}
        if not path.is_file():
            continue
        print(f"[{PHASE}] VLM: {photo['file']}", flush=True)
        try:
            data, _ = llm.vision_json(PHOTO_PROMPT.format(name=form["product"]["name"] or "product"),
                                      [str(path)], PHOTO_SYSTEM, model)
        except ValueError as exc:
            print(f"[{PHASE}] uwaga: VLM nie zwrócił JSON dla {photo['file']} ({exc})", flush=True)
            out.append(entry)
            continue
        entry["description"] = str(data.get("description") or "").strip()
        entry["visible_text"] = str(data.get("visible_text") or "").strip()
        if not entry["tag"] and data.get("tag") in PHOTO_TAGS:
            entry["tag"] = data["tag"]
            entry["tag_source"] = "vlm"
        out.append(entry)
    return out


def run(episode_id: str) -> dict:
    cfg = load_config().get("ads_llm") or {}
    state = read_episode(episode_id)
    models = state.get("models") or {}
    form = read_form(episode_id)

    photos = []
    if form["sources"].get("photos"):
        photos = analyse_photos(episode_id, form, models.get("K1_vlm"))
    else:
        photos = [{"file": p["file"], "tag": p.get("tag") or "", "tag_source": "client",
                   "from_web": bool(p.get("from_web")), "description": "", "visible_text": ""}
                  for p in form.get("photos") or []]

    gaps = deterministic_gaps(form, photos)
    facts = form_facts(form)
    blocks = text_sources(episode_id, form)
    web_facts, rejected, llm_gaps = extract_facts(
        episode_id, form["product"]["name"], blocks, models.get("K1"),
        int(cfg.get("max_source_chars", 24000)), facts)
    facts += web_facts
    facts += footage_facts(episode_id, form)
    gaps += llm_gaps
    profile = product_profile(form, facts, photos, models.get("K1"))

    examples_dir = episode_dir(episode_id) / "inputs" / "examples"
    examples = sorted(p.name for p in examples_dir.glob("*")) if examples_dir.exists() else []

    brief = {
        "generated_at": _now(),
        "product": form["product"],
        "brand": form["brand"],
        "market": form["market"],
        "voice": form["voice"],
        "presenter": form["presenter"],
        "ad_type": form["ad_type"],
        "variants": form["variants"],
        "sources": form["sources"],
        "product_url": form.get("product_url", ""),
        "profile": profile,
        "facts": facts,
        "rejected_facts": rejected,
        "photos": photos,
        "examples": examples if form["sources"].get("examples") else [],
        "gaps": gaps,
        "models": {"K1": llm.model_name("ads_llm", models.get("K1")),
                   "K1_vlm": llm.model_name("ads_vlm", models.get("K1_vlm"))},
    }
    blockers = [g for g in gaps if g["severity"] == "blocker"]
    brief["blocking"] = sorted({g["blocks"] for g in blockers if g.get("blocks")})
    write_brief(episode_id, brief)
    print(f"[{PHASE}] OK — fakty: {len(facts)} (ze źródeł: {len(web_facts)}, odrzucone: "
          f"{len(rejected)}), zdjęcia: {len(photos)}, braki: {len(gaps)} "
          f"(blokujące: {len(blockers)})", flush=True)
    for gap in gaps:
        where = f" (blokuje {gap['blocks']})" if gap.get("blocks") else ""
        print(f"[{PHASE}]   [{gap['severity']}{where}] {gap['field']}: {gap['message']}", flush=True)
    return brief


def main() -> None:
    parser = argparse.ArgumentParser(description="K1 — brief (tryb Reklamy)")
    parser.add_argument("episode_id")
    args = parser.parse_args()
    try:
        run(args.episode_id)
    except PipelineStopError as exc:
        print(exc, flush=True)
        sys.exit(1)
    except FileNotFoundError as exc:
        print(f"[HARD-STOP @ {PHASE}] {exc}", flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
