from __future__ import annotations

import argparse
import sys

from src.common import strata
from src.common.config import load_config
from src.common.errors import PipelineStopError, hard_stop
from src.film import m2_screenplay, store
from src.film.llm import ask_json
from src.film.m1_analysis import name_index, unit_text

PHASE = "M2"
WORDS_PER_S = 2.3


def log(msg: str) -> None:
    print(msg, flush=True)


SYSTEM = """You are a film director and storyboard artist. You break one scene of a feature film into shots.
Every shot is one continuous camera take that an image-to-video model can produce from a single still frame,
so it must be short and visually simple: one framing, one main action. Stay faithful to the source text.
Answer with one JSON object only."""


def prompt(lang: str, ep: dict, world: dict, cast: list[dict], scene: dict, prev: dict | None, text: str, cfg: dict) -> str:
    present = [c for c in cast if c["id"] in scene["characters"]]
    others = [c["name"] for c in cast if c["id"] not in scene["characters"]]
    cast_lines = "\n".join(f"- {c['name']}: {c['description']}" for c in present) or "(no named characters)"
    narrator = ep["settings"]["narrator"]
    narration_field = (f'"narration": "voice-over spoken by an off-screen narrator during this shot, in {lang}, at most '
                       f'{cfg["max_line_words"]} words; empty string when the shot has a spoken line or needs no narration",'
                       if narrator else '"narration": "",')
    narrator_rule = ("The film has an off-screen narrator: use narration sparingly, only where the story cannot be understood "
                     "from picture and dialogue alone; adapt it from the source text." if narrator
                     else "The film has NO narrator: \"narration\" is always an empty string; tell the story with picture, dialogue and sound.")
    return f"""FILM: "{ep['title']}"
WORLD: {world.get('setting', '')}
LOOK (for image prompts): {world.get('look', '')}

SOURCE TEXT OF THIS PART OF THE STORY (the scene below is taken from it):
<<<
{text}
>>>

PREVIOUS SCENE: {(prev['title'] + ' — ' + prev['summary'][-300:]) if prev else '(none)'}

SCENE TO BREAK INTO SHOTS:
title: {scene['title']}
location: {scene['location']}
time: {scene['time_of_day']}
mood: {scene['mood']}
what happens: {scene['summary']}
target length: about {int(round(scene['duration_s']))} seconds

CHARACTERS PRESENT (use exactly these names):
{cast_lines}
Other cast names (only if the text clearly puts them in this scene): {', '.join(others) or '-'}

Return JSON:
{{
  "shots": [
    {{
      "kind": "dialog | action",
      "duration_s": 6,
      "characters": ["names of cast characters visible in the frame"],
      "speaker": "name of the character who speaks in this shot, or null",
      "line": "the spoken line in {lang}, taken from the source text (shortened if needed), at most {cfg['max_line_words']} words; empty string if nobody speaks",
      "emotion": "ENGLISH, how the line is delivered: emotion and pace, e.g. 'tired, quiet, slow'; empty if no line",
      "face_visible": true,
      {narration_field}
      "visual": "what the viewer sees in this shot, 1-2 sentences in {lang}",
      "frame_prompt": "ENGLISH prompt for the single still image that opens this shot: shot size (wide / medium / close-up), who is in frame (cast characters BY NAME only, without describing their face or clothes; unnamed extras described fully), pose and action, expression, the place with concrete details, time of day, weather, light. 40-90 words.",
      "camera": "ENGLISH, camera movement: static | slow push-in | slow pull-back | pan left | pan right | tilt up | tilt down | tracking | handheld",
      "fx": [{{"prompt": "ENGLISH description of one sound effect or ambience heard in this shot (no music, no speech)", "start_s": 0, "duration_s": 6}}]
    }}
  ]
}}
Rules:
- Every shot lasts between {cfg['min_shot_s']} and {cfg['max_shot_s']} seconds. Never longer than {cfg['max_shot_s']} seconds.
- The shot durations add up to about {int(round(scene['duration_s']))} seconds.
- One speaker and one line per shot. A long speech is split over several shots (change the framing between them).
- A shot with a line lasts at least (number of words / {WORDS_PER_S}) + 1 seconds.
- "kind" is "dialog" exactly when "line" is not empty. "face_visible" is true when the speaker's face is clearly in frame
  (prefer this for dialog); false for off-screen voice or a speaker seen from behind.
- Begin the scene with an establishing shot of the place. Vary shot sizes.
- Every shot has at least one "fx" entry (ambience counts); fx times lie inside the shot.
- {narrator_rule}"""


def checker(cfg: dict):
    def check(d: dict) -> str | None:
        shots = d.get("shots")
        if not isinstance(shots, list) or not shots:
            return '"shots" must be a non-empty list'
        for n, s in enumerate(shots, 1):
            if not isinstance(s, dict):
                return f"shot {n} is not an object"
            for k in ("visual", "frame_prompt"):
                if not str(s.get(k) or "").strip():
                    return f'shot {n}: "{k}" is empty'
            try:
                dur = float(s.get("duration_s"))
            except (TypeError, ValueError):
                return f'shot {n}: "duration_s" must be a number'
            if dur > float(cfg["max_shot_s"]) + 0.01:
                return f'shot {n} lasts {dur} s — no shot may be longer than {cfg["max_shot_s"]} s; split it into two shots'
            for k in ("line", "narration"):
                words = len(str(s.get(k) or "").split())
                if words > int(cfg["max_line_words"]) + 4:
                    return f'shot {n}: "{k}" has {words} words — at most {cfg["max_line_words"]}; split it over more shots'
            if str(s.get("line") or "").strip() and not str(s.get("speaker") or "").strip():
                return f"shot {n} has a line but no speaker"
        return None
    return check


def build_shots(scene: dict, raw: list[dict], idx: dict[str, str], cfg: dict) -> list[dict]:
    lo, hi = float(cfg["min_shot_s"]), float(cfg["max_shot_s"])
    out = []
    for s in raw:
        sid = f"{scene['id']}_s{len(out) + 1:02d}"
        chars = []
        for n in s.get("characters") or []:
            cid = idx.get(store._plain(str(n)))
            if cid and cid not in chars:
                chars.append(cid)
        line = str(s.get("line") or "").strip()
        speaker = idx.get(store._plain(str(s.get("speaker") or ""))) if line else None
        if line and not speaker:
            log(f"  {sid}: mówiący „{s.get('speaker')}” spoza obsady — kwestia zostaje bez głosu postaci (popraw w karcie Ujęcia)")
        if line and speaker and s.get("source_line") and not s.get("face_visible") and speaker in chars:
            chars.remove(speaker)
        dur = max(lo, min(hi, float(s["duration_s"])))
        if line:
            dur = max(dur, min(hi, round(len(line.split()) / WORDS_PER_S + 1.0, 1)))
        out.append({"id": sid, "kind": "dialog" if line else "action", "duration_s": round(dur, 2), "characters": chars,
                    "speaker": speaker, "line": line, "emotion": str(s.get("emotion") or "").strip() if line else "",
                    "face_visible": bool(s.get("face_visible")) and bool(line) and speaker in chars,
                    "narration": "" if line else str(s.get("narration") or "").strip(),
                    "visual": str(s["visual"]).strip(), "frame_prompt": str(s["frame_prompt"]).strip(),
                    "camera": str(s.get("camera") or "static").strip(),
                    "fx": store.normalize_fx(sid, s.get("fx"), dur), "motion": {}})
        if "source_shot" in s:
            out[-1].update(source_shot=s["source_shot"], source_line=s["source_line"], covers=s["covers"])
    return out


def screenplay_shot_ids(rec: dict) -> list[str]:
    from src.film import screenplay
    return screenplay.shot_ids(rec["shots_doc"])


def remove_shot_files(episode_id: str, scene: dict) -> None:
    d = store.episode_dir(episode_id)
    for sh in scene.get("shots") or []:
        rels = [store.line_rel(sh["id"]), store.narration_rel(sh["id"]), store.frame_rel(sh["id"]), store.video_rel(sh["id"]),
                store.upscaled_rel(sh["id"])] + [store.fx_rel(f["id"]) for f in sh.get("fx") or []]
        for rel in rels:
            (d / rel).unlink(missing_ok=True)
    (d / store.segment_rel(scene["id"])).unlink(missing_ok=True)


def run(episode_id: str, only: list[str], force: bool) -> int:
    cfg = load_config()["film_analysis"]
    ep = store.read_episode(episode_id)
    lang = store.LANGUAGES[ep["settings"]["language"]]
    analysis = store.read_analysis(episode_id)
    cast = store.read_characters(episode_id)["characters"]
    data = store.read_scenes(episode_id)
    if not data["scenes"]:
        hard_stop(PHASE, "sceny", None, "brak scen — najpierw M1 (Analiza)")
    known = {s["id"] for s in data["scenes"]}
    missing = [s for s in only if s not in known]
    if missing:
        hard_stop(PHASE, "--scene", missing, "nie ma takich scen")
    idx = name_index(cast)
    log_dir = store.episode_dir(episode_id) / "llm_logs" / "m2"
    todo = [s for s in data["scenes"] if (s["id"] in only if only else True) and (force or only or not s.get("shots"))]
    log(f"[{PHASE}] scen do rozpisania: {len(todo)} z {len(data['scenes'])}")
    for n, scene in enumerate(todo, 1):
        i = data["scenes"].index(scene)
        prev = data["scenes"][i - 1] if i else None
        log(f"[{PHASE}] {n}/{len(todo)} {scene['id']} „{scene['title']}” ({scene['duration_s']:.0f} s)")
        rec = (analysis.get("screenplay") or {}).get((scene.get("source") or {}).get("key"))
        if scene.get("source") and not rec:
            hard_stop(PHASE, "scena", scene["id"], "scena pochodzi ze scenariusza, ale analiza go nie ma — uruchom M1 (Analiza)")
        if rec:
            its = m2_screenplay.items(rec, int(cfg["max_line_words"]))
            ids = screenplay_shot_ids(rec)
            log(f"  ze scenariusza: kwestii {sum(1 for i in its if i['type'] == 'dialog')}, "
                f"lista ujęć: {len(ids) if ids else ('jest, bez numerów' if rec['shots_doc'] else 'brak')}, "
                f"dźwięk: {'jest' if rec['sound_doc'] else 'brak'}")
            res = ask_json(PHASE, m2_screenplay.SYSTEM,
                           m2_screenplay.prompt(lang, ep, analysis.get("world") or {}, cast, scene, rec, its, prev, cfg, WORDS_PER_S),
                           log_dir, f"shots_{scene['id']}", m2_screenplay.checker(its, ids, cfg))
            raw = m2_screenplay.raw_shots(res, its)
            scene["mood"], scene["music_prompt"] = str(res.get("mood") or "").strip(), str(res.get("music_prompt") or "").strip()
        else:
            res = ask_json(PHASE, SYSTEM, prompt(lang, ep, analysis.get("world") or {}, cast, scene, prev,
                                                 unit_text(episode_id, scene["unit"]), cfg),
                           log_dir, f"shots_{scene['id']}", checker(cfg))
            raw = res["shots"]
        remove_shot_files(episode_id, scene)
        scene["shots"] = build_shots(scene, raw, idx, cfg)
        if rec:
            scene["duration_s"] = round(sum(s["duration_s"] for s in scene["shots"]), 1)
        store.write_scenes(episode_id, data)
        total = sum(s["duration_s"] for s in scene["shots"])
        log(f"  -> {len(scene['shots'])} ujęć, {total:.0f} s, kwestii: {sum(1 for s in scene['shots'] if s['line'])}")
    shots = [sh for _, sh in store.iter_shots(data)]
    log(f"[{PHASE}] OK — ujęć w filmie: {len(shots)}, czas: {sum(s['duration_s'] for s in shots) / 60:.1f} min")
    return 0


def main() -> None:
    ap = argparse.ArgumentParser(description="Film — M2: ujęcia")
    ap.add_argument("episode_id")
    ap.add_argument("--scene", default="")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    try:
        with strata.session(PHASE):
            code = run(args.episode_id, [s for s in args.scene.split(",") if s], args.force)
        sys.exit(code)
    except PipelineStopError as exc:
        print(str(exc), flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
