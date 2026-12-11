from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

import requests

from src.common.config import load_config
from src.common.errors import PipelineStopError, hard_stop
from src.api_video.episodes import episode_dir, read_candidates, read_episode

CONFIG_KEY = "api_video_generate"

PROVIDERS = {
    "gemini": {
        "base_url": "https://generativelanguage.googleapis.com/v1beta",
        "model": "veo-3.1-generate-preview",
        "auth_header": "x-goog-api-key",
        "allowed_durations": [4, 6, 8],
        "max_duration_s": 8,
    },
    "fal": {
        "base_url": "https://queue.fal.run",
        "model": "fal-ai/kling-video/v2.5-turbo/pro/text-to-video",
        "auth_header": "Authorization",
        "auth_prefix": "Key ",
        "allowed_durations": [],
        "max_duration_s": 30,
    },
}

FAL_VIDEO_MODELS = [
    ("fal-ai/kling-video/v2.5-turbo/pro/text-to-video", "Kling 2.5 Turbo Pro", False),
    ("fal-ai/kling-video/v2.5-turbo/pro/image-to-video", "Kling 2.5 Turbo Pro (i2v)", False),
    ("fal-ai/minimax/hailuo-02/standard/text-to-video", "MiniMax Hailuo 02", False),
    ("fal-ai/veo3", "Google Veo 3 (natywne audio)", True),
    ("fal-ai/veo3/fast", "Google Veo 3 Fast (natywne audio)", True),
    ("fal-ai/wan-25-preview/text-to-video", "Wan 2.5 (natywne audio)", True),
    ("fal-ai/bytedance/seedance/v1/pro/text-to-video", "Seedance 1 Pro", False),
]

DEFAULTS = {
    "provider": "gemini",
    "api_key": "",
    "base_url": "",
    "model": "",
    "aspect_ratio": "9:16",
    "resolution": "1080p",
    "negative_prompt": "",
    "poll_interval_s": 5,
    "poll_timeout_s": 900,
}


def build_config(cfg: dict, episode_state: dict | None = None) -> dict:
    section = cfg.get(CONFIG_KEY) or {}
    merged = dict(DEFAULTS)
    merged.update({k: v for k, v in section.items() if v is not None})

    st = episode_state or {}
    if st.get("gen_provider"):
        merged["provider"] = st["gen_provider"]
    if st.get("gen_model"):
        merged["model"] = st["gen_model"]

    provider = merged["provider"]
    if provider not in PROVIDERS:
        hard_stop("A6", "provider", provider,
                  f"nieznany dostawca; dostepne: {sorted(PROVIDERS)}")
    prov = PROVIDERS[provider]
    merged["base_url"] = (merged["base_url"] or prov["base_url"]).rstrip("/")
    merged["model"] = merged["model"] or prov["model"]
    merged["auth_header"] = prov["auth_header"]
    merged["auth_prefix"] = prov.get("auth_prefix", "")
    merged["max_duration_s"] = prov["max_duration_s"]
    merged["allowed_durations"] = prov["allowed_durations"]

    env_var = "FAL_KEY" if provider == "fal" else "GEMINI_API_KEY"
    if not merged["api_key"]:
        merged["api_key"] = os.environ.get(env_var, "")
    if not merged["api_key"]:
        hard_stop("A6", "api_key", "(puste)",
                  f"brak klucza API — ustaw api_video_generate.api_key w configu "
                  f"albo zmienna srodowiskowa {env_var}")
    return merged


def _fal_headers(gcfg: dict) -> dict:
    return {
        "Content-Type": "application/json",
        gcfg["auth_header"]: gcfg["auth_prefix"] + gcfg["api_key"],
    }


def _submit_fal(gcfg: dict, prompt: str, duration_s: int) -> tuple[str, str]:
    model_id = gcfg["model"]
    payload: dict[str, Any] = {
        "prompt": prompt,
        "duration": duration_s,
        "aspect_ratio": gcfg["aspect_ratio"],
    }
    if gcfg.get("negative_prompt"):
        payload["negative_prompt"] = gcfg["negative_prompt"]

    resp = requests.post(f"{gcfg['base_url']}/{model_id}",
                         headers=_fal_headers(gcfg), json=payload, timeout=120)
    if resp.status_code not in (200, 201):
        hard_stop("A6", "submit", resp.status_code,
                  f"fal.ai odrzucilo zlecenie ({model_id}): {resp.text[:800]}")
    data = resp.json()
    request_id = data.get("request_id") or data.get("requestId")
    if not request_id:
        hard_stop("A6", "submit", resp.text[:400],
                  "odpowiedz fal.ai nie zawiera request_id")
    return request_id, model_id


def _poll_fal(gcfg: dict, request_id: str, model_id: str, tag: str, log=print) -> dict:
    status_url = f"{gcfg['base_url']}/{model_id}/requests/{request_id}/status"
    result_url = f"{gcfg['base_url']}/{model_id}/requests/{request_id}"
    deadline = time.time() + float(gcfg["poll_timeout_s"])
    started = time.time()
    last_log = 0.0
    while time.time() < deadline:
        r = requests.get(status_url, headers=_fal_headers(gcfg), timeout=60)
        if r.status_code != 200:
            hard_stop("A6", "poll", r.status_code,
                      f"odpytanie o status nie powiodlo sie: {r.text[:500]}")
        st = r.json().get("status", "")
        if st == "COMPLETED":
            rr = requests.get(result_url, headers=_fal_headers(gcfg), timeout=120)
            if rr.status_code != 200:
                hard_stop("A6", "result", rr.status_code,
                          f"nie udalo sie pobrac wyniku: {rr.text[:500]}")
            return rr.json()
        if st in ("FAILED", "ERROR", "CANCELLED"):
            hard_stop("A6", "generation", st,
                      f"fal.ai zglosilo niepowodzenie: {r.text[:600]}")
        elapsed = time.time() - started
        if elapsed - last_log >= 30:
            last_log = elapsed
            log(f"{tag} ...generuje ({elapsed / 60:.1f} min, status {st})", flush=True)
        time.sleep(float(gcfg["poll_interval_s"]))
    hard_stop("A6", "poll_timeout_s", gcfg["poll_timeout_s"],
              "przekroczono limit czekania na wynik")


def _save_fal_video(gcfg: dict, result: dict, dst: Path) -> None:
    video = result.get("video") or {}
    url = video.get("url") if isinstance(video, dict) else None
    if not url:
        videos = result.get("videos") or []
        if videos and isinstance(videos[0], dict):
            url = videos[0].get("url")
    if not url:
        hard_stop("A6", "result", json.dumps(result)[:600],
                  "odpowiedz fal.ai nie zawiera url wygenerowanego wideo")
    dst.parent.mkdir(parents=True, exist_ok=True)
    r = requests.get(url, timeout=600, stream=True)
    if r.status_code != 200:
        hard_stop("A6", "download", r.status_code, f"nie udalo sie pobrac {url}")
    with open(dst, "wb") as f:
        for chunk in r.iter_content(chunk_size=1 << 20):
            f.write(chunk)


def pick_duration(scene_duration_s: float, allowed: list[int]) -> int:
    if not allowed:
        import math as _m
        return max(1, _m.ceil(scene_duration_s))
    for d in sorted(allowed):
        if scene_duration_s <= d:
            return d
    return max(allowed)


def _submit_gemini(gcfg: dict, prompt: str, duration_s: int) -> str:
    url = f"{gcfg['base_url']}/models/{gcfg['model']}:predictLongRunning"
    params: dict[str, Any] = {
        "aspectRatio": gcfg["aspect_ratio"],
        "durationSeconds": duration_s,
    }
    if gcfg.get("resolution"):
        params["resolution"] = gcfg["resolution"]
    if gcfg.get("negative_prompt"):
        params["negativePrompt"] = gcfg["negative_prompt"]

    resp = requests.post(
        url,
        headers={"Content-Type": "application/json",
                 gcfg["auth_header"]: gcfg["api_key"]},
        json={"instances": [{"prompt": prompt}], "parameters": params},
        timeout=120,
    )
    if resp.status_code != 200:
        hard_stop("A6", "submit", resp.status_code,
                  f"API odrzucilo zlecenie: {resp.text[:800]}")
    name = resp.json().get("name")
    if not name:
        hard_stop("A6", "submit", resp.text[:400],
                  "odpowiedz nie zawiera pola 'name' (identyfikator operacji)")
    return name


def _poll_gemini(gcfg: dict, operation_name: str, tag: str, log=print) -> dict:
    url = f"{gcfg['base_url']}/{operation_name}"
    deadline = time.time() + float(gcfg["poll_timeout_s"])
    started = time.time()
    last_log = 0.0
    while time.time() < deadline:
        resp = requests.get(url, headers={gcfg["auth_header"]: gcfg["api_key"]},
                            timeout=60)
        if resp.status_code != 200:
            hard_stop("A6", "poll", resp.status_code,
                      f"odpytanie o wynik nie powiodlo sie: {resp.text[:500]}")
        data = resp.json()
        if data.get("done"):
            if "error" in data:
                hard_stop("A6", "generation", json.dumps(data["error"])[:500],
                          "API zglosilo blad generacji")
            return data.get("response", {})
        elapsed = time.time() - started
        if elapsed - last_log >= 30:
            last_log = elapsed
            log(f"{tag} ...generuje ({elapsed / 60:.1f} min)", flush=True)
        time.sleep(float(gcfg["poll_interval_s"]))
    hard_stop("A6", "poll_timeout_s", gcfg["poll_timeout_s"],
              "przekroczono limit czekania na wynik generacji")


def _save_gemini_video(gcfg: dict, response: dict, dst: Path) -> None:
    videos = (response.get("generateVideoResponse", {}).get("generatedSamples")
              or response.get("generatedVideos")
              or response.get("videos")
              or [])
    if not videos:
        hard_stop("A6", "response", json.dumps(response)[:600],
                  "odpowiedz nie zawiera wygenerowanego wideo")

    first = videos[0]
    video = first.get("video", first)
    dst.parent.mkdir(parents=True, exist_ok=True)

    b64 = video.get("videoBytes") or video.get("bytesBase64Encoded")
    if b64:
        dst.write_bytes(base64.b64decode(b64))
        return

    uri = video.get("uri") or video.get("gcsUri")
    if not uri:
        hard_stop("A6", "response", json.dumps(first)[:600],
                  "brak zarowno videoBytes jak i uri w odpowiedzi")
    r = requests.get(uri, headers={gcfg["auth_header"]: gcfg["api_key"]},
                     timeout=600, stream=True)
    if r.status_code != 200:
        hard_stop("A6", "download", r.status_code,
                  f"nie udalo sie pobrac wideo z {uri}: {r.text[:300]}")
    with open(dst, "wb") as f:
        for chunk in r.iter_content(chunk_size=1 << 20):
            f.write(chunk)


def _select_candidates(data: dict, candidate_id: str | None) -> list[dict]:
    cands = data.get("candidates", [])
    if candidate_id:
        chosen = [c for c in cands if c.get("id") == candidate_id]
        if not chosen:
            hard_stop("A6", "candidate_id", candidate_id, "brak kandydata o tym id")
        return chosen
    approved = [c for c in cands if c.get("production_status") == "approved"]
    if not approved:
        hard_stop("A6", "production_status", "approved",
                  "zaden kandydat nie jest zatwierdzony")
    return approved


def run_a6(episode_id: str, candidate_id: str | None = None,
           only_scene: str | None = None, max_scenes: int | None = None,
           resume: bool = True) -> None:
    cfg = load_config()
    g = build_config(cfg, episode_state=read_episode(episode_id))
    ep_dir = episode_dir(episode_id)
    tag = "[A6]"

    print(f"{tag} {g['provider']} / {g['model']} | {g['aspect_ratio']} "
          f"{g['resolution']} | limit sceny: {g['max_duration_s']}s", flush=True)

    data = read_candidates(episode_id)
    made = skipped = 0
    for candidate in _select_candidates(data, candidate_id):
        for scene in candidate.get("scenes", []):
            if only_scene and scene.get("id") != only_scene:
                continue
            scene_tag = f'{candidate["id"]}/{scene["id"]}'
            out = ep_dir / "clips" / candidate["id"] / f'{scene["id"]}.mp4'

            if resume and out.is_file() and out.stat().st_size > 0:
                print(f"{tag} {scene_tag}: juz istnieje, pomijam")
                skipped += 1
                continue

            prompt = str(scene.get("video_prompt") or "").strip()
            if not prompt:
                hard_stop("A6", "video_prompt", scene_tag,
                          "scena nie ma promptu — uruchom A5")

            duration = float(scene.get("duration_s") or 0)
            if duration > g["max_duration_s"]:
                hard_stop(
                    "A6", "duration_s", duration,
                    f"{scene_tag}: scena trwa {duration:.1f}s, a {g['provider']} "
                    f"generuje max {g['max_duration_s']}s w jednym wywolaniu. "
                    "Podziel scene w A1 (krotsze sceny) albo uzyj modelu bez "
                    "tego limitu."
                )

            billed = pick_duration(duration, g["allowed_durations"])
            print(f"{tag} {scene_tag}: zlecam — scena {duration:.1f}s, "
                  f"generuje {billed}s (rozliczenie per sekunde)...", flush=True)
            if g["provider"] == "fal":
                req_id, model_id = _submit_fal(g, prompt, billed)
                result = _poll_fal(g, req_id, model_id, tag)
                _save_fal_video(g, result, out)
            else:
                op = _submit_gemini(g, prompt, billed)
                response = _poll_gemini(g, op, tag)
                _save_gemini_video(g, response, out)
            print(f"{tag} {scene_tag}: gotowe -> {out.name}", flush=True)

            made += 1
            if max_scenes is not None and made >= max_scenes:
                print(f"{tag} osiagnieto limit --max-scenes={max_scenes}.")
                return

    skip_msg = f", pominieto {skipped}" if resume else ""
    print(f"{tag} gotowe — wygenerowano {made} scen{skip_msg}.", flush=True)


def main() -> None:
    if not hasattr(sys.stdout, "reconfigure"):
        import io
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(description="A6 — generacja przez API (tryb API Video)")
    parser.add_argument("episode_id", nargs="?")
    parser.add_argument("--candidate", default=None)
    parser.add_argument("--only-scene", default=None)
    parser.add_argument("--max-scenes", type=int, default=None)
    parser.add_argument("--no-resume", action="store_true")
    parser.add_argument("--list-models", action="store_true",
                        help="wypisz katalog modeli wideo fal.ai i zakoncz")
    args = parser.parse_args()
    if args.list_models:
        print("Modele wideo fal.ai (do api_video_generate.model):\n")
        for mid, desc, audio in FAL_VIDEO_MODELS:
            mark = "AUDIO" if audio else "  -  "
            print(f"  [{mark}] {mid}\n          {desc}")
        print("\nPelny katalog: https://fal.ai/models (filtr: video)")
        return
    try:
        run_a6(args.episode_id, candidate_id=args.candidate,
               only_scene=args.only_scene, max_scenes=args.max_scenes,
               resume=not args.no_resume)
    except PipelineStopError as exc:
        print(exc, flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
