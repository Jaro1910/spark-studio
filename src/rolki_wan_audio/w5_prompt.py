from __future__ import annotations

import argparse
import base64
import json
import re
import sys
from datetime import datetime
from pathlib import Path

import requests

from src.common import backends
from src.common.config import load_config
from src.common.errors import PipelineStopError, hard_stop
from src.rolki_wan_audio.episodes import (
    candidates_path,
    clip_video_rel,
    episode_dir,
    read_candidates,
    scene_keyframe_rel,
)

CONFIG_KEY = "wan_audio_motion"
DEBUG_DUMP_DIR = Path("debug_dumps") / "w5_prompt"

CAMERA_PHRASES: dict[str, str] = {
    "minimal-drift": "The camera makes a gentle handheld drift while keeping the man centered.",
    "slow push-in": "The camera slowly pushes toward his face with a smooth, steady move.",
    "gentle pan left": "The camera gently pans left, revealing more of the living firelit setting.",
    "gentle pan right": "The camera gently pans right, revealing more of the living firelit setting.",
}


def kamera_klucz(nazwa: str | None) -> str | None:
    return nazwa if nazwa in CAMERA_PHRASES else None


TEXTURE_BLOCK = "Photographic live-action, natural film grain, stable exposure."

BODY_WORDS_MIN = 60
BODY_WORDS_MAX = 150
PROMPT_VERSION_S2V = 1

S2V_SYSTEM_PROMPT = (
    "You write scene-description prompts for an audio-driven video model "
    "(Wan2.2-S2V). The model reads the ACTUAL AUDIO track to animate the "
    "mouth and speech itself - your text NEVER mentions the mouth, lips, "
    "jaw, speaking, or any words being said. Describing or restricting "
    "mouth movement in the text actively fights the audio-driven engine; "
    "simply never bring it up, in either direction.\n\n"
    "The attached keyframe defines the subject, clothing, pose, campfire "
    "and location; preserve that identity and composition.\n\n"
    "Describe a calm, living performance of everything EXCEPT the mouth: "
    "natural breathing, the chest rising and falling, a blink, a small "
    "head tilt or shoulder settle, weight shifting a fraction, hands "
    "resting and stirring only faintly (no waving, no gestures - the "
    "model renders moving hands badly). Then describe concrete "
    "environmental motion already supported by the image: flames "
    "changing shape, smoke curling upward, embers lifting, nearby "
    "foliage or fabric responding gently, firelight shifting across the "
    "man and ground. Use only elements visible or strongly implied by "
    "the keyframe.\n\n"
    "Choose exactly one camera move from the allowed camera field. The "
    "move must be smooth and readable throughout the shot, not almost "
    "static. Do not mention cuts, transitions, sudden gestures or new "
    "objects. Use affirmative descriptions instead of lists of things to "
    "avoid. Keep the motion physically coherent and moderate: the "
    "person, environment and camera move at compatible speeds. End with "
    "evolving lighting, depth of field and photographic texture.\n\n"
    "Write 60-150 English words in the motion field describing one "
    "specific continuous take. The camera movement is added by code, so "
    "do not repeat it in the motion field.\n\n"
    "Respond with a single valid JSON object and nothing else."
)


def _build_scene_prompt(scene: dict, duration_s: float) -> str:
    cameras = ", ".join(f'"{c}"' for c in CAMERA_PHRASES)
    return (
        "SCENE (the attached image is the keyframe for this scene):\n"
        f'Mood and performance: '
        f'{scene.get("tts_tone") or scene.get("tone") or "calm, steady"}\n'
        f'Scene intent: '
        f'{scene.get("scene_intent") or "the storyteller continues his tale"}\n'
        f"Scene length: {duration_s:.1f}s - describe ONE continuous take "
        "covering this whole duration, not a series of separate beats.\n\n"
        "Return a chronological motion description following the system "
        "rules - start with the visible action, not with a description of "
        "the static image. Never mention the mouth, lips, jaw, speaking, "
        "or any words.\n"
        f"Pick the camera from exactly [{cameras}] - choose the move that "
        "serves the intent, do not default to the stillest option.\n\n"
        "Respond with ONE JSON object, schema:\n"
        "{\n"
        '  "camera": str,\n'
        '  "motion": str\n'
        "}\n"
    )


def _vlm_chat(cfg: dict, system: str, prompt: str, image_path: Path) -> str:
    if backends.is_api("text"):
        return backends.chat(prompt, system, dict(cfg.get("options") or {}), float(cfg.get("request_timeout_s", 600)),
                             images=[image_path], phase="W5")[0]
    b64 = base64.b64encode(image_path.read_bytes()).decode("ascii")
    base_url = (cfg.get("base_url") or "http://localhost:11434").rstrip("/")
    model = cfg.get("model", "")
    soft_json = model.lower().startswith("gemma4")
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": prompt, "images": [b64]},
        ],
        "stream": False,
    }
    if not soft_json:
        payload["format"] = "json"
    resp = requests.post(f"{base_url}/api/chat", json=payload,
                         timeout=float(cfg.get("request_timeout_s", 600)))
    resp.raise_for_status()
    return resp.json().get("message", {}).get("content", "")


def _extract_json_object(raw: str) -> str:
    raw = raw.strip()
    raw = re.sub(r"^```(?:json)?\s*", "", raw)
    raw = re.sub(r"\s*```$", "", raw)
    start = raw.find("{")
    end = raw.rfind("}")
    if start == -1 or end == -1 or end < start:
        return raw
    return raw[start:end + 1]


def _repair_inner_quotes(text: str) -> str:
    def fix_value(m: re.Match) -> str:
        inner = m.group(1).replace('"', "'")
        return f'"motion": "{inner}"'
    return re.sub(r'"motion"\s*:\s*"(.*?)"\s*(?=[,}])', fix_value, text, flags=re.DOTALL)


def _dump_raw(raw: str) -> Path:
    DEBUG_DUMP_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    dump = DEBUG_DUMP_DIR / f"{ts}.txt"
    dump.write_text(raw, encoding="utf-8")
    return dump


def clip_stale(scene: dict, ep_dir: Path | None = None,
               candidate_id: str | None = None) -> bool:
    clips = scene.get("clips")
    if not isinstance(clips, list) or len(clips) != 1:
        return True
    clip = clips[0]
    if not clip.get("scene_prompt"):
        return True
    if clip.get("scene_prompt_version") != PROMPT_VERSION_S2V:
        return True
    words = len((clip.get("scene_prompt") or "").split())
    if words < BODY_WORDS_MIN:
        return True
    if ep_dir is not None and candidate_id:
        if not (ep_dir / scene_keyframe_rel(candidate_id, scene["id"])).is_file():
            return True
    return False


def validate_w5(data: dict) -> list[str]:
    errors: list[str] = []
    if not isinstance(data, dict):
        return ["odpowiedz nie jest obiektem JSON"]
    if kamera_klucz(data.get("camera")) is None:
        errors.append(f"camera '{data.get('camera')}' spoza {sorted(CAMERA_PHRASES)}")
    body = str(data.get("motion", "")).strip()
    words = len(body.split())
    if not body:
        errors.append("motion puste")
    elif not (BODY_WORDS_MIN <= words <= BODY_WORDS_MAX):
        errors.append(f"motion {words} slow (wymagane {BODY_WORDS_MIN}-{BODY_WORDS_MAX})")
    low = body.lower()
    zakazane = ("mouth", "lips", "lip ", "jaw", "speak", "speaking",
                "says", "saying", "words", "voice")
    znaleziono = [z for z in zakazane if z in low]
    if znaleziono:
        errors.append(
            f"motion wspomina o ustach/mowie ({znaleziono}) - S2V steruje tym "
            "wylacznie przez audio, tekst promptu nie powinien tego dotykac"
        )
    return errors


def zwolnij_ollame(base_url: str = "http://localhost:11434", tag: str = "") -> None:
    try:
        resp = requests.get(f"{(base_url or 'http://localhost:11434').rstrip('/')}/api/ps",
                            timeout=5)
        if resp.status_code != 200:
            return
        modele = [m.get("name") or m.get("model")
                  for m in (resp.json().get("models") or [])]
    except Exception:
        return
    for model in [m for m in modele if m]:
        try:
            requests.post(f"{base_url.rstrip('/')}/api/generate",
                          json={"model": model, "keep_alive": 0}, timeout=30)
            print(f"{tag} ollama: wyladowano {model}", flush=True)
        except Exception as exc:
            print(f"{tag} ollama: nie udalo sie wyladowac {model} ({exc})", flush=True)


def _select_candidates(data: dict, candidate_id: str | None) -> list[dict]:
    cands = data.get("candidates", [])
    if candidate_id:
        chosen = [c for c in cands if c.get("id") == candidate_id]
        if not chosen:
            hard_stop("W5", "candidate_id", candidate_id,
                      f"brak kandydata o tym id (sa: {[c.get('id') for c in cands]})")
        return chosen
    approved = [c for c in cands if c.get("production_status") == "approved"]
    if not approved:
        hard_stop("W5", "production_status", "approved",
                  "zaden kandydat nie jest zatwierdzony - zatwierdz w karcie W1 "
                  "(albo podaj --candidate)")
    return approved


def _prompt_for_scene(cfg: dict, ep_dir: Path, candidate: dict, scene: dict) -> None:
    image_file = ep_dir / scene_keyframe_rel(candidate["id"], scene["id"])
    if not image_file.exists():
        hard_stop("W5", "image_path", str(image_file),
                  f"keyframe sceny {scene['id']} nie istnieje na dysku - "
                  "uruchom ponownie W3")
    duration_s = float(scene.get("duration_s") or 0)
    if duration_s <= 0:
        hard_stop("W5", "duration_s", scene["id"],
                  "scena bez czasu narracji - uruchom najpierw W4")

    prompt = _build_scene_prompt(scene, duration_s)
    print(f"[W5] {candidate['id']}/{scene['id']} ({duration_s:.1f}s) -> VLM...")
    raw = _vlm_chat(cfg, S2V_SYSTEM_PROMPT, prompt, image_file)
    if not raw.strip():
        hard_stop("W5", "vlm_response", raw, "VLM zwrocil pusta odpowiedz")
    try:
        parsed = json.loads(_extract_json_object(raw))
    except json.JSONDecodeError:
        repaired = _repair_inner_quotes(_extract_json_object(raw))
        try:
            parsed = json.loads(repaired)
        except json.JSONDecodeError as exc:
            dump = _dump_raw(raw)
            hard_stop("W5", "vlm_response", str(dump),
                      f"odpowiedz nie jest poprawnym JSON nawet po naprawie "
                      f"cudzyslowow ({exc}) - surowiec w dumpie")

    errors = validate_w5(parsed)
    if errors:
        dump = _dump_raw(raw)
        listing = "\n  - ".join(errors)
        hard_stop("W5", "scene_prompt_json", str(dump),
                  f"JSON sparsowany, ale kontrakt zlamany:\n  - {listing}")

    camera = parsed["camera"]
    body = parsed["motion"].strip()
    scene_prompt = f"{body} {CAMERA_PHRASES[kamera_klucz(camera)]} {TEXTURE_BLOCK}"

    scene["clips"] = [{
        "id": f'{scene["id"]}_c1',
        "index": 1,
        "duration_s": duration_s,
        "camera": camera,
        "scene_prompt": scene_prompt,
        "scene_prompt_version": PROMPT_VERSION_S2V,
    }]
    candidate["w5_generated_at"] = datetime.now().isoformat(timespec="seconds")


def run_w5(episode_id: str, candidate_id: str | None = None,
          only_scene: str | None = None) -> None:
    cfg_all = load_config()
    cfg = cfg_all.get(CONFIG_KEY)
    if not cfg:
        hard_stop("W5", "config", CONFIG_KEY,
                  "brak sekcji reels_motion w pipeline_config.yaml "
                  "(sekcja WSPOLNA z Rolkami FB - VLM/base_url/model)")

    try:
        data = read_candidates(episode_id)
    except FileNotFoundError as exc:
        hard_stop("W5", "candidates.json", episode_id, str(exc))
    if only_scene and not candidate_id:
        hard_stop("W5", "only_scene", only_scene, "--only-scene wymaga --candidate")

    targets = _select_candidates(data, candidate_id)
    ep_dir = episode_dir(episode_id)

    jobs: list[tuple[dict, dict]] = []
    for candidate in targets:
        for scene in candidate.get("scenes", []):
            if only_scene:
                if scene.get("id") == only_scene:
                    jobs.append((candidate, scene))
            elif clip_stale(scene, ep_dir, candidate["id"]):
                jobs.append((candidate, scene))
    if only_scene and not jobs:
        hard_stop("W5", "only_scene", only_scene, "nie znaleziono takiej sceny u kandydata")

    missing_img = [f"{c['id']}/{s['id']}" for c, s in jobs
                   if not (ep_dir / scene_keyframe_rel(c["id"], s["id"])).is_file()]
    if missing_img:
        hard_stop("W5", "image_path", missing_img, "sceny bez keyframe (uruchom najpierw W3)")
    missing_dur = [f"{c['id']}/{s['id']}" for c, s in jobs if not s.get("duration_s")]
    if missing_dur:
        hard_stop("W5", "duration_s", missing_dur, "sceny bez czasu narracji (uruchom W4)")

    if not jobs:
        print("[W5] Nic do zrobienia - wszystkie sceny maja aktualne opisy "
              "(regeneracja: --candidate + --only-scene).")
        return

    print(f"[W5] Model VLM: {cfg.get('model')}, scen: {len(jobs)}")

    done = 0
    for candidate, scene in jobs:
        _prompt_for_scene(cfg, ep_dir, candidate, scene)
        candidates_path(episode_id).write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        done += 1
        print(f"[W5]   OK ({done}/{len(jobs)}) camera: {scene['clips'][0]['camera']}")

    zwolnij_ollame(cfg.get("base_url"), tag="[W5]")

    total = 0
    rendered = 0
    for candidate in targets:
        for scene in candidate.get("scenes", []):
            for clip in scene.get("clips", []):
                total += 1
                if (ep_dir / clip_video_rel(candidate["id"], clip["id"])).is_file():
                    rendered += 1
    print(f"[W5] OK - {done} scen opisanych; lacznie do W6: {total} "
          f"(wyrenderowanych juz: {rendered}).")


def main() -> None:
    parser = argparse.ArgumentParser(description="W5 - opis sceny VLM (tryb Rolki Wan Audio)")
    parser.add_argument("episode_id", help="ID odcinka")
    parser.add_argument("--candidate", default=None, help="tylko ten kandydat (np. c1)")
    parser.add_argument("--only-scene", default=None,
                        help="wymuszona regeneracja jednej sceny (wymaga --candidate)")
    args = parser.parse_args()
    try:
        run_w5(args.episode_id, candidate_id=args.candidate, only_scene=args.only_scene)
    except PipelineStopError as exc:
        print(exc, flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()