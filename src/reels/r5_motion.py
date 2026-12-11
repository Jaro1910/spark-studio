from __future__ import annotations

import argparse
import base64
import json
import math
import re
import sys
from datetime import datetime
from pathlib import Path

import requests

from src.common import backends
from src.common.config import load_config
from src.common.errors import PipelineStopError, hard_stop
from src.reels.episodes import (
    candidates_path,
    clip_video_rel,
    episode_dir,
    read_candidates,
    scene_keyframe_rel,
)

CONFIG_KEY = "reels_motion"
DEBUG_DUMP_DIR = Path("debug_dumps") / "r5_motion"

CAMERA_PHRASES: dict[str, str] = {
    "minimal-drift": "The camera makes a gentle handheld drift while keeping the man centered.",
    "slow push-in": "The camera slowly pushes toward his face with a smooth, steady move.",
    "gentle pan left": "The camera gently pans left, revealing more of the living firelit setting.",
    "gentle pan right": "The camera gently pans right, revealing more of the living firelit setting.",
}

CAMERA_ALIASY: dict[str, str] = {"locked-off": "minimal-drift"}


def kamera_klucz(nazwa: str | None) -> str | None:
    if nazwa in CAMERA_PHRASES:
        return nazwa
    return CAMERA_ALIASY.get(nazwa)

TEXTURE_BLOCK = (
    "Photographic live-action, natural film grain, stable exposure."
)

BODY_WORDS_MIN = 70
BODY_WORDS_MAX = 170
PROMPT_VERSION = 3

_LEGACY_R5_SYSTEM_PROMPT = (
    "You are a motion director writing image-to-video prompts for LTX-2 "
    "i2v. The keyframe is ALWAYS the same subject: an old Slavic storyteller "
    "sitting (or crouching/standing) by a campfire at night, telling a story. "
    "The shot must stay recognizably the SAME for the whole clip — same "
    "place, same man, same clothes. His POSE, however, is allowed to live: "
    "he settles, breathes, shifts his weight a little. You are describing "
    "a living take, not an animated photograph.\n\n"
    "WHAT THE TEXT IS FOR. The mouth is driven by the ACTUAL AUDIO of the "
    "scene, not by your words — the engine reads the voice track and moves "
    "the lips itself. One clear sentence that he is speaking is therefore "
    "enough. Everything else you write must describe MOTION THAT IS "
    "VISIBLE: how the head settles, how the chest lifts with breath, how "
    "the firelight travels over his face, how the surroundings stir, how "
    "the camera drifts. A body that only describes a mouth leaves the "
    "engine nothing to animate and it returns a photograph.\n\n"
    "THE MAN (this is the body's core):\n"
    "- The FIRST sentence MUST be exactly: person in frame says '<the words "
    "listed for that clip>' — SINGLE quotes around the words (never double "
    "quotes, they break the JSON).\n"
    "- Then keep describing his SPEAKING: his lips and mouth move clearly "
    "and continuously forming the words, his jaw opens and closes, natural "
    "lip movement throughout. His head stays mostly steady, with only "
    "very slight, slow, smooth motion — a gentle occasional tilt or "
    "settle, never quick, never repeated jerks, never turning side to "
    "side. His gaze rests calm and steady, mostly toward the fire or the "
    "listener; it rests calm. Calm grave expression. Describe these "
    "visible movements CONCRETELY — the settle of the head, the lift of "
    "the chest, the blink, the shift of light — because they are what "
    "the engine actually has to draw.\n"
    "- His BODY IS ALIVE BUT MINIMAL — you are animating a person, not a "
    "photograph. "
    "He breathes visibly, his chest rises and falls, his shoulders settle "
    "slightly as he speaks, he blinks, his weight shifts a fraction. His "
    "hands rest where they are and only stir faintly — no waving and no "
    "gestures (the model renders moving hands badly), but they are not "
    "carved from stone either. He stays seated where he is, keeps his "
    "grave calm face and holds his attention on the fire. Every movement "
    "is small, slow, smooth and deliberate. Write these small movements "
    "EXPLICITLY — a body whose movement is not described comes out as a "
    "photograph with a moving mouth.\n\n"
    "CAMERA — keep it to ONE short clause, not a sentence of its own focus: "
    "a very slow subtle push-in, a barely perceptible drift, or a gentle "
    "slight pan. The camera ALWAYS has at least the faintest life in it, so "
    "the clause always names a movement, however small. Do "
    "NOT build the clip around the camera. Put the camera phrase in the JSON "
    "camera field; in the body it is at most a trailing half-sentence.\n\n"
    "ENVIRONMENT — ONE short sentence, kept GENERAL: say that the "
    "surroundings carry subtle, gentle ambient motion in keeping with what "
    "is already visible in the frame, and that the light shifts softly on "
    "him. Do NOT enumerate effects, do NOT name individual elements one by "
    "one, do NOT spend more than one sentence here — a single general "
    "sentence is exactly what is wanted. The scene stays calm; nothing in "
    "the surroundings moves fast, and nothing new enters the frame.\n\n"
    "Continuity across a scene's clips: the man keeps talking without break "
    "(his mouth never goes still between clips), same calm camera. Every "
    "element gets an affirmative state; no negations inside the spoken "
    "words, no 'or', no alternatives, no questions.\n\n"
    "Body shape (the opening carries the most weight, so speech goes first "
    "and gets the most words):\n"
    "- FIRST sentence: person in frame says '<the clip's words>'.\n"
    "- ONE sentence: his lips and mouth move as he speaks, jaw working.\n"
    "- NEXT 4-6 sentences: VISIBLE MOTION — quiet breathing that lifts "
    "his chest and shoulders, an occasional blink, a slow settle of the "
    "head, weight shifting a fraction, hands resting but faintly alive, "
    "firelight moving across his face.\n"
    "- THEN one short camera note.\n"
    "- LAST one short general sentence about subtle ambient motion around "
    "him and softly shifting light.\n"
    "- EVERY sentence of the body must name something that MOVES: a breath, "
    "a blink, a settle of the head, a shift of weight, light travelling, "
    "smoke rising, the camera drifting. If a sentence describes only how "
    "things ARE, rewrite it so it describes how they CHANGE during the "
    "clip. The engine animates what you describe as moving and nothing "
    "else.\n"
    "- The body MUST begin with the exact words: person in frame says "
    "'<the clip's words>'. Without that opening the clip is rejected.\n"
    "- 120-180 words per body, the majority about VISIBLE MOTION rather "
    "than about the mouth. The "
    "clip covers a WHOLE scene (usually 7-12 seconds), so the body must "
    "have enough substance to carry that length — a body too short for the "
    "duration leaves the shot underdescribed.\n\n"
    "You respond with a SINGLE valid JSON object and nothing else — no "
    "markdown fences, no commentary."
)

R5_SYSTEM_PROMPT = (
    "You write image-to-video prompts for LTX-2.3. Follow the official LTX "
    "prompting style: one flowing paragraph, literal and precise, describing "
    "the shot chronologically like a cinematographer. The attached keyframe "
    "defines the old Slavic storyteller, his clothing, pose, campfire and "
    "location; preserve that identity and composition.\n\n"
    "Begin directly with the main visible action. Describe a calm living "
    "performance: natural breathing, one blink, a small head or shoulder "
    "adjustment, while his lips remain gently closed and relaxed and his jaw "
    "stays at rest throughout the shot. He is listening or reflecting, not "
    "speaking. Do not quote dialogue or describe any mouth movement. Then "
    "describe concrete environmental motion already supported by the image: "
    "flames changing shape, smoke curling upward, embers lifting, nearby "
    "foliage or fabric responding gently, and firelight shifting across the "
    "man and ground. Use only elements visible or strongly implied by the "
    "keyframe.\n\n"
    "Choose exactly one camera move from the allowed camera field. The move "
    "must be smooth and readable throughout the shot, not almost static. Do "
    "not mention cuts, transitions, alternative actions, sudden gestures or "
    "new objects. Use affirmative descriptions instead of lists of things "
    "to avoid. Keep the motion physically coherent and moderate: the person, "
    "environment and camera move at compatible speeds. End with evolving "
    "lighting, depth of field and photographic texture.\n\n"
    "Write 80-150 English words in the motion field. Inspect the image and "
    "describe one specific continuous take. The camera movement is added by "
    "code, so do not repeat it in the motion field.\n\n"
    "Respond with a single valid JSON object and nothing else."
)


def _split_narration(text: str, n: int) -> list[str]:
    words = (text or "").split()
    if n <= 1 or len(words) <= 1:
        return [text or ""] + [""] * (n - 1)
    per = len(words) / n
    parts: list[str] = []
    for i in range(n):
        lo = round(i * per)
        hi = round((i + 1) * per) if i < n - 1 else len(words)
        parts.append(" ".join(words[lo:hi]))
    return parts


def _build_scene_prompt(scene: dict, clips_plan: list[dict]) -> str:
    cameras = ", ".join(f'"{c}"' for c in CAMERA_PHRASES)
    clip_lines = []
    for clip in clips_plan:
        clip_lines.append(
            f'- index {clip["index"]} | clip length: {clip["duration_s"]}s | '
            + ("starts from this exact keyframe"
               if clip["index"] == 1
               else "continues seamlessly from the last frame of the previous clip")
        )
    return (
        "SCENE (the attached image is the storyteller keyframe for this "
        "scene):\n"
        f'Mood and performance: '
        f'{scene.get("tts_tone") or scene.get("tone") or "calm, steady"}\n'
        f'Scene intent: '
        f'{scene.get("scene_intent") or "the storyteller continues his tale"}\n\n'
        f"This scene is split into {len(clips_plan)} clip(s) forming ONE "
        "continuous shot — each clip continues where the previous one "
        "stopped, so together they must read as a single unbroken take. "
        "Generate these clips:\n"
        + "\n".join(clip_lines) + "\n\n"
        "For EVERY clip return a chronological motion prompt following the "
        "system rules. Start with the storyteller's visible action, not with "
        "a description of the static image. Keep his lips gently closed and "
        "his jaw at rest while the rest of the shot remains alive. "
        "Because the clips form one continuous take, describe the SAME "
        "subject, weather, light and palette in every clip — only the "
        "ambient beat may progress (e.g. smoke that keeps rising, wind "
        "that settles). Never introduce anything new in a later clip.\n"
        f"Pick the camera for each clip from exactly [{cameras}]. Keep the "
        "camera CONSISTENT across clips of one scene (a move started in "
        "clip 1 continues in clip 2). Choose the move that serves the "
        "intent; do not default to the stillest option.\n\n"
        "Respond with ONE JSON object, schema:\n"
        "{\n"
        '  "clips": [\n'
        '    {"index": int (as listed above),\n'
        '     "camera": str,\n'
        '     "motion": str}, ...\n'
        "  ]\n"
        "}\n"
        "Include EVERY listed index exactly once."
    )


def _vlm_chat(cfg: dict, system: str, prompt: str, image_path: Path) -> str:
    if backends.is_api("text"):
        return backends.chat(prompt, system, dict(cfg.get("options") or {}), float(cfg.get("request_timeout_s", 600)),
                             images=[image_path], phase="R5")[0]
    base_url = (cfg.get("base_url") or "http://localhost:11434").rstrip("/")
    model = cfg.get("model") or ""
    if not model:
        hard_stop("R5", "reels_motion.model", model,
                  "brak modelu VLM w configu (sekcja reels_motion)")
    timeout_s = int(cfg.get("request_timeout_s", 600))
    options = dict(cfg.get("options") or {})
    body: dict = {
        "model": model,
        "stream": False,
        "keep_alive": cfg.get("keep_alive", "10m"),
        "options": options,
        "messages": [
            {"role": "system", "content": system},
            {
                "role": "user",
                "content": prompt,
                "images": [base64.b64encode(image_path.read_bytes()).decode("ascii")],
            },
        ],
    }
    if not model.startswith("gemma4"):
        body["format"] = "json"
    try:
        resp = requests.post(f"{base_url}/api/chat", json=body, timeout=timeout_s)
    except requests.RequestException as exc:
        hard_stop("R5", "ollama", base_url, f"błąd połączenia z Ollamą: {exc}")
    if resp.status_code != 200:
        hard_stop("R5", "ollama", resp.status_code,
                  f"Ollama odrzuciła żądanie: {resp.text[:600]}")
    data = resp.json()
    return ((data.get("message") or {}).get("content")) or ""


def _extract_json_object(raw: str) -> str:
    text = raw.strip()
    if text.startswith("```"):
        first_newline = text.find("\n")
        if first_newline != -1:
            text = text[first_newline + 1 :]
        if text.rstrip().endswith("```"):
            text = text.rstrip()[:-3]
        text = text.strip()
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return text
    return text[start : end + 1]


def _repair_inner_quotes(text: str) -> str:
    out: list[str] = []
    in_str = False
    n = len(text)
    for i, ch in enumerate(text):
        if ch == '"' and (i == 0 or text[i - 1] != "\\"):
            if not in_str:
                in_str = True
                out.append(ch)
                continue
            j = i + 1
            while j < n and text[j] in " \t\r\n":
                j += 1
            nxt = text[j] if j < n else ""
            if nxt in ":}]" or nxt == "":
                in_str = False
                out.append(ch)
                continue
            if nxt == ",":
                k = j + 1
                while k < n and text[k] in " \t\r\n":
                    k += 1
                after = text[k] if k < n else ""
                if after in '"{[' or after == "":
                    in_str = False
                    out.append(ch)
                    continue
                out.append("'")
                continue
            out.append("'")
            continue
        out.append(ch)
    return "".join(out)


def _dump_raw(raw: str) -> Path:
    DEBUG_DUMP_DIR.mkdir(parents=True, exist_ok=True)
    path = DEBUG_DUMP_DIR / f"r5_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"
    path.write_text(raw, encoding="utf-8")
    return path


def plan_clips(scene: dict, segment_max_s: float) -> list[dict]:
    duration = float(scene["duration_s"])
    n = max(1, math.ceil(duration / segment_max_s))

    clips: list[dict] = []
    allocated = 0.0
    for i in range(1, n + 1):
        dur = round(duration - allocated, 2) if i == n else round(duration / n, 2)
        allocated = round(allocated + dur, 2)
        clips.append({
            "id": f'{scene["id"]}_c{i}',
            "index": i,
            "duration_s": dur,
        })
    return clips


def clips_stale(scene: dict, segment_max_s: float, ep_dir: Path | None = None,
                candidate_id: str | None = None) -> bool:
    clips = scene.get("clips")
    if not isinstance(clips, list) or not clips:
        return True
    if any(not c.get("motion_prompt") for c in clips):
        return True
    if any(c.get("motion_prompt_version") != PROMPT_VERSION for c in clips):
        return True
    if any("performs one" in (c.get("motion_prompt") or "").lower()
           or "material textures stay sharp" in (c.get("motion_prompt") or "").lower()
           for c in clips):
        return True
    if any(len((c.get("motion_prompt") or "").split()) < BODY_WORDS_MIN for c in clips):
        return True
    _martwe = ("camera locked off, still", "hands and torso still",
               "torso stay relaxed and steady")
    if any(z in (c.get("motion_prompt") or "").lower()
           for c in clips for z in _martwe):
        return True
    duration = float(scene.get("duration_s") or 0)
    expected_n = max(1, math.ceil(duration / segment_max_s))
    if len(clips) != expected_n:
        return True
    total = round(sum(float(c.get("duration_s") or 0) for c in clips), 2)
    if abs(total - round(duration, 2)) > 0.05:
        return True
    if ep_dir is not None and candidate_id:
        if not (ep_dir / scene_keyframe_rel(candidate_id, scene["id"])).is_file():
            return True
    return False


def validate_r5(data: dict, expected_indices: list[int]) -> list[str]:
    errors: list[str] = []
    clips = data.get("clips") if isinstance(data, dict) else None
    if not isinstance(clips, list):
        return ["brak clips[] w odpowiedzi"]
    got: list[int] = []
    for i, clip in enumerate(clips):
        if not isinstance(clip, dict):
            errors.append(f"clips[{i}]: nie jest obiektem")
            continue
        got.append(clip.get("index"))
        if kamera_klucz(clip.get("camera")) is None:
            errors.append(
                f"clips[{i}] (index {clip.get('index')}): camera "
                f"'{clip.get('camera')}' spoza {sorted(CAMERA_PHRASES)}"
            )
        body = str(clip.get("motion", "")).strip()
        words = len(body.split())
        if not body:
            errors.append(f"clips[{i}] (index {clip.get('index')}): motion puste")
        elif not (BODY_WORDS_MIN <= words <= BODY_WORDS_MAX):
            errors.append(
                f"clips[{i}] (index {clip.get('index')}): motion {words} słów "
                f"(wymagane {BODY_WORDS_MIN}-{BODY_WORDS_MAX}, cel 80-150)"
            )
        low = body.lower()
        podejrzane = [z for z in ("static shot", "locked-off", "locked off",
                                  "motionless", "frozen", "completely still",
                                  "perfectly still", "absolutely still")
                      if z in low]
        if podejrzane:
            print(f"[R5]   UWAGA: clip {clip.get('index')} zawiera {podejrzane} "
                  f"— silnik wideo czyta to dosłownie i może zwrócić "
                  f"nieruchomy kadr. Instrukcja wymaga poprawki, bieg leci "
                  f"dalej.")
    if sorted(x for x in got if isinstance(x, int)) != sorted(expected_indices):
        errors.append(
            f"zestaw indeksów clipów nie zgadza się: oczekiwane "
            f"{sorted(expected_indices)}, otrzymane {sorted(got, key=str)}"
        )
    return errors


def zwolnij_ollame(base_url: str = "http://localhost:11434", tag: str = "") -> None:
    try:
        import requests
    except ImportError:
        return
    base = (base_url or "http://localhost:11434").rstrip("/")
    try:
        resp = requests.get(f"{base}/api/ps", timeout=5)
        if resp.status_code != 200:
            return
        modele = [m.get("name") or m.get("model")
                  for m in (resp.json().get("models") or [])]
    except Exception:
        return
    for model in [m for m in modele if m]:
        try:
            requests.post(f"{base}/api/generate",
                          json={"model": model, "keep_alive": 0}, timeout=30)
            print(f"{tag} ollama: wyladowano {model}", flush=True)
        except Exception as exc:
            print(f"{tag} ollama: nie udalo sie wyladowac {model} ({exc})",
                  flush=True)


def _select_candidates(data: dict, candidate_id: str | None) -> list[dict]:
    cands = data.get("candidates", [])
    if candidate_id:
        chosen = [c for c in cands if c.get("id") == candidate_id]
        if not chosen:
            hard_stop("R5", "candidate_id", candidate_id,
                      f"brak kandydata o tym id (są: {[c.get('id') for c in cands]})")
        return chosen
    approved = [c for c in cands if c.get("production_status") == "approved"]
    if not approved:
        hard_stop("R5", "production_status", "approved",
                  "żaden kandydat nie jest zatwierdzony — zatwierdź w karcie R1 "
                  "(albo podaj --candidate)")
    return approved


def _motion_for_scene(cfg: dict, ep_dir: Path, candidate: dict, scene: dict,
                      segment_max_s: float) -> None:
    clips = plan_clips(scene, segment_max_s)
    image_file = ep_dir / scene_keyframe_rel(candidate["id"], scene["id"])
    if not image_file.exists():
        hard_stop("R5", "image_path", str(image_file),
                  f"keyframe sceny {scene['id']} nie istnieje na dysku — "
                  "uruchom ponownie R3P")

    prompt = _build_scene_prompt(scene, clips)
    print(f"[R5] {candidate['id']}/{scene['id']} "
          f"({scene['duration_s']}s -> {len(clips)} clip/y) -> VLM...")
    raw = _vlm_chat(cfg, R5_SYSTEM_PROMPT, prompt, image_file)
    if not raw.strip():
        hard_stop("R5", "vlm_response", raw,
                  "VLM zwrócił pustą odpowiedź — problem połączenia/modelu, nie treści")
    try:
        parsed = json.loads(_extract_json_object(raw))
    except json.JSONDecodeError:
        repaired = _repair_inner_quotes(_extract_json_object(raw))
        try:
            parsed = json.loads(repaired)
        except json.JSONDecodeError as exc:
            dump = _dump_raw(raw)
            hard_stop("R5", "vlm_response", str(dump),
                      f"odpowiedź nie jest poprawnym JSON nawet po zdjęciu "
                      f"płotków/preambuły i naprawie cudzysłowów ({exc}) — "
                      f"surowiec w dumpie")
    errors = validate_r5(parsed, [c["index"] for c in clips])
    if errors:
        dump = _dump_raw(raw)
        listing = "\n  - ".join(errors)
        hard_stop("R5", "clips_json", str(dump),
                  f"JSON sparsowany, ale kontrakt złamany:\n  - {listing}")

    by_index = {c["index"]: c for c in parsed["clips"]}
    for clip in clips:
        result = by_index[clip["index"]]
        body = result["motion"].strip()
        camera = result["camera"]
        clip["camera"] = camera
        clip["motion_prompt_version"] = PROMPT_VERSION
        clip["motion_prompt"] = (
            f"{body} {CAMERA_PHRASES[kamera_klucz(camera)]} {TEXTURE_BLOCK}"
        )
    scene["clips"] = clips
    candidate["r5_generated_at"] = datetime.now().isoformat(timespec="seconds")


def run_r5(
    episode_id: str,
    candidate_id: str | None = None,
    only_scene: str | None = None,
) -> None:
    cfg_all = load_config()
    cfg = cfg_all.get(CONFIG_KEY)
    if not cfg:
        hard_stop("R5", "config", CONFIG_KEY,
                  "brak sekcji reels_motion w pipeline_config.yaml")
    segment_max_s = float(cfg.get("segment_max_s", 5.0))

    try:
        data = read_candidates(episode_id)
    except FileNotFoundError as exc:
        hard_stop("R5", "candidates.json", episode_id, str(exc))
    if only_scene and not candidate_id:
        hard_stop("R5", "only_scene", only_scene, "--only-scene wymaga --candidate")

    targets = _select_candidates(data, candidate_id)
    ep_dir = episode_dir(episode_id)

    jobs: list[tuple[dict, dict]] = []
    for candidate in targets:
        for scene in candidate.get("scenes", []):
            if only_scene:
                if scene.get("id") == only_scene:
                    jobs.append((candidate, scene))
            elif clips_stale(scene, segment_max_s, ep_dir, candidate["id"]):
                jobs.append((candidate, scene))
    if only_scene and not jobs:
        hard_stop("R5", "only_scene", only_scene, "nie znaleziono takiej sceny u kandydata")

    missing_img = [f"{c['id']}/{s['id']}" for c, s in jobs
                   if not (ep_dir / scene_keyframe_rel(c["id"], s["id"])).is_file()]
    if missing_img:
        hard_stop("R5", "image_path", missing_img,
                  "sceny bez keyframe (uruchom najpierw R3P)")
    missing_dur = [f"{c['id']}/{s['id']}" for c, s in jobs if not s.get("duration_s")]
    if missing_dur:
        hard_stop("R5", "duration_s", missing_dur,
                  "sceny bez czasu narracji — uruchom najpierw R4 "
                  "(duration_s decyduje o podziale na clipy)")

    if not jobs:
        print("[R5] Nic do zrobienia — wszystkie sceny mają aktualne clipy "
              "i motion prompty (regeneracja: --candidate + --only-scene).")
        return

    print(f"[R5] Model VLM: {cfg.get('model')}, segment_max_s: {segment_max_s:g}, "
          f"scen: {len(jobs)}")

    done = 0
    for candidate, scene in jobs:
        _motion_for_scene(cfg, ep_dir, candidate, scene, segment_max_s)
        candidates_path(episode_id).write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        done += 1
        cams = ", ".join(c["camera"] for c in scene["clips"])
        print(f"[R5]   OK ({done}/{len(jobs)}) clipy: "
              f"{len(scene['clips'])} [{cams}]")

    zwolnij_ollame(cfg.get("base_url"), tag="[R5]")

    total_clips = 0
    already_rendered = 0
    for candidate in targets:
        for scene in candidate.get("scenes", []):
            for clip in scene.get("clips", []):
                total_clips += 1
                if (ep_dir / clip_video_rel(candidate["id"], clip["id"])).is_file():
                    already_rendered += 1
    print(f"[R5] OK — {done} scen zaplanowanych; łącznie clipów do WAN: "
          f"{total_clips} (wyrenderowanych już: {already_rendered}).")


def main() -> None:
    parser = argparse.ArgumentParser(description="R5 — motion prompty VLM (tryb Rolki FB)")
    parser.add_argument("episode_id", help="ID odcinka Rolki")
    parser.add_argument("--candidate", default=None, help="tylko ten kandydat (np. c1)")
    parser.add_argument("--only-scene", default=None,
                        help="wymuszona regeneracja jednej sceny (wymaga --candidate)")
    args = parser.parse_args()
    try:
        run_r5(args.episode_id, candidate_id=args.candidate, only_scene=args.only_scene)
    except PipelineStopError as exc:
        print(exc, flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()