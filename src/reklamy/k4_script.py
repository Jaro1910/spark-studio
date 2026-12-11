from __future__ import annotations

import re
from datetime import datetime

from src.common.errors import hard_stop
from src.reklamy import common, hooks as hook_lib
from src.reklamy.episodes import LANGUAGES, read_artifact, read_form, write_artifact

PHASE = "K4"

WRITER_SYSTEM = (
    "You write scripts for short vertical video ads. Write natively in the target "
    "language — this is transcreation, not translation: adapt idioms, examples, "
    "humour and sentence length for native speakers of that market. Keep ONE promise "
    "and make every line serve it. Claims about the product may only come from the "
    "CONFIRMED FACTS; put the ids of the facts a body line relies on ONLY in its "
    "fact_ids list (empty list if the line makes no product claim) — never write "
    "fact ids like [f3] inside spoken or on_screen text, it is read aloud. Never invent numbers, prices, ratings or "
    "certifications. Avoid the forbidden words. HOOKS: write exactly one hook per "
    "assigned formula, in the given order, following that formula's mechanism — "
    "specific to this product and audience, never a generic line that could sell "
    "anything. A hook is only the opener: it opens a curiosity loop and the FIRST "
    "body line must close it with a confirmed fact (no bait without payoff). The on-screen text is short (a few words), readable without sound, "
    "and must not simply repeat the spoken line word for word. Respond with JSON only."
)

WRITER_PROMPT = """LANGUAGE: {language} ({lang})
PRODUCT: {name}
BRAND: {brand}
PRODUCT PROFILE (recognised from the episode data — use it to make hooks and
examples specific to this product's world; it is context, NOT a source of claims):
{profile}
STRATEGY
  angle: {angle}
  audience: {audience}
  promise: {promise}
  reason to believe: {rtb}
  tone: {tone}
  ad type: {ad_type}

CONFIRMED FACTS:
{facts}

OFFER FOR CTA: {offer}
WEBSITE FOR CTA: {website}
REQUIRED CLAIMS (must appear): {claims}
DISCLAIMERS (on screen at the end): {disclaimers}
FORBIDDEN WORDS: {forbidden}

HOOK FORMULAS (one hook per formula, same order). The examples only show the
MECHANISM and may come from a different product — never reuse their topic or wording:
{hook_formulas}
Never start a hook with generic ad openers such as: {generic}.

LENGTH — the ad lasts only {duration} s, so the structure is strict:
- each hook: at most {hook_words} spoken words (one per formula above),
- body: exactly {body_sentences} spoken lines, each at most {sentence_words} words,
- cta: at most {cta_words} spoken words.
Count the words of every line before answering; shorter is better than longer.
{feedback}
Return JSON:
{{"hooks": [{{"formula": "<formula id>", "spoken": "...", "on_screen": "..."}}],
  "body": [{{"spoken": "...", "on_screen": "...", "fact_ids": ["f1"]}}],
  "cta": {{"spoken": "...", "on_screen": "..."}}}}"""

CRITIC_SYSTEM = (
    "You are a strict ad compliance and quality reviewer. Check the script against "
    "the confirmed facts and strategy. Report only real problems: product claims not "
    "supported by the listed facts, more than one promise, a weak, slow or generic "
    "hook (one that could sell any product), a hook that teases a secret or surprise "
    "which the first body line does not pay off with a confirmed fact (clickbait), "
    "unnatural or translated-sounding language for native speakers, legally risky "
    "wording (superlatives like best/No.1, guarantees, health or safety promises) "
    "unless a fact explicitly supports it. Write problems and fixes in Polish. "
    "Respond with JSON only."
)

CRITIC_PROMPT = """LANGUAGE: {language}
PROMISE: {promise}
CONFIRMED FACTS:
{facts}

SCRIPT:
{script}

Return JSON: {{"issues": [{{"line_id": "h1|b1|cta|...", "problem": "...", "fix": "..."}}]}}
Return an empty list when the script is fine."""


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def budget(form: dict, lang: str) -> dict:
    r = common.rules()
    wps = common.words_per_second(lang)
    duration = int(form["market"]["duration_s"])
    words_max = int(duration * wps * float(r.get("speech_fill", 0.85)))
    hook_words = int((float(r.get("hook_max_s", 3)) - float(r.get("line_pause_s", 0.3))) * wps)
    cta_words = int(r.get("cta_max_words", 7))
    sentence_words = int(r.get("sentence_max_words", 9))
    body_sentences = max(1, (words_max - hook_words - cta_words) // sentence_words)
    return {
        "words_max": words_max,
        "words_min": int(words_max * float(r.get("min_fill", 0.6))),
        "hook_words": hook_words,
        "cta_words": cta_words,
        "sentence_words": sentence_words,
        "body_sentences": body_sentences,
        "on_screen_max_chars": int(r.get("on_screen_max_chars", 42)),
        "words_per_second": wps,
    }


FACT_TAG = re.compile(r"\s*[\[(]\s*f\d+(?:\s*[,;]\s*f\d+)*\s*[\])]", re.IGNORECASE)


def _numbers(text: str) -> set[str]:
    return {n.replace(",", ".") for n in re.findall(r"(?<![\w.,])\d+(?:[.,]\d+)?(?![\w])", text or "")}


def _lines(script: dict) -> list[tuple[str, dict]]:
    out = [(h["id"], h) for h in script.get("hooks") or []]
    out += [(b["id"], b) for b in script.get("body") or []]
    if script.get("cta"):
        out.append(("cta", script["cta"]))
    return out


def check_script(script: dict, facts: list[dict], form: dict) -> list[dict]:
    b = script.get("budget") or budget(form, script["lang"])
    issues: list[dict] = []

    def add(level: str, line_id: str, message: str) -> None:
        issues.append({"level": level, "line_id": line_id, "message": message, "by": "rules"})

    hooks = script.get("hooks") or []
    body = script.get("body") or []
    cta = script.get("cta") or {}
    if not hooks:
        add("error", "hooks", "Brak hooka.")
    if not body:
        add("error", "body", "Brak treści.")
    if not str(cta.get("spoken") or "").strip():
        add("error", "cta", "Brak CTA.")

    first_hook = hooks[0]["spoken"] if hooks else ""
    total = common.words(first_hook) + sum(common.words(x.get("spoken", "")) for x in body) \
        + common.words(cta.get("spoken", ""))
    script["word_count"] = total
    if total > b["words_max"]:
        add("error", "body", f"Za długo: {total} słów, limit {b['words_max']} dla "
                             f"{form['market']['duration_s']} s — skróć zdania do limitów per linia.")
    elif total < b["words_min"]:
        add("warn", "body", f"Krótko: {total} słów, zalecane min. {b['words_min']}.")
    for h in hooks:
        n = common.words(h.get("spoken", ""))
        if n > b["hook_words"]:
            add("error", h["id"], f"Hook za długi: {n} słów, limit {b['hook_words']} (~3 s).")
    for x in body:
        n = common.words(x.get("spoken", ""))
        if n > b.get("sentence_words", 99):
            add("warn", x["id"], f"Zdanie ma {n} słów — maks. {b['sentence_words']}.")
    n_cta = common.words(cta.get("spoken", ""))
    if n_cta > b.get("cta_words", 99):
        add("warn", "cta", f"CTA ma {n_cta} słów — maks. {b['cta_words']}.")

    assigned = [f["id"] for f in script.get("hook_formulas") or []]
    missing = [fid for fid in assigned if fid not in {h.get("formula") for h in hooks}]
    if missing:
        add("warn", "hooks", f"Brak hooków dla formuł: {', '.join(missing)}.")

    openers = hook_lib.generic_openers(script["lang"])
    for h in hooks:
        low = h.get("spoken", "").strip().lower()
        hit = next((o for o in openers if low.startswith(o)), None)
        if hit:
            add("warn", h["id"], f"Generyczne otwarcie „{hit}” — hook ma być konkretny dla produktu.")

    forbidden = [w for w in form["product"]["forbidden_words"] if w]
    fact_ids = {f["id"] for f in facts}
    known_numbers = set()
    for f in facts:
        known_numbers |= _numbers(f["text"])
    for key in ("price", "offer", "dimensions"):
        known_numbers |= _numbers(form["product"].get(key, ""))
    known_numbers |= _numbers(form["brand"].get("website", ""))
    known_numbers |= _numbers(str(form["market"]["duration_s"]))

    for line_id, line in _lines(script):
        text = f"{line.get('spoken', '')} {line.get('on_screen', '')}"
        if FACT_TAG.search(text):
            add("error", line_id, "Znacznik faktu (np. [f12]) w tekście — lektor przeczyta go na głos; "
                                  "usuń go z tekstu, id faktu wpisz w pole „Fakty”.")
            text = FACT_TAG.sub("", text)
        for w in forbidden:
            if re.search(rf"(?<!\w){re.escape(w)}(?!\w)", text, flags=re.IGNORECASE):
                add("error", line_id, f"Słowo zakazane: „{w}”.")
        for num in sorted(_numbers(text) - known_numbers):
            add("error", line_id, f"Liczba „{num}” nie ma źródła w potwierdzonych faktach ani ofercie.")
        if len(line.get("on_screen", "")) > b["on_screen_max_chars"]:
            add("warn", line_id, f"Tekst na ekranie ma {len(line['on_screen'])} znaków "
                                 f"(zalecane ≤ {b['on_screen_max_chars']}).")
        bad = [x for x in line.get("fact_ids") or [] if x not in fact_ids]
        if bad:
            add("error", line_id, f"Nieznane fact_ids: {', '.join(bad)}.")
    return issues


def _clean(text, ids: list[str] | None = None) -> str:
    text = str(text or "")
    if ids is not None:
        for tag in FACT_TAG.findall(text):
            ids.extend(x.lower() for x in re.findall(r"f\d+", tag, flags=re.IGNORECASE))
    return re.sub(r"\s{2,}", " ", FACT_TAG.sub("", text)).strip()


def _normalise(raw: dict, formulas: list[dict] | None = None) -> dict:
    ids = [f["id"] for f in formulas or []]
    hooks = []
    for h in raw.get("hooks") or []:
        spoken = _clean(h.get("spoken"))
        if not spoken:
            continue
        pos = len(hooks)
        formula = str(h.get("formula") or "").strip()
        if formula not in ids:
            formula = ids[pos] if pos < len(ids) else ""
        hooks.append({"id": f"h{pos + 1}", "formula": formula, "spoken": spoken,
                      "on_screen": _clean(h.get("on_screen"))})
    body = []
    for x in raw.get("body") or []:
        ids = [str(f) for f in x.get("fact_ids") or []]
        spoken = _clean(x.get("spoken"), ids)
        if spoken:
            body.append({"id": f"b{len(body) + 1}", "spoken": spoken,
                         "on_screen": _clean(x.get("on_screen"), ids),
                         "fact_ids": list(dict.fromkeys(ids))})
    cta = raw.get("cta") or {}
    return {"hooks": hooks, "body": body,
            "cta": {"spoken": _clean(cta.get("spoken")), "on_screen": _clean(cta.get("on_screen"))}}


def _render(script: dict) -> str:
    return "\n".join(f"[{lid}]" + (f" (formula {line['formula']})" if line.get("formula") else "")
                     + f" SPOKEN: {line.get('spoken', '')} | ON SCREEN: {line.get('on_screen', '')}"
                     + (f" | FACTS: {','.join(line.get('fact_ids') or [])}" if line.get("fact_ids") else "")
                     for lid, line in _lines(script))


def write_one(episode_id: str, cand: dict, lang: str, facts: list[dict], form: dict, brief: dict) -> dict:
    p = form["product"]
    b = budget(form, lang)
    rounds = int(common.rules().get("critic_rounds", 2))
    formulas = hook_lib.select_formulas(facts, int(form["variants"]["hooks"]), f"{cand['id']}_{lang}")
    if not formulas:
        hard_stop(PHASE, "config/ads_hooks.yaml", None,
                  "brak włączonych formuł hooków pasujących do faktów — włącz formuły w K4 · Biblioteka hooków")
    print(f"[{PHASE}] {cand['id']}_{lang} formuły hooków: {', '.join(f['id'] for f in formulas)}", flush=True)
    openers = hook_lib.generic_openers(lang) or hook_lib.generic_openers("en")
    feedback = ""
    history = []
    script: dict = {}
    for rnd in range(rounds + 1):
        prompt = WRITER_PROMPT.format(
            language=LANGUAGES.get(lang, lang), lang=lang, name=p["name"],
            brand=form["brand"].get("name") or "-", profile=common.render_profile(brief),
            website=form["brand"].get("website") or "-",
            angle=cand["angle"], audience=cand["audience"], promise=cand["promise"],
            rtb=cand["reason_to_believe"], tone=cand["tone"], ad_type=cand["ad_type"],
            facts=common.render_facts(facts),
            offer=" / ".join(x for x in (p["price"], p["offer"]) if x) or "-",
            claims="; ".join(p["claims_required"]) or "-",
            disclaimers="; ".join(p["disclaimers"]) or "-",
            forbidden=", ".join(p["forbidden_words"]) or "-",
            duration=form["market"]["duration_s"], hook_words=b["hook_words"],
            body_sentences=b["body_sentences"], sentence_words=b["sentence_words"],
            cta_words=b["cta_words"], feedback=feedback,
            hook_formulas=hook_lib.render_for_prompt(formulas, lang),
            generic=", ".join(f'"{o}"' for o in openers) or "-",
        )
        data, _raw = common.llm_or_dump(PHASE, episode_id, prompt, WRITER_SYSTEM, "K4")
        script = {"id": f"{cand['id']}_{lang}", "candidate_id": cand["id"], "lang": lang,
                  "status": "draft", "budget": b,
                  "hook_formulas": [{"id": f["id"], "name": f["name"], "category": f["category"]}
                                    for f in formulas],
                  **_normalise(data, formulas)}
        issues = [i for i in check_script(script, facts, form)]
        critic = common.call_json(PHASE, episode_id, CRITIC_PROMPT.format(
            language=LANGUAGES.get(lang, lang), promise=cand["promise"],
            facts=common.render_facts(facts), script=_render(script),
        ), CRITIC_SYSTEM, "K4_critic")
        for it in critic.get("issues") or []:
            if str(it.get("problem") or "").strip():
                issues.append({"level": "warn", "line_id": str(it.get("line_id") or ""),
                               "message": str(it["problem"]).strip(),
                               "fix": str(it.get("fix") or "").strip(), "by": "critic"})
        errors = [i for i in issues if i["level"] == "error"]
        history.append({"round": rnd + 1, "words": script.get("word_count"),
                        "errors": len(errors), "critic": sum(1 for i in issues if i["by"] == "critic")})
        print(f"[{PHASE}] {script['id']} runda {rnd + 1}: {script.get('word_count')} słów "
              f"(limit {b['words_max']}), błędów: {len(errors)}, uwag krytyka: "
              f"{history[-1]['critic']}", flush=True)
        if not issues or rnd == rounds:
            break
        feedback = ("\nREVISION REQUIRED — rewrite the whole script fixing these problems:\n"
                    + "\n".join(f"- [{i['line_id']}] {i['message']}"
                                + (f" (fix: {i['fix']})" if i.get("fix") else "") for i in issues))
    script["issues"] = issues
    script["critic_rounds"] = history
    script["generated_at"] = _now()
    return script


def run(episode_id: str) -> dict:
    brief = common.require_ready(episode_id, PHASE)
    form = read_form(episode_id)
    cands = read_artifact(episode_id, "candidates")
    approved = [c for c in cands.get("candidates") or [] if c.get("production_status") == "approved"]
    if not approved:
        hard_stop(PHASE, "candidates.json", None, "brak zatwierdzonych kandydatów — zatwierdź w K3")
    facts = cands.get("facts") or common.facts_with_ids(brief, confirmed_only=True)

    try:
        existing = read_artifact(episode_id, "scripts").get("scripts") or []
    except FileNotFoundError:
        existing = []
    keep = {s["id"]: s for s in existing if s.get("status") == "approved"}

    scripts = []
    for cand in approved:
        for lang in form["market"]["languages"]:
            sid = f"{cand['id']}_{lang}"
            if sid in keep:
                print(f"[{PHASE}] {sid} zatwierdzony — pomijam", flush=True)
                scripts.append(keep[sid])
                continue
            scripts.append(write_one(episode_id, cand, lang, facts, form, brief))

    result = {"generated_at": _now(),
              "model": common.llm.model_name("ads_llm", common.model_for(episode_id, "K4")),
              "facts": facts, "scripts": scripts}
    write_artifact(episode_id, "scripts", result)
    left = sum(1 for s in scripts for i in s.get("issues") or [] if i["level"] == "error")
    print(f"[{PHASE}] OK — skryptów: {len(scripts)}; błędów do poprawy: {left}. "
          f"Popraw i zatwierdź w UI, zanim ruszy K5.", flush=True)
    return result


def main() -> None:
    common.phase_main(PHASE, run, "K4 — skrypt (tryb Reklamy)")


if __name__ == "__main__":
    main()
