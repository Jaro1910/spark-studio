from __future__ import annotations

import argparse
import json
import sys

from src.common import strata
from src.common.config import load_config
from src.common.errors import PipelineStopError, hard_stop
from src.film import store
from src.film.llm import ask_json

PHASE = "M1"


def log(msg: str) -> None:
    print(msg, flush=True)


def split_text(text: str, max_chars: int) -> list[str]:
    if len(text) <= max_chars:
        return [text]
    n = -(-len(text) // max_chars)
    target = len(text) / n
    parts, buf = [], ""
    for para in text.split("\n"):
        if buf and len(buf) + len(para) + 1 > target and len(parts) < n - 1:
            parts.append(buf.strip())
            buf = ""
        buf += para + "\n"
    if buf.strip():
        parts.append(buf.strip())
    return parts


def build_units(episode_id: str, ep: dict) -> list[dict]:
    max_chars = int(load_config()["film_analysis"]["max_source_chars"])
    d = store.episode_dir(episode_id) / "sources" / "units"
    d.mkdir(parents=True, exist_ok=True)
    units = []
    for s in ep["sources"]:
        if s["kind"] != "story" or not s["use"]:
            continue
        parts = split_text(store.source_text(episode_id, s["id"]), max_chars)
        for i, part in enumerate(parts, 1):
            uid = f"u{len(units) + 1:03d}"
            (d / f"{uid}.txt").write_text(part, encoding="utf-8")
            units.append({"id": uid, "source": s["id"], "name": s["name"] + (f" ({i}/{len(parts)})" if len(parts) > 1 else ""),
                          "chars": len(part)})
    if not units:
        hard_stop(PHASE, "pliki źródłowe", None, "żaden plik fabuły nie jest zaznaczony (karta Scenariusz)")
    return units


def unit_text(episode_id: str, uid: str) -> str:
    return (store.episode_dir(episode_id) / "sources" / "units" / f"{uid}.txt").read_text(encoding="utf-8")


DIGEST_SYSTEM = """You are a film development analyst preparing a feature film adaptation of a literary text.
You read one part of the source at a time. Be faithful to the text: never invent events, people or traits.
Answer with one JSON object only, no commentary."""


def digest_prompt(lang: str, name: str, text: str) -> str:
    return f"""SOURCE PART "{name}" (language of the text: {lang}):
<<<
{text}
>>>

Return JSON:
{{
  "synopsis": "what happens in this part, in order, 150-250 words, written in {lang}",
  "characters": [
    {{
      "name": "the name used in the text for this individual person (or creature / deity that appears as a figure)",
      "aliases": ["other names or spellings used for the same person"],
      "importance": "main | supporting | minor  (within this part)",
      "appearance": "everything the text says about how this person looks: age, build, face, hair, clothing, marks. Write in {lang}. Empty string if nothing is said.",
      "voice": "what the text says about how this person speaks or sounds. Empty string if nothing.",
      "speaks": true
    }}
  ],
  "setting": "place, season, era and look of the world in this part (buildings, clothing, landscape), 1-3 sentences in {lang}"
}}
Rules: list only individual persons who act or speak in this part; crowds and unnamed extras are not characters."""


def check_digest(d: dict) -> str | None:
    if not isinstance(d.get("synopsis"), str) or len(d["synopsis"]) < 80:
        return '"synopsis" is missing or too short'
    if not isinstance(d.get("characters"), list):
        return '"characters" must be a list'
    for c in d["characters"]:
        if not isinstance(c, dict) or not str(c.get("name") or "").strip():
            return "every character needs a name"
    return None


CAST_SYSTEM = """You are the casting director and production designer of a feature film adapted from a literary text.
From notes collected across the whole text you build ONE consistent cast list: every individual person once.
Stay faithful to the notes and character sheets; where they say nothing, choose plausible details that fit the
world of the story and keep them fixed. Answer with one JSON object only."""


def cast_prompt(lang: str, title: str, settings_text: str, mentions: str, cards: str, design: str = "",
                speakers: str = "") -> str:
    cards_block = f"\nCHARACTER SHEETS WRITTEN BY THE AUTHOR (authoritative):\n<<<\n{cards}\n>>>\n" if cards else ""
    design_block = (f"\nPRODUCTION DESIGN DOCUMENT WRITTEN BY THE AUTHOR (authoritative for the look of the film):\n<<<\n{design}\n>>>\n"
                    if design else "")
    speakers_block = (f"\nSPEAKING ROLES OF THE SCREENPLAY (name as written in the screenplay | number of lines). EVERY one of them "
                      f"must be in the cast: as \"name\" or inside \"aliases\", spelled exactly as here:\n{speakers}\n" if speakers else "")
    design_field = (',\n    "design": "ENGLISH digest of the production design document for the people who write image prompts: '
                    'palette, light and textures of every world / group of locations, recurring visual motifs and rules; 150-300 words"'
                    if design else "")
    return f"""FILM: "{title}"

WORLD NOTES FROM THE TEXT:
{settings_text}
{cards_block}{design_block}{speakers_block}
CHARACTER MENTIONS COLLECTED FROM ALL PARTS (name | parts where the person appears | notes):
{mentions}

Return JSON:
{{
  "world": {{
    "setting": "era, place, culture, season cycle and the look of people, clothing, buildings and landscape, 3-5 sentences in {lang}",
    "look": "the same as one English sentence usable inside image prompts (era, culture, materials, palette)"{design_field}
  }},
  "characters": [
    {{
      "name": "canonical name",
      "aliases": ["all other names and spellings from the mentions that mean this person"],
      "role": "main | supporting | minor  (in the whole film)",
      "gender": "male | female | other",
      "age": "age in years or a short description",
      "description": "visual description in {lang}: age, build, face, eyes, hair, beard, clothing, distinguishing marks; 2-4 sentences",
      "portrait_prompt": "ENGLISH image prompt for a reference portrait of this person: age, gender, build, face shape, eyes, hair, facial hair, skin, exact period clothing and materials, distinguishing marks. Describe only what is visible. 40-80 words.",
      "voice_description": "ENGLISH description of the voice for a text-to-speech model, in the form 'a/an <age> <man|woman|boy|girl>, <timbre>, <manner>, <pace>', e.g. 'an elderly man, deep weathered hoarse voice, speaks slowly and gravely'"
    }}
  ]
}}
Rules: merge spellings and nicknames of the same person into one entry; keep every person who has a name or acts as
an individual; do not list crowds."""


def cast_checker(speakers: list[str]):
    def check(d: dict) -> str | None:
        if not isinstance(d.get("characters"), list) or not d["characters"]:
            return '"characters" must be a non-empty list'
        for c in d["characters"]:
            for k in ("name", "description", "portrait_prompt", "voice_description"):
                if not isinstance(c, dict) or not str(c.get(k) or "").strip():
                    return f'every character needs a non-empty "{k}"'
        if not isinstance(d.get("world"), dict) or not str(d["world"].get("look") or "").strip():
            return '"world.look" is missing'
        known = {store._plain(str(n)) for c in d["characters"] for n in [c["name"], *(c.get("aliases") or [])]}
        missing = [n for n in speakers if store._plain(n) not in known]
        if missing:
            return ("these speaking roles of the screenplay are missing from the cast (add each as a character, or put the exact "
                    f"spelling into the \"aliases\" of the character it belongs to): {', '.join(missing)}")
        return None
    return check


def collect_mentions(analysis: dict, budget_chars: int) -> str:
    groups: dict[str, dict] = {}
    for u in analysis["units"]:
        for c in (analysis["digests"].get(u["id"]) or {}).get("characters") or []:
            names = [str(c.get("name") or "").strip()] + [str(a).strip() for a in c.get("aliases") or []]
            keys = [store._plain(n) for n in names if n]
            g = next((groups[k] for k in keys if k in groups), None)
            if g is None:
                g = {"names": [], "units": [], "notes": []}
            for n in names:
                if n and n not in g["names"]:
                    g["names"].append(n)
            for k in keys:
                groups[k] = g
            g["units"].append(u["id"])
            for note in (c.get("appearance"), c.get("voice")):
                note = str(note or "").strip()
                if note and note not in g["notes"]:
                    g["notes"].append(note)
    unique = []
    for g in groups.values():
        if g not in unique:
            unique.append(g)
    unique.sort(key=lambda g: -len(g["units"]))
    per = max(150, budget_chars // max(1, len(unique)) - 80)
    return "\n".join(f"- {' / '.join(g['names'])} | parts: {len(set(g['units']))} | {' '.join(g['notes'])[:per]}"
                     for g in unique)


def build_cast(episode_id: str, ep: dict, analysis: dict, log_dir, design: str = "",
               speakers: dict[str, int] | None = None) -> None:
    lang = store.LANGUAGES[ep["settings"]["language"]]
    opts = load_config()["film_llm"]["options"]
    budget = (int(opts["num_ctx"]) - int(opts["num_predict"])) * 3 - 6000
    design = design[:int(budget * 0.3)]
    speakers_text = "\n".join(f"- {n} | {k}" for n, k in (speakers or {}).items())
    budget -= len(design) + len(speakers_text)
    cards_src = [s for s in ep["sources"] if s["kind"] == "characters" and s["use"]]
    per_card = min(8000, int(budget * 0.45) // max(1, len(cards_src)))
    cards = "\n\n".join(f"[{s['name']}]\n{store.source_text(episode_id, s['id'])[:per_card]}" for s in cards_src)
    settings = [str((analysis["digests"].get(u["id"]) or {}).get("setting") or "").strip() for u in analysis["units"]]
    settings_text = "\n".join(f"- {s}" for s in dict.fromkeys(s for s in settings if s))[:int(budget * 0.15)]
    mentions = collect_mentions(analysis, budget - len(cards) - len(settings_text))
    log(f"[{PHASE}] obsada: {mentions.count(chr(10)) + 1} postaci z tekstu, kart postaci: {len(cards_src)}")
    data = ask_json(PHASE, CAST_SYSTEM, cast_prompt(lang, ep["title"], settings_text, mentions, cards, design, speakers_text),
                    log_dir, "cast", cast_checker(list(speakers or {})))
    old = {c["id"]: c for c in store.read_characters(episode_id)["characters"]}
    chars, used = [], set()
    for c in data["characters"]:
        cid = store.slug(str(c["name"]), 24)
        while cid in used:
            cid += "_2"
        used.add(cid)
        role = c.get("role") if c.get("role") in ("main", "supporting", "minor") else "minor"
        chars.append({"id": cid, "name": str(c["name"]).strip(),
                      "aliases": [str(a).strip() for a in c.get("aliases") or [] if str(a).strip()],
                      "role": role, "gender": str(c.get("gender") or ""), "age": str(c.get("age") or ""),
                      "description": str(c["description"]).strip(), "portrait_prompt": str(c["portrait_prompt"]).strip(),
                      "voice_description": str(c["voice_description"]).strip().strip("()"),
                      "scene_count": int((old.get(cid) or {}).get("scene_count") or 0)})
    store.write_characters(episode_id, {"characters": chars, "generated_at": store.now()})
    analysis["world"] = {**(analysis.get("world") or {}), "setting": str(data["world"].get("setting") or "").strip(),
                         "look": str(data["world"]["look"]).strip(), "design": str(data["world"].get("design") or "").strip()}
    store.write_analysis(episode_id, analysis)
    log(f"[{PHASE}] obsada: {len(chars)} postaci ({sum(c['role'] == 'main' for c in chars)} głównych)")


SCENES_SYSTEM = """You are a screenwriter adapting a literary text into a feature film, one part of the text at a time.
You turn the part into film scenes that can be shot: concrete places, visible actions, spoken lines.
Inner thoughts become visible behaviour or are dropped. Stay faithful to the text: no invented plot.
Answer with one JSON object only."""


def scenes_prompt(lang: str, ep: dict, world: dict, cast: list[dict], unit: dict, text: str, prev: str,
                  budget_s: float, min_scene_s: float) -> str:
    cast_lines = "\n".join(f"- {c['name']}" + (f" (also: {', '.join(c['aliases'])})" if c["aliases"] else "") for c in cast)
    return f"""FILM: "{ep['title']}"
WORLD: {world.get('setting', '')}

CAST (use exactly these names in "characters"):
{cast_lines}

PREVIOUSLY: {prev or '(this is the beginning of the film)'}

SOURCE PART "{unit['name']}":
<<<
{text}
>>>

This part must fill about {int(round(budget_s))} seconds of screen time in total.
Divide it into consecutive film scenes (one continuous place and time each). Return JSON:
{{
  "scenes": [
    {{
      "title": "short scene title in {lang}",
      "location": "where: interior/exterior and the place, in {lang}",
      "time_of_day": "time of day, weather and season, in {lang}",
      "characters": ["names from the CAST who are present"],
      "summary": "what the viewer sees and hears, beat by beat, in order, in {lang}. Include the important spoken lines verbatim from the text, each with the speaker's name. 80-200 words.",
      "mood": "the emotional tone, a few words in {lang}",
      "music_prompt": "ENGLISH description of instrumental background music for this scene: instruments, tempo, mood, style fitting the world; one sentence, no vocals",
      "duration_s": 60
    }}
  ]
}}
Rules: every scene lasts at least {int(min_scene_s)} seconds; the durations must add up to about {int(round(budget_s))} seconds;
keep the order of the text; unnamed extras and crowds are described in the summary, not listed in "characters"."""


def check_scenes(d: dict) -> str | None:
    if not isinstance(d.get("scenes"), list) or not d["scenes"]:
        return '"scenes" must be a non-empty list'
    for s in d["scenes"]:
        for k in ("title", "location", "summary", "music_prompt"):
            if not isinstance(s, dict) or not str(s.get(k) or "").strip():
                return f'every scene needs a non-empty "{k}"'
        try:
            if float(s.get("duration_s")) <= 0:
                return '"duration_s" must be a positive number'
        except (TypeError, ValueError):
            return '"duration_s" must be a number'
    return None


def name_index(cast: list[dict]) -> dict[str, str]:
    idx = {}
    for c in cast:
        for n in [c["name"], *c.get("aliases", [])]:
            idx.setdefault(store._plain(n), c["id"])
    return idx


def unit_scenes(episode_id: str, ep: dict, analysis: dict, cast: list[dict], unit: dict, prev: str, budget_s: float,
                log_dir) -> list[dict]:
    cfg = load_config()["film_analysis"]
    lang = store.LANGUAGES[ep["settings"]["language"]]
    data = ask_json(PHASE, SCENES_SYSTEM,
                    scenes_prompt(lang, ep, analysis["world"], cast, unit, unit_text(episode_id, unit["id"]), prev, budget_s,
                                  float(cfg["min_scene_s"])),
                    log_dir, f"scenes_{unit['id']}", check_scenes)
    idx = name_index(cast)
    total = sum(float(s["duration_s"]) for s in data["scenes"])
    scale = budget_s / total if total > 0 else 1.0
    out = []
    for s in data["scenes"]:
        ids, unknown = [], []
        for n in s.get("characters") or []:
            cid = idx.get(store._plain(str(n)))
            if cid and cid not in ids:
                ids.append(cid)
            elif not cid:
                unknown.append(str(n))
        if unknown:
            log(f"  scena „{s['title']}”: pominięte postacie spoza obsady: {', '.join(unknown)}")
        out.append({"unit": unit["id"], "title": str(s["title"]).strip(), "location": str(s["location"]).strip(),
                    "time_of_day": str(s.get("time_of_day") or "").strip(), "characters": ids,
                    "summary": str(s["summary"]).strip(), "mood": str(s.get("mood") or "").strip(),
                    "music_prompt": str(s["music_prompt"]).strip(),
                    "duration_s": round(max(float(cfg["min_scene_s"]), float(s["duration_s"]) * scale), 1), "shots": []})
    return out


def renumber(scenes: list[dict]) -> None:
    used = {int(s["id"][2:]) for s in scenes if s.get("id")}
    n = max(used, default=0)
    for s in scenes:
        if not s.get("id"):
            n += 1
            s["id"] = f"sc{n:03d}"


def count_scenes(episode_id: str, scenes: list[dict]) -> None:
    data = store.read_characters(episode_id)
    for c in data["characters"]:
        c["scene_count"] = sum(1 for s in scenes if c["id"] in s["characters"])
    store.write_characters(episode_id, data)


def run(episode_id: str, force: bool, only_unit: str | None) -> int:
    ep = store.read_episode(episode_id)
    if store.is_screenplay_film(ep):
        from src.film import m1_screenplay
        return m1_screenplay.run(episode_id, ep, force, only_unit)
    lang = store.LANGUAGES[ep["settings"]["language"]]
    log_dir = store.episode_dir(episode_id) / "llm_logs" / "m1"
    analysis = store.read_analysis(episode_id)
    units = build_units(episode_id, ep)
    if force or analysis.get("mode", "adaptation") != "adaptation" or [u["id"] + u["source"] + str(u["chars"]) for u in units] != \
            [u["id"] + u["source"] + str(u["chars"]) for u in analysis["units"]]:
        if analysis["units"] and not force:
            log(f"[{PHASE}] zmienił się wybór plików źródłowych — analiza od nowa")
        analysis = {"mode": "adaptation", "units": units, "digests": {}, "world": {}}
        store.write_characters(episode_id, {"characters": []})
        store.write_scenes(episode_id, {"scenes": []})
        store.write_analysis(episode_id, analysis)
    total_chars = sum(u["chars"] for u in units)
    target = store.target_seconds(ep)
    log(f"[{PHASE}] części źródeł: {len(units)} ({total_chars} znaków), docelowa długość filmu: {target / 60:.0f} min")

    for n, u in enumerate(units, 1):
        if u["id"] in analysis["digests"]:
            continue
        log(f"[{PHASE}] streszczenie {n}/{len(units)}: {u['name']} ({u['chars']} znaków)")
        analysis["digests"][u["id"]] = ask_json(PHASE, DIGEST_SYSTEM, digest_prompt(lang, u["name"], unit_text(episode_id, u["id"])),
                                               log_dir, f"digest_{u['id']}", check_digest)
        store.write_analysis(episode_id, analysis)

    if not store.read_characters(episode_id)["characters"] or not analysis.get("world"):
        build_cast(episode_id, ep, analysis, log_dir)
    cast = store.read_characters(episode_id)["characters"]

    data = store.read_scenes(episode_id)
    done = {s["unit"] for s in data["scenes"]}
    for n, u in enumerate(units, 1):
        if only_unit and u["id"] != only_unit:
            continue
        if u["id"] in done and u["id"] != only_unit:
            continue
        budget = target * u["chars"] / total_chars
        prev = str((analysis["digests"].get(units[n - 2]["id"]) or {}).get("synopsis") or "") if n > 1 else ""
        log(f"[{PHASE}] sceny {n}/{len(units)}: {u['name']} — {budget:.0f} s")
        new = unit_scenes(episode_id, ep, analysis, cast, u, prev, budget, log_dir)
        order = {x["id"]: i for i, x in enumerate(units)}
        data["scenes"] = [s for s in data["scenes"] if s["unit"] != u["id"]] + new
        data["scenes"].sort(key=lambda s: order[s["unit"]])
        renumber(data["scenes"])
        data["generated_at"] = store.now()
        store.write_scenes(episode_id, data)
        log(f"  -> {len(new)} scen")
    if only_unit and only_unit not in {u["id"] for u in units}:
        hard_stop(PHASE, "--unit", only_unit, f"nie ma takiej części (są: {', '.join(u['id'] for u in units)})")
    count_scenes(episode_id, data["scenes"])
    total_s = sum(s["duration_s"] for s in data["scenes"])
    log(f"[{PHASE}] OK — scen: {len(data['scenes'])}, łączny czas: {total_s / 60:.1f} min")
    return 0


def main() -> None:
    ap = argparse.ArgumentParser(description="Film — M1: analiza scenariusza")
    ap.add_argument("episode_id")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--unit", default=None)
    args = ap.parse_args()
    try:
        with strata.session(PHASE):
            code = run(args.episode_id, args.force, args.unit)
        sys.exit(code)
    except PipelineStopError as exc:
        print(str(exc), flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
