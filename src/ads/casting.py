from __future__ import annotations

import argparse
import json
import shutil
import sys

from src.ads import ai, gpu, library, media, store
from src.ads.concepts import understanding_text
from src.common.config import load_config
from src.common.errors import PipelineStopError, hard_stop

PHASE = "AD6"
XTTS_LANGS = ("en", "es", "fr", "de", "it", "pt", "pl", "tr", "ru", "nl", "cs", "ar", "zh-cn", "hu", "ko", "ja", "hi")

SYSTEM = (
    "You are the casting director of an ad production. You define exactly how every person who appears "
    "on screen looks in this ad and which voices speak. People and voices are invented freely to fit "
    "the concept, unless the client supplied a real person or a real voice. Write descriptions in {lang} "
    "and image prompts in English. Respond with a JSON object only."
)

PLAN_PROMPT = """WHAT WE KNOW:
{understanding}

THE CLIENT'S MATERIALS:
{materials}

WHAT THE PRODUCTION TOOLS CAN DO:
{capabilities}

APPROVED CONCEPTS (cast, voice, visual world):
{concepts}

APPROVED SCRIPTS (scenes and who speaks):
{scripts}

XTTS LANGUAGE CODES: {codes}
VOICE TONES: {tones}
{problems}
1. People: everyone who is seen on screen as a recognisable person in any scene. For each: how they look in
   this ad, the scenes they appear in, and an image prompt for a PORTRAIT that will be the identity
   reference for all their scenes — face clearly visible and well lit, looking towards the camera,
   styled for this ad (clothes, hair, light, background in the ad's visual world). If the client
   supplied a photo of this real person, give its material id in use_material.
2. Voices: every speaker in the scripts (voice-over and characters), exactly as named in the scripts.
   Describe the voice, pick a tone from the list, and if a client's audio material contains this voice,
   give its id.
3. Map every language of the ad to an XTTS language code.
Return JSON:
{{"people": [{{"concept_id": "k01", "role": "", "description": "", "appears_in": ["s01"],
              "portrait_prompt": "", "use_material": ""}}],
  "voices": [{{"speaker": "", "concept_ids": ["k01"], "description": "", "tone": "", "suggested_material": ""}}],
  "language_codes": {{"<language as written in the scripts>": "<code>"}}}}"""

CHECK_SYSTEM = ("You check a generated portrait that will be used as the identity reference of a person in an "
                "ad. Be strict and concrete. Write in {lang}. Respond with a JSON object only.")
CHECK_PROMPT = """THE PERSON SHOULD LOOK LIKE THIS:
{description}

Check the image. Return JSON:
{{"face_visible": true, "one_person": true, "matches_description": true, "defects": "<deformations, extra
fingers, artefacts — or empty>", "notes": "<what differs from the description, or empty>"}}"""


def _lang() -> str:
    return ai.working_language()


def _cfg(name: str) -> dict:
    return load_config().get(name) or {}


def _tones() -> list[str]:
    from src.phases.f3_tts import TONE_PARAMS
    return list(TONE_PARAMS)


def _speakers(scripts: list[dict]) -> set[tuple[str, str]]:
    out = set()
    for s in scripts:
        for sc in s["scenes"]:
            for t in (sc.get("text") or {}).values():
                for v in t.get("voice") or []:
                    if str(v.get("speaker") or "").strip() and str(v.get("line") or "").strip():
                        out.add((s["concept_id"], v["speaker"].strip().lower()))
    return out


def check_plan(task: dict, scripts: list[dict], plan: dict) -> list[str]:
    materials = {m["id"]: m for m in task["materials"]}
    problems = []
    people_keys = {(p.get("concept_id"), str(p.get("role") or "").strip().lower()) for p in plan["people"]}
    for s in scripts:
        for sc in s["scenes"]:
            src = sc.get("source") or {}
            if src.get("type") == "talking_person" and not src.get("material_id"):
                key = (s["concept_id"], str(src.get("cast_role") or "").strip().lower())
                if key not in people_keys:
                    problems.append(f"{s['id']} {sc['id']}: the talking person {src.get('cast_role')!r} has no entry in people")
    for p in plan["people"]:
        if not str(p.get("portrait_prompt") or "").strip() and not p.get("use_material"):
            problems.append(f"person {p.get('role')!r}: no portrait_prompt")
        if p.get("use_material") and (materials.get(p["use_material"]) or {}).get("kind") != "image":
            problems.append(f"person {p.get('role')!r}: use_material {p['use_material']!r} is not a client's photo")
    voice_keys = {(c, str(v.get("speaker") or "").strip().lower()) for v in plan["voices"] for c in v.get("concept_ids") or []}
    for concept_id, speaker in sorted(_speakers(scripts) - voice_keys):
        problems.append(f"speaker {speaker!r} in concept {concept_id} has no voice")
    tones = _tones()
    for v in plan["voices"]:
        if v.get("tone") not in tones:
            problems.append(f"voice {v.get('speaker')!r}: tone must be one of {', '.join(tones)}")
        if v.get("suggested_material") and (materials.get(v["suggested_material"]) or {}).get("kind") != "audio":
            problems.append(f"voice {v.get('speaker')!r}: suggested_material is not a client's audio file")
    langs = {lang for s in scripts for lang in s["languages"]}
    for lang in sorted(langs):
        code = (plan.get("language_codes") or {}).get(lang)
        if code not in XTTS_LANGS:
            problems.append(f"language {lang!r}: XTTS code must be one of {', '.join(XTTS_LANGS)} (got {code!r})")
    return problems


def _scripts_text(scripts: list[dict]) -> str:
    rows = []
    for s in scripts:
        rows.append(f"SCRIPT {s['id']} (concept {s['concept_id']}, languages {', '.join(s['languages'])}):")
        for sc in s["scenes"]:
            src = sc.get("source") or {}
            rows.append(f"  {sc['id']} [{src.get('type')}{' ' + src.get('cast_role', '') if src.get('cast_role') else ''}] "
                        f"{sc.get('picture', '')}")
            for lang, t in (sc.get("text") or {}).items():
                for v in t.get("voice") or []:
                    rows.append(f"     {lang} {v.get('speaker')}: {v.get('line')}")
    return "\n".join(rows)


def plan(episode_id: str, task: dict, previous: dict | None) -> dict:
    from src.ads.understand import digest
    u = store.read_artifact(episode_id, "understanding")
    scripts = store.read_artifact(episode_id, "scripts")["scripts"]
    concepts = [c for c in store.read_artifact(episode_id, "concepts")["concepts"] if c.get("selected")]
    concepts_text = json.dumps([{k: c.get(k) for k in ("id", "title", "cast", "voice", "visual_world")} for c in concepts],
                               ensure_ascii=False, indent=1)
    problems: list[str] = []
    data: dict = {}
    for attempt in (1, 2, 3):
        data = ai.ask_json("llm", PLAN_PROMPT.format(
            understanding=understanding_text(u), materials=digest(episode_id, task),
            capabilities=library.capabilities_text(), concepts=concepts_text, scripts=_scripts_text(scripts),
            codes=", ".join(XTTS_LANGS), tones=", ".join(_tones()),
            problems=("\nPROBLEMS TO FIX:\n" + "\n".join(f"- {p}" for p in problems) + "\n") if problems else ""),
            SYSTEM.format(lang=_lang()), episode_id=episode_id, tag=f"casting_plan{attempt}", phase=PHASE)
        data = {"people": [p for p in data.get("people") or [] if isinstance(p, dict)],
                "voices": [v for v in data.get("voices") or [] if isinstance(v, dict)],
                "language_codes": data.get("language_codes") or {}}
        problems = check_plan(task, scripts, data)
        if not problems:
            break
        print(f"[{PHASE}] problemy w planie obsady ({len(problems)}) — model poprawia", flush=True)

    old_people = {(p["concept_id"], p["role"].lower()): p for p in (previous or {}).get("people") or []}
    old_voices = {(tuple(v.get("concept_ids") or []), v["speaker"].lower()): v for v in (previous or {}).get("voices") or []}
    people = []
    for i, p in enumerate(data["people"], start=1):
        key = (p.get("concept_id"), str(p.get("role") or "").lower())
        old = old_people.get(key) or {}
        people.append({"id": f"p{i:02d}", "concept_id": p.get("concept_id"), "role": p.get("role", ""),
                       "description": p.get("description", ""), "appears_in": p.get("appears_in") or [],
                       "portrait_prompt": p.get("portrait_prompt", ""),
                       "candidates": old.get("candidates") or [],
                       "chosen": old.get("chosen") or ({"material_id": p["use_material"]} if p.get("use_material") else None)})
    voices = []
    for i, v in enumerate(data["voices"], start=1):
        key = (tuple(v.get("concept_ids") or []), str(v.get("speaker") or "").lower())
        old = old_voices.get(key) or {}
        source = old.get("source") or ({"type": "material", "material_id": v["suggested_material"]}
                                       if v.get("suggested_material") else {})
        voices.append({"id": f"v{i:02d}", "speaker": v.get("speaker", ""), "concept_ids": v.get("concept_ids") or [],
                       "description": v.get("description", ""), "tone": v.get("tone") or _tones()[0],
                       "source": source, "previews": old.get("previews") or {}})
    return {"generated_at": store.now(), "model": ai.model_name("llm", episode_id), "people": people,
            "voices": voices, "language_codes": data["language_codes"], "problems": problems}


def revalidate(episode_id: str, data: dict) -> dict:
    task = store.read_task(episode_id)
    scripts = (store.read_artifact(episode_id, "scripts") or {}).get("scripts") or []
    data["problems"] = check_plan(task, scripts, data)
    return data


def generate_portraits(episode_id: str, casting: dict, targets: list[dict]) -> list[dict]:
    cfg = _cfg("ads_frames")
    q = gpu.qwen()
    w, h = cfg.get("portrait_size", [1024, 1024])
    negative = cfg.get("technical_negative", "") + ", " + cfg.get("no_text_negative", "")
    new = []
    for p in targets:
        d = store.episode_dir(episode_id) / "casting" / p["id"]
        d.mkdir(parents=True, exist_ok=True)
        for _ in range(int(cfg.get("portrait_candidates", 3))):
            res = q.generate(p["portrait_prompt"], width=int(w), height=int(h), steps=int(cfg.get("steps", 25)),
                             negative_prompt=negative, true_cfg_scale=float(cfg.get("true_cfg_scale", 4.0)))
            dest = d / f"{p['id']}_{res['seed']}.png"
            shutil.copyfile(res["path"], dest)
            cand = {"file": f"casting/{p['id']}/{dest.name}", "seed": res["seed"], "prompt": p["portrait_prompt"],
                    "created_at": store.now(), "check": None}
            p["candidates"].append(cand)
            new.append((p, cand))
            print(f"[{PHASE}] portret {p['id']} ({p['role']}): {dest.name}", flush=True)
    return new


def check_portraits(episode_id: str, pairs: list) -> None:
    for p, cand in pairs:
        path = store.episode_dir(episode_id) / cand["file"]
        small = path.with_suffix(".check.jpg")
        media.image_for_model(path, small, 1024)
        r = ai.ask_json("vlm", CHECK_PROMPT.format(description=p["description"]), CHECK_SYSTEM.format(lang=_lang()),
                        episode_id=episode_id, images=[str(small)], tag=f"portrait_check_{p['id']}", phase=PHASE)
        r["pass"] = bool(r.get("face_visible")) and bool(r.get("one_person")) and bool(r.get("matches_description"))
        cand["check"] = r
        print(f"[{PHASE}] kontrola {cand['file']}: {'OK' if r['pass'] else 'uwagi'} {r.get('notes') or ''}", flush=True)


def voice_source_args(episode_id: str, task: dict, source: dict) -> tuple[str | None, str | None]:
    kind = source.get("type")
    if kind == "builtin":
        return source.get("name"), None
    if kind == "library":
        from src.api.speakers import VOICES_DIR
        path = VOICES_DIR / source.get("file", "")
        if not path.is_file():
            hard_stop(PHASE, "głos", str(path), "brak pliku próbki w src/voices")
        return None, str(path)
    if kind == "material":
        m = store.material(task, source.get("material_id"))
        wav = store.episode_dir(episode_id) / "casting" / "voices" / f"src_{m['id']}.wav"
        if not wav.is_file():
            wav.parent.mkdir(parents=True, exist_ok=True)
            proc = media._run(["-y", "-i", str(store.material_path(episode_id, m)), "-vn", "-ac", "1", "-ar", "24000",
                               str(wav)])
            if proc.returncode != 0:
                hard_stop(PHASE, "głos", m["id"], f"ffmpeg: {proc.stderr[-300:]}")
        return None, str(wav)
    hard_stop(PHASE, "głos", source, "nie wybrano źródła głosu")
    return None, None


def speaker_lines(scripts: list[dict], voice: dict, lang: str) -> list[str]:
    lines = []
    for s in scripts:
        if s["concept_id"] not in voice["concept_ids"] or lang not in s["languages"]:
            continue
        for sc in s["scenes"]:
            for v in ((sc.get("text") or {}).get(lang) or {}).get("voice") or []:
                if str(v.get("speaker") or "").strip().lower() == voice["speaker"].strip().lower() and v.get("line"):
                    lines.append(v["line"].strip())
    return lines


def make_previews(episode_id: str, task: dict, casting: dict, force: bool) -> None:
    from src.phases import f3_tts
    scripts = store.read_artifact(episode_id, "scripts")["scripts"]
    cfg = _cfg("ads_voice")
    limit = int(cfg.get("preview_max_chars", 220))
    for v in casting["voices"]:
        if not (v.get("source") or {}).get("type"):
            continue
        name, wav = voice_source_args(episode_id, task, v["source"])
        signature = json.dumps([v["source"], v["tone"]], sort_keys=True)
        for lang, code in (casting.get("language_codes") or {}).items():
            lines = speaker_lines(scripts, v, lang)
            if not lines:
                continue
            prev = (v.get("previews") or {}).get(lang) or {}
            if prev.get("signature") == signature and not force:
                continue
            text = ""
            for line in lines:
                if text and len(text) + len(line) + 1 > limit:
                    break
                text = f"{text} {line}".strip()
            audio, dur = f3_tts.synthesize_turn(text=text, speaker_name=name, language=code, tone=v["tone"],
                                                speaker_wav=wav, cuda_device=cfg.get("cuda_device", "cuda:0"))
            rel = f"casting/voices/{v['id']}_{code}.wav"
            out = store.episode_dir(episode_id) / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            f3_tts.save_audio(audio, out)
            v.setdefault("previews", {})[lang] = {"file": rel, "text": text, "duration": round(float(dur), 2),
                                                  "signature": signature}
            print(f"[{PHASE}] próbka głosu {v['id']} ({v['speaker']}) {lang}: {dur:.1f} s", flush=True)


def run(episode_id: str, replan: bool = False, portrait: str | None = None, prompt: str = "",
        previews: bool = False) -> dict:
    task = store.read_task(episode_id)
    if not store.approved_stage(task, "scripts"):
        hard_stop(PHASE, "karta 5", None, "najpierw zatwierdź scenariusze (karta 5)")
    casting = store.read_artifact(episode_id, "casting")
    if casting is None or replan:
        print(f"[{PHASE}] plan obsady i głosów (model {ai.model_name('llm', episode_id)})", flush=True)
        casting = plan(episode_id, task, casting)
        store.write_artifact(episode_id, "casting", casting)

    if portrait:
        targets = [p for p in casting["people"] if p["id"] == portrait]
        if not targets:
            hard_stop(PHASE, "--portrait", portrait, "nie ma takiej osoby")
        if prompt.strip():
            targets[0]["portrait_prompt"] = prompt.strip()
    elif previews:
        targets = []
    else:
        targets = [p for p in casting["people"] if not p["candidates"] and not p.get("chosen")]

    if targets:
        gpu.free_ollama(f"[{PHASE}]")
        try:
            pairs = generate_portraits(episode_id, casting, targets)
            store.write_artifact(episode_id, "casting", casting)
        finally:
            gpu.stop_qwen(f"[{PHASE}]")
        check_portraits(episode_id, pairs)
        store.write_artifact(episode_id, "casting", casting)

    if not portrait:
        if any((v.get("source") or {}).get("type") for v in casting["voices"]):
            gpu.free_ollama(f"[{PHASE}]")
            make_previews(episode_id, task, casting, force=previews)
        else:
            print(f"[{PHASE}] głosy bez wybranego źródła — wybierz w UI i uruchom „Próbki głosów”", flush=True)
    store.write_artifact(episode_id, "casting", casting)
    store.clear_from(episode_id, "casting")
    print(f"[{PHASE}] OK — osób: {len(casting['people'])}, głosów: {len(casting['voices'])}"
          + (f", problemy planu: {len(casting['problems'])}" if casting.get("problems") else ""), flush=True)
    return casting


def main() -> None:
    parser = argparse.ArgumentParser(description="Reklamy — karta 6: obsada i głos")
    parser.add_argument("episode_id")
    parser.add_argument("--replan", action="store_true", help="plan obsady od nowa (zachowuje wybrane portrety i głosy tych samych ról)")
    parser.add_argument("--portrait", help="id osoby — kolejni kandydaci portretu")
    parser.add_argument("--prompt", default="", help="nowy prompt portretu dla --portrait")
    parser.add_argument("--previews", action="store_true", help="próbki głosów od nowa")
    args = parser.parse_args()
    try:
        run(args.episode_id, args.replan, args.portrait, args.prompt, args.previews)
    except PipelineStopError as exc:
        print(str(exc), flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
