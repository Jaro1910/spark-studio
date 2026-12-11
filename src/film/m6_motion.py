from __future__ import annotations

import argparse
import json
import re
import sys

from src.common import backends, strata
from src.common.config import load_config
from src.common.errors import PipelineStopError, hard_stop
from src.film import store
from src.film.llm import _parse
from src.film.m5_frames import select_shots

PHASE = "M6"
KEY = "film_vlm"
MOUTH = re.compile(r"\b(mouth|lips?|jaw|speak\w*|talk\w*|say\w*|said|utter\w*|whisper\w*|shout\w*|sing\w*|lip-?sync\w*|dialogue|words?)\b",
                   re.IGNORECASE)

SYSTEM = """You write motion prompts for an image-to-video model. You are given the first frame of a film shot.
Describe, in English, how the picture moves from this exact frame over the length of the shot: what the people
and animals in it do, what moves in the surroundings (wind, smoke, water, fire, cloth, light), and the camera.
Describe only what can follow from what is visible in the frame; do not add new people or objects.
Keep the motion physically plausible and calm enough for the given duration. Answer with one JSON object only."""


def log(msg: str) -> None:
    print(msg, flush=True)


def prompt(scene: dict, shot: dict, cast: dict, kind: str) -> str:
    names = ", ".join(cast[c]["name"] for c in shot.get("characters") or [] if c in cast) or "nobody named"
    rules = ("This is a TALKING shot: the speaking person's mouth is animated separately from the recorded voice. "
             "Do NOT mention the mouth, lips, jaw, speech, talking or words at all. Describe posture, small gestures, "
             "head and eye movement, breathing, and the background.\n" if kind == "s2v" else "")
    speaker = cast.get(shot.get("speaker") or "", {}).get("name")
    return f"""SHOT ({float(shot['duration_s']):g} seconds), scene: {scene['title']} — {scene['location']}, {scene['time_of_day']}
People in frame: {names}
What happens (Polish): {shot['visual']}
{f"Speaker: {speaker}; delivery: {shot.get('emotion') or 'neutral'}" if speaker else ""}
Camera: {shot.get('camera') or 'static'}
{rules}
Return JSON: {{"motion": "one paragraph, 40-90 words, present tense, ending with the camera movement"}}"""


def describe(frame, scene: dict, shot: dict, cast: dict, kind: str, log_dir) -> str:
    ask, last = prompt(scene, shot, cast, kind), ""
    for attempt in (1, 2):
        cfg = load_config()[KEY]
        raw, _ = strata.chat(ask, SYSTEM, cfg["options"], float(cfg["request_timeout_s"]), images=[frame], phase=PHASE)
        (log_dir / f"{shot['id']}_{attempt}.txt").write_text(f"{ask}\n\n=== ODPOWIEDZ ===\n{raw}", encoding="utf-8")
        try:
            motion = " ".join(str(_parse(raw).get("motion") or "").split())
            if len(motion.split()) < 12:
                last = '"motion" is missing or too short'
            elif kind == "s2v" and MOUTH.search(motion):
                last = f'the text mentions "{MOUTH.search(motion).group(0)}" — a talking shot must not mention mouth or speech'
            else:
                return motion
        except (ValueError, json.JSONDecodeError) as exc:
            last = f"not valid JSON ({exc})"
        ask = f"{prompt(scene, shot, cast, kind)}\n\nYOUR PREVIOUS ANSWER WAS REJECTED: {last}. Answer again with the JSON object only."
    hard_stop(PHASE, "opis ruchu", shot["id"], f"model dwa razy nie zwrócił poprawnego opisu ({last}) — szczegóły w {log_dir}")
    return ""


def run(episode_id: str, scenes: list[str], only: list[str], force: bool) -> int:
    load_config()[KEY]
    data = store.read_scenes(episode_id)
    cast = store.characters_by_id(episode_id)
    d = store.episode_dir(episode_id)
    log_dir = d / "llm_logs" / "m6"
    log_dir.mkdir(parents=True, exist_ok=True)
    shots = select_shots(data, scenes, only)
    if not shots:
        hard_stop(PHASE, "ujęcia", scenes or only, "brak ujęć — najpierw M2 (Ujęcia) albo popraw wybór")
    todo = []
    for sh in shots:
        kind = store.video_kind(sh)
        m = sh.get("motion") or {}
        if force or only or not m.get("prompt") or m.get("kind") != kind:
            todo.append((sh, kind))
    no_frame = [sh["id"] for sh, _ in todo if not (d / store.frame_rel(sh["id"])).is_file()]
    if no_frame:
        hard_stop(PHASE, "klatki", no_frame[:10], f"ujęcia bez klatki ({len(no_frame)}) — najpierw M5 (Klatki)")
    if not todo:
        log(f"[{PHASE}] wszystkie wybrane ujęcia mają opis ruchu")
        return 0
    log(f"[{PHASE}] opisów ruchu do zrobienia: {len(todo)}")
    with strata.session(PHASE):
        if not backends.is_api("text") and not (strata.health() or {}).get("images"):
            hard_stop(PHASE, "Strata", strata.config()["launcher"],
                      "ta konfiguracja Straty nie czyta obrazów (brak sekcji „vision” w jej pliku konfiguracji), a opis ruchu "
                      "powstaje z klatki — włącz czytanie obrazów dla tego modelu (setup Straty z --vision) albo wskaż w "
                      "film_strata.launcher skrypt modelu, który je czyta")
        return _describe_all(todo, data, d, cast, log_dir, episode_id)


def _describe_all(todo: list, data: dict, d, cast: dict, log_dir, episode_id: str) -> int:
    for n, (sh, kind) in enumerate(todo, 1):
        scene = next(sc for sc in data["scenes"] if sh in sc["shots"])
        motion = describe(d / store.frame_rel(sh["id"]), scene, sh, cast, kind, log_dir)
        sh["motion"] = {"prompt": motion, "kind": kind, "at": store.now()}
        store.write_scenes(episode_id, data)
        log(f"[{PHASE}] {n}/{len(todo)} {sh['id']} ({kind}): {motion[:90]}…")
    log(f"[{PHASE}] OK")
    return 0


def main() -> None:
    ap = argparse.ArgumentParser(description="Film — M6: opis ruchu (VLM)")
    ap.add_argument("episode_id")
    ap.add_argument("--scene", default="")
    ap.add_argument("--only", default="")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    split = lambda s: [x for x in s.split(",") if x]
    try:
        sys.exit(run(args.episode_id, split(args.scene), split(args.only), args.force))
    except PipelineStopError as exc:
        print(str(exc), flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
