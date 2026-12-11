from __future__ import annotations

import argparse
import copy
import json
import sys
from pathlib import Path

from src.common.config import load_config
from src.common.errors import PipelineStopError, hard_stop
from src.reklamy import memory, store
from src.reklamy.k3_understand import PIPELINE
from src.reklamy.k4_concepts import _concept_json, _context
from src.reklamy.llm_json import ask_json
from src.rolki_wan_audio.w6_s2v import CHUNK_FRAMES, FPS, MAX_CHUNKS

PHASE = "K5"
KINDS = ("client_video", "i2v", "s2v")
S2V_MAX_S = CHUNK_FRAMES * MAX_CHUNKS / FPS


def limits() -> dict:
    cfg = load_config()
    seg = float((cfg.get("reels_motion") or {}).get("segment_max_s", 5.0))
    n = int((cfg.get("reklamy_scripts") or {}).get("i2v_max_segments", 2))
    return {"wps": float((cfg.get("reklamy_scripts") or {}).get("words_per_second", 2.4)),
            "s2v_max_s": round(S2V_MAX_S, 1), "i2v_segment_s": seg, "i2v_max_s": seg * n, "i2v_max_segments": n}


GEN_SYSTEM = PIPELINE + (
    "\n\nYour stage: write the script of the ad from the concept the client chose. Rules:\n"
    "- Claims about the product come ONLY from the FACTS list. Never invent product facts.\n"
    "- Follow the chosen concept: its hook opens the ad, its call to action closes it.\n"
    "- You decide how many script versions to write, how many scenes and how long the ad is; "
    "the versions must really differ (structure, rhythm, scenes), not only wording.\n"
    "- Scene kinds and what the tools can do:\n"
    "  client_video: one of the client's video fragments, ALWAYS used whole, original sound muted; "
    "its length is the fragment length. The voice-over may run over it.\n"
    "  i2v: a generated still image animated by WAN 2.2. One continuous shot, one visual action. WAN makes "
    "{seg:g} s pieces joined inside a scene; up to {i2v_max:g} s per scene works well, longer drifts.\n"
    "  s2v: a character talks to camera (lip-sync generated from the voice). One speaker, one line, "
    "at most {s2v:g} s of speech (hard limit of the tool). No voice-over over it.\n"
    "- The voice-over speaks about {wps:g} words per second: the narration of a scene must fit its "
    "duration. Scene length follows the narration, as in the client's other pipelines.\n"
    "- Frames are generated WITHOUT any text; all on-screen text (slogans, hook, CTA, web address) "
    "is added in the montage.\n"
    "- Characters: you decide who appears. {actor}\n"
    "- narration, speech and slogan are written in the AD LANGUAGE ({ad_lang}); all descriptions "
    "(visual, action, characters, music) in {lang}.\n"
    "Respond with a JSON object only."
)

CRITIC_SYSTEM = PIPELINE + (
    "\n\nYour stage: you are the critic of ad scripts written by another model. Judge two things:\n"
    "1. CATCHINESS — does the opening deliver the hook in the first seconds and make the viewer stay; "
    "is the rhythm engaging to the end; does the call to action land.\n"
    "2. CONSISTENCY — does the script follow the chosen concept; does every claim about the product "
    "match the FACTS; does each scene fit the tools (scene kind, one action per i2v shot, speech length "
    "for s2v, narration fitting the scene duration at the given speaking pace); are characters and "
    "scenes coherent.\n"
    "Be concrete: every remark points to one part (a scene id, 'characters', 'music' or 'title') and "
    "says what to change. Write in {lang}. Respond with a JSON object only."
)

SCRIPT_SCHEMA = """{{"title": "<working title>",
  "music": "<mood and style of the background music>",
  "characters": [{{"id": "p1", "name": "<name>", "description": "<look, age, clothing, manner>",
    "role": "<role in the ad>", "is_reference_actor": false}}],
  "scenes": [{{"id": "sc01", "kind": "client_video | i2v | s2v",
    "video": "<fragment id — only for client_video>",
    "duration_s": 0.0,
    "visual": "<what is seen in the frame>",
    "action": "<what happens / moves>",
    "characters": ["<character ids in the scene>"],
    "narration": "<voice-over, {ad_lang}, or empty>",
    "speaker": "<character id — only for s2v>",
    "speech": "<line said to camera, {ad_lang} — only for s2v>",
    "slogan": "<short on-screen text, {ad_lang}, or empty>"}}]}}"""

TOOLS = """TOOL LIMITS: voice-over ~{wps:g} words/s; s2v max {s2v:g} s of speech; i2v pieces {seg:g} s, up to {i2v_max:g} s per scene;
client_video = whole fragment, muted (lengths are given with the fragments)."""

GEN_PROMPT = """{context}

CHOSEN CONCEPT:
{concept}

{tools}
{existing}{guidelines}
Return JSON: {{"scripts": [""" + SCRIPT_SCHEMA + """]}}"""

REVISE_PROMPT = """{context}

CHOSEN CONCEPT:
{concept}

{tools}

SCRIPT TO REVISE:
{script}

CHANGE ONLY WHAT THESE POINTS ASK (critic remarks chosen by the client and/or the client's guidelines):
{points}

Return the revised script as JSON: """ + SCRIPT_SCHEMA

CRITIC_PROMPT = """{context}

CHOSEN CONCEPT:
{concept}

{tools}

SCRIPT:
{script}

PROBLEMS THE CODE ALREADY FOUND (tool limits):
{problems}

Return JSON:
{{"catchiness": {{"score": 1, "comment": "<score 1-10 and why>"}},
  "consistency": {{"score": 1, "comment": "<score 1-10 and why>"}},
  "remarks": [{{"part": "<scene id, characters, music or title>", "problem": "<what is wrong>", "suggestion": "<what to change>"}}]}}"""


def _chosen_concept(episode_id: str) -> dict:
    data = store.read_concepts(episode_id)
    c = next((x for x in data["concepts"] if x["id"] == data["chosen"]), None)
    if c is None:
        hard_stop(PHASE, "karta 4", None, "brak wybranej koncepcji")
    return c


def _fields(episode_id: str) -> dict:
    f, _ = _context(episode_id)
    lim = limits()
    frags = store.fragment_index(episode_id)
    context = ("PRODUCTION SETTINGS:\n{settings}\n\nWHAT THE PRODUCT IS (verified by the client):\n{summary}\n\n"
               "FACTS (the only allowed claims about the product):\n{facts}\n\n"
               "ASSUMPTIONS (inferences, not facts):\n{assumptions}\n\n"
               "CLIENT VIDEO FRAGMENTS (id — description):\n{videos}\n{video_use}").format(**f)
    lengths = "\n".join(f"{k}: {v['duration']:.1f} s" for k, v in frags.items())
    if lengths:
        context += f"\nFRAGMENT LENGTHS (used whole):\n{lengths}\n"
    tools = TOOLS.format(wps=lim["wps"], s2v=lim["s2v_max_s"], seg=lim["i2v_segment_s"], i2v_max=lim["i2v_max_s"])
    return {"context": context, "tools": tools, "ad_lang": f["ad_lang"],
            "concept": _concept_json(_chosen_concept(episode_id))}


def _has_actor_photo(episode_id: str) -> bool:
    a = store.read_form(episode_id)["actor_photo"]
    return bool(a and a.get("use"))


def _key(episode_id: str, slot: str, temp_key: str) -> str:
    model = store.read_episode(episode_id)["models"].get(slot)
    if not model:
        what = "generatora (LLM)" if slot == "llm" else "krytyka"
        hard_stop(PHASE, f"model {what}", None, f"wybierz model {what} (lista z ollama list)")
    cfg = load_config()
    runtime = copy.deepcopy(cfg["reklamy_llm"])
    runtime["model"] = model
    temp = (cfg.get("reklamy_scripts") or {}).get(temp_key)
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


def _words(text: str) -> int:
    return len(str(text or "").split())


def normalize_script(episode_id: str, raw: dict) -> dict:
    lim = limits()
    frags = store.fragment_index(episode_id)
    actor_photo = _has_actor_photo(episode_id)
    problems: list[dict] = []

    def problem(level, text):
        problems.append({"level": level, "text": text})

    chars, seen = [], set()
    for i, c in enumerate(raw.get("characters") or [], 1):
        if not isinstance(c, dict):
            continue
        cid = str(c.get("id") or f"p{i}").strip()
        if cid in seen:
            cid = f"p{i}"
        seen.add(cid)
        chars.append({"id": cid, "name": str(c.get("name") or "").strip(),
                      "description": str(c.get("description") or "").strip(),
                      "role": str(c.get("role") or "").strip(),
                      "is_reference_actor": bool(c.get("is_reference_actor"))})
    refs = [c["id"] for c in chars if c["is_reference_actor"]]
    if refs and not actor_photo:
        problem("warning", f"postać {', '.join(refs)} oznaczona jako aktor ze zdjęcia, ale w karcie 1 nie ma zdjęcia "
                           f"aktora zaznaczonego jako źródło — oznaczenie usunięte")
        for c in chars:
            c["is_reference_actor"] = False
    elif len(refs) > 1:
        problem("error", f"zdjęcie aktora jest jedno, a oznaczono kilka postaci: {', '.join(refs)}")
    char_ids = {c["id"] for c in chars}

    scenes = []
    for i, sc in enumerate(raw.get("scenes") or [], 1):
        if not isinstance(sc, dict):
            continue
        s = {"id": f"sc{i:02d}", "kind": str(sc.get("kind") or "").strip()}
        for k in ("video", "visual", "action", "narration", "speaker", "speech", "slogan"):
            s[k] = str(sc.get(k) or "").strip()
        s["characters"] = [str(x).strip() for x in sc.get("characters") or [] if str(x).strip()]
        try:
            s["duration_s"] = round(float(sc.get("duration_s") or 0), 2)
        except (TypeError, ValueError):
            s["duration_s"] = 0.0
        tag = s["id"]
        narr_s = round(_words(s["narration"]) / lim["wps"], 1)
        if s["kind"] not in KINDS:
            problem("error", f"{tag}: nieznany rodzaj sceny „{s['kind']}” (client_video / i2v / s2v)")
        elif s["kind"] == "client_video":
            if s["video"] not in frags:
                problem("error", f"{tag}: fragment „{s['video']}” nie istnieje w karcie 2")
            else:
                s["duration_s"] = frags[s["video"]]["duration"]
            s["speaker"], s["speech"] = "", ""
        elif s["kind"] == "i2v":
            s["video"], s["speaker"], s["speech"] = "", "", ""
            if s["duration_s"] <= 0:
                s["duration_s"] = narr_s
            if s["duration_s"] <= 0:
                problem("error", f"{tag}: scena I2V bez czasu i bez narracji")
            elif s["duration_s"] > lim["i2v_max_s"]:
                problem("warning", f"{tag}: {s['duration_s']:g} s — więcej niż {lim['i2v_max_s']:g} s "
                                   f"({lim['i2v_max_segments']} odcinki WAN), obraz może się rozjechać")
        elif s["kind"] == "s2v":
            s["video"] = ""
            if not s["speech"]:
                problem("error", f"{tag}: scena S2V bez kwestii aktora")
            speech_s = round(_words(s["speech"]) / lim["wps"], 1)
            s["duration_s"] = speech_s
            if speech_s > lim["s2v_max_s"]:
                problem("error", f"{tag}: kwestia ~{speech_s:g} s — S2V maks. {lim['s2v_max_s']:g} s (skróć albo podziel)")
            if s["speaker"] not in char_ids:
                problem("warning", f"{tag}: mówca „{s['speaker']}” nie ma na liście postaci")
            if s["narration"]:
                problem("warning", f"{tag}: lektor nad sceną S2V — aktor mówi, lektor powinien milczeć")
        if s["kind"] in ("client_video", "i2v") and s["duration_s"] > 0 and narr_s > s["duration_s"] + 0.3:
            problem("warning", f"{tag}: lektor ~{narr_s:g} s, a scena {s['duration_s']:g} s")
        unknown = [x for x in s["characters"] if x not in char_ids]
        if unknown:
            problem("warning", f"{tag}: postacie spoza listy: {', '.join(unknown)}")
        scenes.append(s)
    if not scenes:
        problem("error", "scenariusz nie ma scen")
    return {"title": str(raw.get("title") or "").strip(), "music": str(raw.get("music") or "").strip(),
            "characters": chars, "scenes": scenes, "problems": problems,
            "total_s": round(sum(s["duration_s"] for s in scenes), 1)}


def _script_json(s: dict) -> str:
    return json.dumps({k: s.get(k) for k in ("title", "music", "characters", "scenes")}, ensure_ascii=False, indent=1)


def _next_id(data: dict) -> str:
    used = [int(x["id"][1:]) for x in data["scripts"] if x["id"][1:].isdigit()]
    return f"s{(max(used) + 1) if used else 1:02d}"


def edit_script(episode_id: str, script_id: str, raw: dict) -> dict:
    data = store.read_scripts(episode_id)
    s = next((x for x in data["scripts"] if x["id"] == script_id), None)
    if s is None:
        raise FileNotFoundError(script_id)
    s.update(normalize_script(episode_id, raw))
    s["version"] = int(s.get("version") or 1) + 1
    s["edited_at"] = store.now()
    if s.get("review"):
        s["review"]["stale"] = True
    store.write_scripts(episode_id, data)
    memory.log(episode_id, "k5", f"Ręcznie poprawiłeś scenariusz {script_id} „{s.get('title')}” — sceny: "
               + "; ".join(f"{x['id']} [{x['kind']}] {x.get('narration') or x.get('speech') or ''}" for x in s["scenes"]),
               "edit")
    if data["chosen"] == script_id:
        store.clear_approvals_from(episode_id, "k5")
    return s


def _systems(episode_id: str, f: dict) -> tuple[str, str]:
    lang = load_config()["reklamy_llm"].get("working_language", "Polish")
    lim = limits()
    actor = ("The client gave ONE actor photo: mark at most one character with is_reference_actor=true to use that "
             "face; any other character is generated from scratch."
             if _has_actor_photo(episode_id) else
             "The client gave no actor photo: every character is generated from scratch (is_reference_actor=false).")
    gen = GEN_SYSTEM.format(seg=lim["i2v_segment_s"], i2v_max=lim["i2v_max_s"], s2v=lim["s2v_max_s"], wps=lim["wps"],
                            actor=actor, ad_lang=f["ad_lang"], lang=lang)
    return gen, CRITIC_SYSTEM.format(lang=lang)


def generate(episode_id: str, data: dict, mode: str, guidelines: str, log_dir: Path, log) -> list[str]:
    f = _fields(episode_id)
    gen_system, _ = _systems(episode_id, f)
    key = _key(episode_id, "llm", "generator_temperature")
    existing = ""
    if mode == "more" and data["scripts"]:
        existing = ("\nSCRIPT VERSIONS ALREADY WRITTEN (write DIFFERENT ones):\n"
                    + "\n".join(f"- {s['title']}: " + " / ".join(f"{x['kind']}" for x in s["scenes"])
                                for s in data["scripts"]) + "\n")
    guide = f"\nCLIENT'S GUIDELINES FOR THESE SCRIPTS:\n{guidelines}\n" if guidelines else ""
    prompt = GEN_PROMPT.format(**f, existing=existing, guidelines=guide)
    log(f"generator {load_config()[key]['model']}: {'więcej wersji' if mode == 'more' else 'nowe wersje'} scenariusza")
    out = ask(key, gen_system, prompt, log_dir, f"generator_{store.now().replace(':', '')}", episode_id=episode_id)
    raw_list = [s for s in out.get("scripts") or [] if isinstance(s, dict)]
    if not raw_list:
        hard_stop(PHASE, "odpowiedź generatora", str(log_dir), "model nie zwrócił żadnego scenariusza")
    if mode == "new":
        data["scripts"], data["chosen"] = [], None
    concept = _chosen_concept(episode_id)
    ids = []
    for raw in raw_list:
        s = normalize_script(episode_id, raw)
        s.update({"id": _next_id(data), "version": 1, "created_at": store.now(), "review": None,
                  "concept": concept["id"], "concept_version": concept.get("version"), "guidelines": guidelines or ""})
        data["scripts"].append(s)
        ids.append(s["id"])
        log(f"  {s['id']} „{s['title']}”: {len(s['scenes'])} scen, ~{s['total_s']} s, problemów {len(s['problems'])}")
    memory.log(episode_id, "k5", (f"Generator ({'więcej wersji' if mode == 'more' else 'nowe wersje'}"
                                  f"{', Twoje wytyczne: ' + guidelines if guidelines else ''}) napisał: ")
               + "; ".join(f"{x['id']} „{x['title']}” ({len(x['scenes'])} scen, ~{x['total_s']} s)"
                           for x in data["scripts"] if x["id"] in ids))
    return ids


def revise(episode_id: str, data: dict, script_id: str, remarks: list[int], guidelines: str, log_dir: Path, log) -> list[str]:
    f = _fields(episode_id)
    gen_system, _ = _systems(episode_id, f)
    s = next(x for x in data["scripts"] if x["id"] == script_id)
    rr = (s.get("review") or {}).get("remarks") or []
    points = [f"- [{rr[i]['part']}] {rr[i]['problem']} -> {rr[i]['suggestion']}" for i in remarks if 0 <= i < len(rr)]
    if guidelines:
        points.append(f"- client's guidelines: {guidelines}")
    if not points:
        hard_stop(PHASE, "poprawka", script_id, "zaznacz uwagi krytyka albo wpisz wytyczne")
    key = _key(episode_id, "llm", "generator_temperature")
    prompt = REVISE_PROMPT.format(**f, script=_script_json(s), points="\n".join(points))
    log(f"generator {load_config()[key]['model']}: poprawka {script_id} ({len(points)} punktów)")
    raw = ask(key, gen_system, prompt, log_dir, f"poprawka_{script_id}_v{s.get('version', 1)}", episode_id=episode_id)
    raw = raw.get("script") if isinstance(raw.get("script"), dict) else raw
    s.update(normalize_script(episode_id, raw))
    s.update({"version": int(s.get("version") or 1) + 1, "revised_at": store.now(), "review": None,
              "last_revision": points})
    log(f"  {script_id}: {len(s['scenes'])} scen, ~{s['total_s']} s, problemów {len(s['problems'])}")
    memory.log(episode_id, "k5", f"Poprawka scenariusza {script_id} według punktów: " + " ".join(points), "edit")
    if data["chosen"] == script_id:
        store.clear_approvals_from(episode_id, "k5")
    return [script_id]


def critique(episode_id: str, data: dict, ids: list[str], log_dir: Path, log) -> None:
    f = _fields(episode_id)
    _, critic_system = _systems(episode_id, f)
    key = _key(episode_id, "critic", "critic_temperature")
    for s in data["scripts"]:
        if s["id"] not in ids:
            continue
        log(f"krytyk {load_config()[key]['model']}: {s['id']} „{s['title']}”")
        probs = "\n".join(f"- {p['text']}" for p in s.get("problems") or []) or "(none)"
        raw = ask(key, critic_system, CRITIC_PROMPT.format(**f, script=_script_json(s), problems=probs), log_dir,
                  f"krytyk_{s['id']}_v{s.get('version', 1)}", episode_id=episode_id)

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
        s["review"] = {"catchiness": score("catchiness"), "consistency": score("consistency"), "remarks": remarks,
                       "model": load_config()[key]["model"], "version": s.get("version", 1), "at": store.now()}
        log(f"  chwytliwość {s['review']['catchiness']['score']}, spójność {s['review']['consistency']['score']}, "
            f"uwag: {len(remarks)}")
        memory.log(episode_id, "k5", f"Krytyk o {s['id']} „{s.get('title')}”: chwytliwość "
                   f"{s['review']['catchiness']['score']}, spójność {s['review']['consistency']['score']}; "
                   + "; ".join(f"[{r['part']}] {r['problem']} -> {r['suggestion']}" for r in remarks), "critic")


def run(episode_id: str) -> int:
    ep = store.read_episode(episode_id)
    if not ep["approvals"].get("k4"):
        hard_stop(PHASE, "karta 4", None, "najpierw zatwierdź kartę 4 (Koncepcje)")
    data = store.read_scripts(episode_id)
    req = data.get("request") or {}
    mode = req.get("mode")
    if mode not in ("new", "more", "revise", "critic"):
        hard_stop(PHASE, "zlecenie", mode, "brak zlecenia — uruchom z karty 5")
    k4_rev = ep["revisions"].get("k4")
    if mode != "new" and data["scripts"] and data.get("k4_rev") != k4_rev:
        hard_stop(PHASE, "karta 4", None, "koncepcja zmieniła się — wygeneruj scenariusz od nowa")
    log_dir = store.episode_dir(episode_id) / "scripts"
    log = lambda msg: print(msg, flush=True)
    for slot, temp in (("llm", "generator_temperature"), ("critic", "critic_temperature")):
        rt = load_config()[_key(episode_id, slot, temp)]
        log(f"{'generator' if slot == 'llm' else 'krytyk'} {rt['model']} — wysyłane do Ollamy: "
            f"num_ctx {rt['options']['num_ctx']}, num_predict {rt['options'].get('num_predict')}, "
            f"temperature {rt['options'].get('temperature')}, timeout {rt['request_timeout_s']} s")
    guidelines = str(req.get("guidelines") or "").strip()

    if mode in ("new", "more"):
        ids = generate(episode_id, data, mode, guidelines, log_dir, log)
        data["k4_rev"] = k4_rev
    elif mode == "revise":
        ids = revise(episode_id, data, req.get("script"), [int(i) for i in req.get("remarks") or []],
                     guidelines, log_dir, log)
    else:
        ids = [s["id"] for s in data["scripts"] if not s.get("review") or s["review"].get("stale")]
        if not ids:
            log("wszystkie wersje mają aktualną ocenę")
    data["request"] = None
    store.write_scripts(episode_id, data)
    critique(episode_id, data, ids, log_dir, log)
    store.write_scripts(episode_id, data)
    if mode == "new":
        store.clear_approvals_from(episode_id, "k5")
    log(f"[{PHASE}] OK")
    return 0


def main() -> None:
    ap = argparse.ArgumentParser(description="Reklamy — karta 5: Scenariusz")
    ap.add_argument("episode_id")
    args = ap.parse_args()
    try:
        sys.exit(run(args.episode_id))
    except PipelineStopError as exc:
        print(str(exc), flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
