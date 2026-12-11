from __future__ import annotations

import argparse
import copy
import json
import sys
from pathlib import Path

from src.common.config import load_config
from src.common.errors import PipelineStopError, hard_stop
from src.reklamy import memory, store
from src.reklamy.llm_json import ask_json
from src.reklamy.k3_understand import PIPELINE, production_settings, video_sources

PHASE = "K4"

GEN_SYSTEM = PIPELINE + (
    "\n\nYour stage: propose concepts for this video ad. Rules:\n"
    "- Claims about the product (features, numbers, prices, results, origin) come ONLY from the FACTS "
    "list; every concept lists the ids of the facts it relies on. Never invent product facts.\n"
    "- The scenario, setting, characters, situations and the call to action are yours to invent.\n"
    "- You decide how many concepts to propose, how long the ad is and how many scenes it has.\n"
    "- The hook is what the viewer hears/reads in the first seconds. It is ONE short sentence of at most "
    "{hook_max} words, built on one of the HOOK PATTERNS (keep the pattern's psychological mechanism — "
    "a question, a teaser, a challenge — and fill it with this product, in the ad language). It must be "
    "understood instantly by someone who has never heard of the product and make them stay. Not a slogan, "
    "not poetry, not the opening of a story. Right shape: \"Did you know one spark is enough?\"\n"
    "- Use the client's video fragments where they help (by id); they appear in the ad as they are.\n"
    "- An actor may talk to camera (speech-to-video); other shots are generated images animated by WAN.\n"
    "- hook and cta are written in the AD LANGUAGE ({ad_lang}); every other text in {lang}.\n"
    "Respond with a JSON object only."
)

CRITIC_SYSTEM = PIPELINE + (
    "\n\nYour stage: you are the critic of ad concepts written by another model. Judge two things:\n"
    "1. CATCHINESS — does the hook stop a scrolling viewer in the first seconds and is it understood "
    "without any context; is it ONE short sentence of at most {hook_max} words built on one of the HOOK "
    "PATTERNS (if not — always a remark on 'hook' with a better hook in the suggestion); does the idea hold "
    "attention to the end; is the call to action clear and motivating.\n"
    "2. INFORMATION CONSISTENCY — does every claim about the product match the FACTS (nothing invented, "
    "exaggerated or merged into a new claim); are the cited facts and video fragments really used and "
    "fitting; does the concept contradict itself or the production settings.\n"
    "Be concrete: every remark points to one part of the concept and says what to change. Write in {lang}. "
    "Respond with a JSON object only."
)

CONCEPT_SCHEMA = """{{"title": "<short working title>",
  "hook": "<words heard/read in the first seconds, in {ad_lang}>",
  "hook_visual": "<what the viewer sees in the first seconds>",
  "idea": "<the idea of the ad>",
  "flow": "<how the ad runs, briefly, start to end>",
  "cast": "<who appears: actor talking to camera, voice-over, other characters>",
  "video": ["<ids of client video fragments used, or empty>"],
  "cta": "<call to action, in {ad_lang}>",
  "facts": ["<ids of FACTS the concept relies on>"],
  "why": "<why it will work>"}}"""

CONTEXT = """PRODUCTION SETTINGS:
{settings}

WHAT THE PRODUCT IS (verified by the client):
{summary}

FACTS (the only allowed claims about the product):
{facts}

ASSUMPTIONS (inferences, not facts — may guide targeting and tone, never claims):
{assumptions}

CLIENT VIDEO FRAGMENTS (id — description):
{videos}
{video_use}"""

GEN_PROMPT = CONTEXT + """

HOOK PATTERNS (examples of the kind of hooks wanted):
{hooks}
{existing}{guidelines}
Return JSON: {{"concepts": [""" + CONCEPT_SCHEMA + """]}}"""

REVISE_PROMPT = CONTEXT + """

HOOK PATTERNS (examples of the kind of hooks wanted):
{hooks}

CONCEPT TO REVISE:
{concept}

CHANGE ONLY WHAT THESE POINTS ASK (critic remarks chosen by the client and/or the client's guidelines):
{points}

Return the revised concept as JSON: """ + CONCEPT_SCHEMA

CRITIC_PROMPT = CONTEXT + """

HOOK PATTERNS (the hook must be built on one of them):
{hooks}

CONCEPT:
{concept}

Return JSON:
{{"catchiness": {{"score": 1, "comment": "<score 1-10 and why>"}},
  "consistency": {{"score": 1, "comment": "<score 1-10 and why>"}},
  "remarks": [{{"part": "<one of: {parts}>", "problem": "<what is wrong>", "suggestion": "<what to change>"}}]}}"""

PARTS = store.CONCEPT_FIELDS + store.CONCEPT_LISTS


def _context(episode_id: str) -> tuple[dict, dict]:
    result = store.read_understanding(episode_id)["result"] or {}
    facts = {f"F{i}": f for i, f in enumerate(result.get("facts") or [], 1)}
    videos = {v["id"]: v for v in video_sources(episode_id)}
    ad_lang = store.LANGUAGES.get(store.read_form(episode_id)["language"], "")
    if not ad_lang:
        hard_stop(PHASE, "język reklamy", None, "wybierz język reklamy w karcie 1")
    fields = {
        "settings": production_settings(episode_id),
        "summary": result.get("summary") or "(none)",
        "facts": "\n".join(f"{k}: {f['fact']}" for k, f in facts.items()) or "(no facts)",
        "assumptions": "\n".join(f"- {a['assumption']} ({a['basis']})" for a in result.get("assumptions") or []) or "(none)",
        "videos": "\n\n".join(f"[{k}]\n{v['text']}" for k, v in videos.items()) or "(none)",
        "video_use": f"\nHOW THE FRAGMENTS RELATE TO THE PRODUCT: {result['video_use']}\n" if result.get("video_use") else "",
        "hooks": "\n".join(f"- {h}" for h in store.read_hooks()) or "(none)",
        "ad_lang": ad_lang,
    }
    return fields, {"facts": facts, "video": videos}


def _concept_json(c: dict) -> str:
    return json.dumps({k: c.get(k) for k in PARTS}, ensure_ascii=False, indent=1)


def _key(episode_id: str, slot: str, temp_key: str) -> str:
    model = store.read_episode(episode_id)["models"].get(slot)
    if not model:
        what = "generatora (LLM)" if slot == "llm" else "krytyka"
        hard_stop(PHASE, f"model {what}", None, f"wybierz model {what} w karcie 4 (lista z ollama list)")
    cfg = load_config()
    runtime = copy.deepcopy(cfg["reklamy_llm"])
    runtime["model"] = model
    temp = (cfg.get("reklamy_concepts") or {}).get(temp_key)
    if temp is not None:
        runtime["options"]["temperature"] = temp
    name = f"_reklamy_{slot}_runtime"
    cfg[name] = runtime
    return name


def ask(key: str, system: str, prompt: str, log_dir: Path, name: str, episode_id: str | None = None) -> dict:
    opts = load_config()[key]["options"]
    need = (len(system) + len(prompt)) // 3 + int(opts.get("num_predict") or 0)
    if need > int(opts["num_ctx"]):
        hard_stop(PHASE, "reklamy_llm.options.num_ctx", opts["num_ctx"],
                  f"prompt nie mieści się w oknie modelu (~{need} tokenów z odpowiedzią) — zwiększ num_ctx")
    return ask_json(PHASE, key, system, prompt, log_dir, name, episode_id=episode_id)


def _clean_concept(raw: dict, allowed: dict) -> dict:
    c = {k: str(raw.get(k) or "").strip() for k in store.CONCEPT_FIELDS}
    problems = []
    for key in store.CONCEPT_LISTS:
        ids = [str(x).strip().strip("[]") for x in raw.get(key) or [] if str(x).strip()]
        good = [x for x in ids if x in allowed[key]]
        bad = [x for x in ids if x not in allowed[key]]
        if bad:
            what = "fakty" if key == "facts" else "fragmenty wideo"
            problems.append(f"{what} spoza listy usunięte przez kod: {', '.join(bad)}")
        c[key] = good
    c["problems"] = problems + hook_problems(c["hook"])
    return c


def hook_max() -> int:
    return int((load_config().get("reklamy_concepts") or {}).get("hook_max_words", 10))


def hook_problems(hook: str) -> list[str]:
    n = len(str(hook or "").split())
    return [f"hook ma {n} słów — maks. {hook_max()} (jedno krótkie zdanie na wzorze z listy hooków)"] if n > hook_max() else []


def _next_id(data: dict) -> str:
    used = [int(x["id"][1:]) for x in data["concepts"] if x["id"][1:].isdigit()]
    return f"c{(max(used) + 1) if used else 1:02d}"


def generate(episode_id: str, data: dict, mode: str, guidelines: str, log_dir: Path, log) -> list[str]:
    fields, allowed = _context(episode_id)
    key = _key(episode_id, "llm", "generator_temperature")
    lang = load_config()["reklamy_llm"].get("working_language", "Polish")
    existing = ""
    if mode == "more" and data["concepts"]:
        existing = ("\nCONCEPTS ALREADY PROPOSED (propose DIFFERENT ones — other ideas and hooks):\n"
                    + "\n".join(f"- {c['title']}: {c['hook']} — {c['idea']}" for c in data["concepts"]) + "\n")
    guide = f"\nCLIENT'S GUIDELINES FOR THESE CONCEPTS:\n{guidelines}\n" if guidelines else ""
    prompt = GEN_PROMPT.format(**fields, existing=existing, guidelines=guide)
    system = GEN_SYSTEM.format(lang=lang, ad_lang=fields["ad_lang"], hook_max=hook_max())
    log(f"generator {load_config()[key]['model']}: {'więcej koncepcji' if mode == 'more' else 'nowe koncepcje'}")
    out = ask(key, system, prompt, log_dir, f"generator_{store.now().replace(':', '')}", episode_id=episode_id)
    raw_list = [c for c in out.get("concepts") or [] if isinstance(c, dict)]
    if not raw_list:
        hard_stop(PHASE, "odpowiedź generatora", str(log_dir), "model nie zwrócił żadnej koncepcji")
    if mode == "new":
        data["concepts"], data["chosen"] = [], None
    ids = []
    for raw in raw_list:
        c = _clean_concept(raw, allowed)
        c.update({"id": _next_id(data), "version": 1, "created_at": store.now(), "review": None,
                  "guidelines": guidelines or ""})
        data["concepts"].append(c)
        ids.append(c["id"])
        for p in c["problems"]:
            log(f"  {c['id']}: {p}")
    log(f"koncepcje: {', '.join(ids)}")
    memory.log(episode_id, "k4", (f"Generator ({'więcej' if mode == 'more' else 'nowe'}"
                                  f"{', Twoje wytyczne: ' + guidelines if guidelines else ''}) zaproponował: ")
               + "; ".join(f"{c['id']} „{c['title']}” — hook: {c['hook']}" for c in data["concepts"] if c["id"] in ids))
    return ids


def revise(episode_id: str, data: dict, concept_id: str, remarks: list[int], guidelines: str, log_dir: Path, log) -> list[str]:
    fields, allowed = _context(episode_id)
    c = next(x for x in data["concepts"] if x["id"] == concept_id)
    review_remarks = (c.get("review") or {}).get("remarks") or []
    points = [f"- [{review_remarks[i]['part']}] {review_remarks[i]['problem']} -> {review_remarks[i]['suggestion']}"
              for i in remarks if 0 <= i < len(review_remarks)]
    if guidelines:
        points.append(f"- client's guidelines: {guidelines}")
    if not points:
        hard_stop(PHASE, "poprawka", concept_id, "zaznacz uwagi krytyka albo wpisz wytyczne")
    key = _key(episode_id, "llm", "generator_temperature")
    lang = load_config()["reklamy_llm"].get("working_language", "Polish")
    prompt = REVISE_PROMPT.format(**fields, concept=_concept_json(c), points="\n".join(points))
    log(f"generator {load_config()[key]['model']}: poprawka {concept_id} ({len(points)} punktów)")
    raw = ask(key, GEN_SYSTEM.format(lang=lang, ad_lang=fields["ad_lang"], hook_max=hook_max()), prompt, log_dir,
              f"poprawka_{concept_id}_v{c.get('version', 1)}", episode_id=episode_id)
    new = _clean_concept(raw.get("concept") if isinstance(raw.get("concept"), dict) else raw, allowed)
    for p in new["problems"]:
        log(f"  {concept_id}: {p}")
    c.update(new)
    c.update({"version": int(c.get("version") or 1) + 1, "revised_at": store.now(), "review": None,
              "last_revision": points})
    memory.log(episode_id, "k4", f"Poprawka koncepcji {concept_id} według punktów: " + " ".join(points)
               + f" -> nowy hook: {c.get('hook')}", "edit")
    if data["chosen"] == concept_id:
        store.clear_approvals_from(episode_id, "k4")
    return [concept_id]


def critique(episode_id: str, data: dict, ids: list[str], log_dir: Path, log) -> None:
    fields, _ = _context(episode_id)
    key = _key(episode_id, "critic", "critic_temperature")
    lang = load_config()["reklamy_llm"].get("working_language", "Polish")
    system = CRITIC_SYSTEM.format(lang=lang, hook_max=hook_max())
    for c in data["concepts"]:
        if c["id"] not in ids:
            continue
        log(f"krytyk {load_config()[key]['model']}: {c['id']} „{c['title']}”")
        prompt = CRITIC_PROMPT.format(**fields, concept=_concept_json(c), parts=", ".join(PARTS))
        raw = ask(key, system, prompt, log_dir, f"krytyk_{c['id']}_v{c.get('version', 1)}", episode_id=episode_id)

        def score(part):
            d = raw.get(part) if isinstance(raw.get(part), dict) else {}
            try:
                val = max(1, min(10, int(round(float(d.get("score"))))))
            except (TypeError, ValueError):
                val = None
            return {"score": val, "comment": str(d.get("comment") or "").strip()}

        remarks = [{"part": str(r.get("part") or "").strip(), "problem": str(r.get("problem") or "").strip(),
                    "suggestion": str(r.get("suggestion") or "").strip()}
                   for r in raw.get("remarks") or [] if isinstance(r, dict) and (r.get("problem") or r.get("suggestion"))]
        c["review"] = {"catchiness": score("catchiness"), "consistency": score("consistency"), "remarks": remarks,
                       "model": load_config()[key]["model"], "version": c.get("version", 1), "at": store.now()}
        log(f"  chwytliwość {c['review']['catchiness']['score']}, spójność {c['review']['consistency']['score']}, "
            f"uwag: {len(remarks)}")
        memory.log(episode_id, "k4", f"Krytyk o {c['id']} „{c.get('title')}”: chwytliwość "
                   f"{c['review']['catchiness']['score']}, spójność {c['review']['consistency']['score']}; "
                   + "; ".join(f"[{r['part']}] {r['problem']} -> {r['suggestion']}" for r in remarks), "critic")


def run(episode_id: str) -> int:
    ep = store.read_episode(episode_id)
    if not ep["approvals"].get("k3"):
        hard_stop(PHASE, "karta 3", None, "najpierw zatwierdź kartę 3 (Zrozumienie)")
    data = store.read_concepts(episode_id)
    req = data.get("request") or {}
    mode = req.get("mode")
    if mode not in ("new", "more", "revise", "critic"):
        hard_stop(PHASE, "zlecenie", mode, "brak zlecenia — uruchom z karty 4")
    k3_rev = ep["revisions"].get("k3")
    if mode != "new" and data["concepts"] and data.get("k3_rev") != k3_rev:
        hard_stop(PHASE, "karta 3", None, "zrozumienie zmieniło się — wygeneruj koncepcje od nowa")
    log_dir = store.episode_dir(episode_id) / "concepts"
    log = lambda msg: print(msg, flush=True)
    for slot, temp in (("llm", "generator_temperature"), ("critic", "critic_temperature")):
        rt = load_config()[_key(episode_id, slot, temp)]
        log(f"{'generator' if slot == 'llm' else 'krytyk'} {rt['model']} — wysyłane do Ollamy: "
            f"num_ctx {rt['options']['num_ctx']}, num_predict {rt['options'].get('num_predict')}, "
            f"temperature {rt['options'].get('temperature')}, timeout {rt['request_timeout_s']} s")
    guidelines = str(req.get("guidelines") or "").strip()

    if mode in ("new", "more"):
        ids = generate(episode_id, data, mode, guidelines, log_dir, log)
        data["k3_rev"] = k3_rev
    elif mode == "revise":
        ids = revise(episode_id, data, req.get("concept"), [int(i) for i in req.get("remarks") or []],
                     guidelines, log_dir, log)
    else:
        ids = [c["id"] for c in data["concepts"] if not c.get("review") or c["review"].get("stale")]
        if not ids:
            log("wszystkie koncepcje mają aktualną ocenę")
    data["request"] = None
    store.write_concepts(episode_id, data)
    critique(episode_id, data, ids, log_dir, log)
    store.write_concepts(episode_id, data)
    if mode == "new":
        store.clear_approvals_from(episode_id, "k4")
    log(f"[{PHASE}] OK")
    return 0


def main() -> None:
    ap = argparse.ArgumentParser(description="Reklamy — karta 4: Koncepcje")
    ap.add_argument("episode_id")
    args = ap.parse_args()
    try:
        sys.exit(run(args.episode_id))
    except PipelineStopError as exc:
        print(str(exc), flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
