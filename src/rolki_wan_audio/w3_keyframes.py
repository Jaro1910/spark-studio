from __future__ import annotations

import argparse
import base64
import json
import sys
import time
from datetime import datetime
from pathlib import Path

import requests

from src.common.errors import PipelineStopError, hard_stop
from src.rolki_wan_audio.episodes import (
    CULTURES,
    candidates_path,
    episode_dir,
    read_candidates,
    read_settings,
    scene_keyframe_rel,
)
from src.rolki_wan_audio.w2_visuals import SERIES_STYLE

GEMINI_URL_TMPL = (
    "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
)
REQUEST_TIMEOUT_S = 180
MAX_ATTEMPTS = 3
RETRY_BACKOFF_S = 20

IMAGE_PROMPT_TAIL = (
    "Vertical 9:16 composition. Cinematic photographic realism, natural "
    "film grain, shallow depth where appropriate. No text, no letters, no "
    "watermark, no logo, no modern objects, no borders."
)

SHOT_PHRASES = {
    "wide": "Wide establishing shot.",
    "medium": "Medium shot.",
    "close": "Close-up shot.",
}


def _build_image_prompt(scene: dict, culture: str | None) -> str:
    parts = []
    if culture in CULTURES:
        parts.append(CULTURES[culture]["prompt"])
    parts.append(SERIES_STYLE)
    shot = SHOT_PHRASES.get(scene.get("shot", ""), "")
    if shot:
        parts.append(shot)
    parts.append(scene["visual_description"])
    parts.append(IMAGE_PROMPT_TAIL)
    return "\n\n".join(parts)


def _generate_image(prompt: str, api_key: str, model: str) -> bytes:
    url = GEMINI_URL_TMPL.format(model=model)
    body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "responseModalities": ["TEXT", "IMAGE"],
            "imageConfig": {"aspectRatio": "9:16"},
        },
    }
    headers = {"x-goog-api-key": api_key, "Content-Type": "application/json"}

    last_error = ""
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            resp = requests.post(url, json=body, headers=headers, timeout=REQUEST_TIMEOUT_S)
        except requests.RequestException as exc:
            last_error = f"błąd połączenia: {exc}"
            print(f"[W3G]   próba {attempt}/{MAX_ATTEMPTS}: {last_error}")
            time.sleep(RETRY_BACKOFF_S)
            continue

        if resp.status_code in (429, 500, 502, 503):
            last_error = f"HTTP {resp.status_code}: {resp.text[:300]}"
            print(f"[W3G]   próba {attempt}/{MAX_ATTEMPTS}: {last_error} — czekam {RETRY_BACKOFF_S}s")
            time.sleep(RETRY_BACKOFF_S)
            continue
        if resp.status_code in (400, 401, 403, 404):
            hard_stop("W3G", "gemini_api", resp.status_code,
                      f"API odrzuciło żądanie (klucz/model/limity?): {resp.text[:600]}")
        if resp.status_code != 200:
            last_error = f"HTTP {resp.status_code}: {resp.text[:300]}"
            time.sleep(RETRY_BACKOFF_S)
            continue

        data = resp.json()
        for cand in data.get("candidates", []):
            for part in (cand.get("content") or {}).get("parts", []):
                blob = part.get("inlineData") or part.get("inline_data")
                if blob and blob.get("data"):
                    return base64.b64decode(blob["data"])
        feedback = json.dumps(
            data.get("promptFeedback") or data.get("candidates", [{}])[0].get("finishReason", data),
            ensure_ascii=False,
        )[:600]
        hard_stop("W3G", "gemini_response", feedback,
                  "odpowiedź 200 bez obrazu — najpewniej filtr safety odrzucił prompt; "
                  "zregeneruj opis sceny w W2 (łagodniejszy) i spróbuj ponownie")

    hard_stop("W3G", "gemini_api", last_error,
              f"brak odpowiedzi po {MAX_ATTEMPTS} próbach")
    raise AssertionError("unreachable")


def _keyframe_present(ep_dir: Path, candidate_id: str, scene: dict) -> bool:
    return (ep_dir / scene_keyframe_rel(candidate_id, scene["id"])).is_file()


def _select_candidates(data: dict, candidate_id: str | None) -> list[dict]:
    cands = data.get("candidates", [])
    if candidate_id:
        chosen = [c for c in cands if c.get("id") == candidate_id]
        if not chosen:
            hard_stop("W3G", "candidate_id", candidate_id,
                      f"brak kandydata o tym id (są: {[c.get('id') for c in cands]})")
        return chosen
    approved = [c for c in cands if c.get("production_status") == "approved"]
    if not approved:
        hard_stop("W3G", "production_status", "approved",
                  "żaden kandydat nie jest zatwierdzony — zatwierdź w karcie W1 "
                  "(albo podaj --candidate)")
    return approved


def run_r3(
    episode_id: str,
    candidate_id: str | None = None,
    only_scene: str | None = None,
) -> None:
    settings = read_settings()
    api_key = (settings.get("api_key") or "").strip()
    model = (settings.get("model") or "gemini-2.5-flash-image").strip()
    delay_s = float(settings.get("delay_s") or 8)
    if not api_key:
        hard_stop("W3G", "api_key", None,
                  "brak klucza API — wpisz go w karcie W3 (tryb Gemini, Ustawienia "
                  "Google API); klucz z aistudio.google.com -> 'Get API key'")

    try:
        data = read_candidates(episode_id)
    except FileNotFoundError as exc:
        hard_stop("W3G", "candidates.json", episode_id, str(exc))

    if only_scene and not candidate_id:
        hard_stop("W3G", "only_scene", only_scene, "--only-scene wymaga --candidate")

    targets = _select_candidates(data, candidate_id)
    culture = data.get("culture")
    ep_dir = episode_dir(episode_id)

    jobs: list[tuple[dict, dict]] = []
    for candidate in targets:
        for scene in candidate.get("scenes", []):
            if only_scene:
                if scene.get("id") == only_scene:
                    jobs.append((candidate, scene))
            elif not _keyframe_present(ep_dir, candidate["id"], scene):
                jobs.append((candidate, scene))
    if only_scene and not jobs:
        hard_stop("W3G", "only_scene", only_scene, "nie znaleziono takiej sceny u kandydata")

    missing_desc = [f"{c['id']}/{s['id']}" for c, s in jobs if not s.get("visual_description")]
    if missing_desc:
        hard_stop("W3G", "visual_description", missing_desc,
                  "sceny bez opisu graficznego — uruchom najpierw W2")

    total = len(jobs)
    if total == 0:
        print("[W3G] Nic do zrobienia — wszystkie sceny mają już keyframes "
              "(regeneracja: --candidate + --only-scene).")
        return
    print(f"[W3G] Model: {model}, scen do wygenerowania: {total}, "
          f"opóźnienie między zapytaniami: {delay_s:g}s")

    done = 0
    for candidate, scene in jobs:
        prompt = _build_image_prompt(scene, culture)
        print(f"[W3G] {candidate['id']}/{scene['id']} [{scene.get('shot')}] -> Gemini...")
        png = _generate_image(prompt, api_key, model)

        rel = scene_keyframe_rel(candidate["id"], scene["id"])
        out_file = ep_dir / rel
        out_file.parent.mkdir(parents=True, exist_ok=True)
        out_file.write_bytes(png)
        candidate["w3g_generated_at"] = datetime.now().isoformat(timespec="seconds")

        candidates_path(episode_id).write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        done += 1
        print(f"[W3G]   OK ({done}/{total}) -> {rel} ({len(png) // 1024} KB)")
        if done < total and delay_s > 0:
            time.sleep(delay_s)

    print(f"[W3G] OK — {done} keyframes zapisanych, candidates.json zaktualizowany.")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="W3G — keyframes Gemini (tryb Rolki Wan Audio)")
    parser.add_argument("episode_id", help="ID odcinka Wan Audio")
    parser.add_argument("--candidate", default=None, help="tylko ten kandydat (np. c1)")
    parser.add_argument("--only-scene", default=None,
                        help="wymuszona regeneracja jednej sceny (wymaga --candidate)")
    args = parser.parse_args()
    try:
        run_r3(args.episode_id, candidate_id=args.candidate, only_scene=args.only_scene)
    except PipelineStopError as exc:
        print(exc, flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
