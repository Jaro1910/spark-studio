from __future__ import annotations

import re

from src.common.config import load_config
from src.common.errors import hard_stop
from src.film import screenplay, store
from src.film.llm import ask_json
from src.film.m1_analysis import DIGEST_SYSTEM, PHASE, build_cast, check_digest, count_scenes, digest_prompt, log, name_index

WORDS_PER_S = 2.3

SOUND_SYSTEM = """You are the music supervisor and sound designer of a feature film. You read the author's sound and music
design document and condense it for the people who will write prompts for a music generator and a sound-effect generator.
Stay faithful to the document: no new themes, no new rules. Answer with one JSON object only."""


def sound_prompt(text: str) -> str:
    return f"""SOUND AND MUSIC DESIGN DOCUMENT WRITTEN BY THE AUTHOR:
<<<
{text}
>>>

Return JSON:
{{
  "sound": "ENGLISH digest, 250-450 words: (1) the sound concept and its rules, including where there must be NO music; (2) instrumentation for every world / group of locations; (3) every named music theme with the instruments, tempo and mood needed to describe it to a music generator; (4) every signature sound effect with its design notes."
}}"""


def roles(ep: dict, role: str) -> list[dict]:
    return [s for s in ep["sources"] if s["use"] and store.source_role(s) == role]


def read_screenplay(episode_id: str, ep: dict) -> tuple[list[dict], dict]:
    max_chars = int(load_config()["film_analysis"]["max_source_chars"])
    sections = []
    for s in roles(ep, "screenplay"):
        found = screenplay.parse(store.source_text(episode_id, s["id"]))
        if not found:
            hard_stop(PHASE, "scenariusz", s["name"],
                      "plik ma rodzaj „scenariusz”, ale nie ma w nim nagłówków scen (INT./EXT., WN./ZEWN./PL., „SCENA 5”, "
                      "„7. MONTAGE — …”) — zmień rodzaj pliku na „proza” w karcie Scenariusz albo popraw nagłówki")
        sections += [{**sec, "source": s["id"], "file": s["name"]} for sec in found]
    single = len(sections) == 1
    aux = {"shots": {}, "sound": {}}
    intro = {"shots": {}, "sound": {}}
    for role in ("shots", "sound"):
        for s in roles(ep, role):
            b = screenplay.blocks(store.source_text(episode_id, s["id"]), s["name"])
            key = "" if single else b["key"]
            if b["intro"]:
                intro[role][key] = (intro[role].get(key, "") + "\n" + b["intro"]).strip()
            for num, text in b["scenes"].items():
                aux[role][(key, num)] = (aux[role].get((key, num), "") + "\n\n" + text).strip()
    d = store.episode_dir(episode_id) / "sources" / "units"
    d.mkdir(parents=True, exist_ok=True)
    units, scenes, used = [], {}, {"shots": set(), "sound": set()}
    for n, sec in enumerate(sections, 1):
        groups: list[list[dict]] = [[]]
        for sc in sec["scenes"]:
            text = screenplay.scene_text(sc)
            if groups[-1] and sum(len(x["text"]) for x in groups[-1]) + len(text) > max_chars:
                groups.append([])
            skey = f"{n:02d}-{sec['key'] or 'film'}-{sc['num'] or len(scenes) + 1}"
            while skey in scenes:
                skey += "b"
            akey = ("" if single else sec["key"], sc["num"].upper())
            rec = {"key": skey, "section": sec["title"], "number": sc["num"], "heading": sc["heading"], "text": text,
                   "elements": sc["elements"], "shots_doc": aux["shots"].get(akey, ""), "sound_doc": aux["sound"].get(akey, ""),
                   "shots_intro": intro["shots"].get(akey[0], ""), "sound_intro": intro["sound"].get(akey[0], "")}
            for role in ("shots", "sound"):
                if akey in aux[role]:
                    used[role].add(akey)
            scenes[skey] = rec
            groups[-1].append(rec)
        for i, group in enumerate(groups, 1):
            uid = f"u{len(units) + 1:03d}"
            body = (f"{sec['title']}\n\n" if sec["title"] else "") + "\n\n".join(x["text"] for x in group)
            (d / f"{uid}.txt").write_text(body, encoding="utf-8")
            units.append({"id": uid, "source": sec["source"],
                          "name": (sec["title"] or sec["file"]) + (f" ({i}/{len(groups)})" if len(groups) > 1 else ""),
                          "chars": len(body), "scenes": [x["key"] for x in group]})
    for role, label in (("shots", "lista ujęć"), ("sound", "dźwięk")):
        if not aux[role]:
            continue
        without = [f"{x['section'] or 'film'} / {x['number']}" for x in scenes.values() if not x[f"{role}_doc"]]
        orphan = [f"{k or 'film'} / {num}" for (k, num) in aux[role] if (k, num) not in used[role]]
        log(f"[{PHASE}] {label}: przypięto do {len(used[role])} z {len(scenes)} scen")
        if without:
            log(f"  sceny bez dokumentu ({label}) — M2 rozpisze je sam z tekstu sceny: {'; '.join(without)}")
        if orphan:
            log(f"  bloki dokumentu ({label}) bez sceny w scenariuszu — pominięte: {'; '.join(orphan)}")
    return units, scenes


def speakers(scenes: dict) -> dict[str, int]:
    out: dict[str, int] = {}
    for sc in scenes.values():
        for e in sc["elements"]:
            if e["type"] == "dialog":
                out[e["speaker"]] = out.get(e["speaker"], 0) + 1
    return dict(sorted(out.items(), key=lambda kv: -kv[1]))


def estimate_s(rec: dict) -> float:
    spoken = sum(len(e["text"].split()) / WORDS_PER_S + 1.0 for e in rec["elements"] if e["type"] == "dialog")
    action = sum(max(3.0, len(e["text"].split()) / 3.0) for e in rec["elements"] if e["type"] == "action")
    return round(spoken + action, 1)


TIME_PART = re.compile(r"(?<!\w)(DAY|NIGHT|DAWN|DUSK|MORNING|EVENING|AFTERNOON|NOON|MIDNIGHT|SUNSET|SUNRISE|LATER|CONTINUOUS|SAME|"
                       r"A\.M\.|P\.M\.|DZIEŃ|NOC|ŚWIT|ZMIERZCH|WIECZÓR|RANO|RANEK|POŁUDNIE|PÓŹNIEJ|(1[5-9]|20)\d\d)(?!\w)", re.I)


def heading_parts(heading: str) -> tuple[str, str]:
    parts = [p.strip() for p in re.split(r"\s+[—–-]\s+", heading)]
    time: list[str] = []
    while len(parts) > 1 and TIME_PART.search(parts[-1]):
        time.insert(0, parts.pop())
    return " — ".join(parts), " — ".join(time)


def build_scene(rec: dict, unit_id: str, cast: list[dict], idx: dict[str, str]) -> dict:
    ids = []
    for e in rec["elements"]:
        cid = idx.get(store._plain(e["speaker"])) if e["type"] == "dialog" else None
        if cid and cid not in ids:
            ids.append(cid)
    flat = f" {store._plain(' '.join(e['text'] for e in rec['elements'] if e['type'] != 'dialog'))} "
    for c in cast:
        names = [store._plain(n) for n in [c["name"], *c.get("aliases", [])] if len(n) >= 3]
        if c["id"] not in ids and any(f" {n} " in flat.replace(",", " ").replace(".", " ").replace("'s ", " ") for n in names):
            ids.append(c["id"])
    location, time = heading_parts(rec["heading"])
    label = " · ".join(x for x in (rec["section"], str(rec["number"])) if x)
    return {"unit": unit_id, "title": f"{label} — {location}" if label else location, "location": location, "time_of_day": time,
            "characters": ids, "summary": rec["text"], "mood": "", "music_prompt": "", "duration_s": estimate_s(rec), "shots": [],
            "source": {"key": rec["key"], "section": rec["section"], "number": rec["number"],
                       "has_shots_doc": bool(rec["shots_doc"]), "has_sound_doc": bool(rec["sound_doc"])}}


def run(episode_id: str, ep: dict, force: bool, only_unit: str | None) -> int:
    lang = store.LANGUAGES[ep["settings"]["language"]]
    log_dir = store.episode_dir(episode_id) / "llm_logs" / "m1"
    analysis = store.read_analysis(episode_id)
    units, scenes = read_screenplay(episode_id, ep)
    aux_mark = [(s["id"], s["chars"]) for r in ("shots", "sound", "design", "sound_design", "characters") for s in roles(ep, r)]
    mark = [[u["id"], u["source"], u["chars"]] for u in units]
    if force or analysis.get("mode") != "screenplay" or mark != [[u["id"], u["source"], u["chars"]] for u in analysis["units"]]:
        if analysis["units"] and not force:
            log(f"[{PHASE}] zmieniły się pliki scenariusza — analiza od nowa")
        analysis = {"mode": "screenplay", "units": units, "digests": {}, "world": {}}
        store.write_characters(episode_id, {"characters": []})
        store.write_scenes(episode_id, {"scenes": []})
    analysis["units"], analysis["screenplay"], analysis["aux"] = units, scenes, aux_mark
    store.write_analysis(episode_id, analysis)
    spk = speakers(scenes)
    log(f"[{PHASE}] film według scenariusza: części {len({s['section'] for s in scenes.values()})}, scen {len(scenes)}, "
        f"kwestii {sum(spk.values())}, mówiących ról {len(spk)} — tekst scen i kwestie bez zmian")
    if only_unit and only_unit not in {u["id"] for u in units}:
        hard_stop(PHASE, "--unit", only_unit, f"nie ma takiej części (są: {', '.join(u['id'] for u in units)})")

    for n, u in enumerate(units, 1):
        if u["id"] in analysis["digests"]:
            continue
        log(f"[{PHASE}] notatki o postaciach {n}/{len(units)}: {u['name']} ({u['chars']} znaków)")
        text = (store.episode_dir(episode_id) / "sources" / "units" / f"{u['id']}.txt").read_text(encoding="utf-8")
        analysis["digests"][u["id"]] = ask_json(PHASE, DIGEST_SYSTEM, digest_prompt(lang, u["name"], text), log_dir,
                                               f"digest_{u['id']}", check_digest)
        store.write_analysis(episode_id, analysis)

    opts = load_config()["film_llm"]["options"]
    budget = (int(opts["num_ctx"]) - int(opts["num_predict"])) * 3 - 3000
    if not store.read_characters(episode_id)["characters"] or not analysis.get("world", {}).get("look"):
        design = "\n\n".join(f"[{s['name']}]\n{store.source_text(episode_id, s['id'])}" for s in roles(ep, "design"))
        build_cast(episode_id, ep, analysis, log_dir, design=design, speakers=spk)
    sound_src = roles(ep, "sound_design")
    if sound_src and not analysis["world"].get("sound"):
        log(f"[{PHASE}] założenia dźwięku i muzyki: {', '.join(s['name'] for s in sound_src)}")
        text = "\n\n".join(store.source_text(episode_id, s["id"]) for s in sound_src)[:budget]
        res = ask_json(PHASE, SOUND_SYSTEM, sound_prompt(text), log_dir, "sound_notes",
                       lambda d: None if len(str(d.get("sound") or "")) > 200 else '"sound" is missing or too short')
        analysis["world"]["sound"] = str(res["sound"]).strip()
        store.write_analysis(episode_id, analysis)

    cast = store.read_characters(episode_id)["characters"]
    idx = name_index(cast)
    data = store.read_scenes(episode_id)
    have = {s["source"]["key"]: s for s in data["scenes"] if s.get("source")}
    out = []
    for u in units:
        for key in u["scenes"]:
            old = have.get(key)
            if old and u["id"] != only_unit and old["summary"] == scenes[key]["text"]:
                out.append({**old, "unit": u["id"], "source": {**old["source"], "has_shots_doc": bool(scenes[key]["shots_doc"]),
                                                               "has_sound_doc": bool(scenes[key]["sound_doc"])}})
            else:
                out.append({**build_scene(scenes[key], u["id"], cast, idx), **({"id": old["id"]} if old else {})})
    used = {int(s["id"][2:]) for s in out if s.get("id")}
    n = max(used, default=0)
    for s in out:
        if not s.get("id"):
            n += 1
            s["id"] = f"sc{n:03d}"
    data.update(scenes=out, generated_at=store.now())
    store.write_scenes(episode_id, data)
    count_scenes(episode_id, out)
    log(f"[{PHASE}] OK — scen: {len(out)} (jak w scenariuszu), szacowany czas: {sum(s['duration_s'] for s in out) / 60:.0f} min "
        f"(dokładny po M2 i M4)")
    return 0
