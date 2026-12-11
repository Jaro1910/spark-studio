from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

from src.common.config import load_config
from src.common.errors import PipelineStopError, hard_stop
from src.rolki_wan_audio.episodes import (
    candidates_path,
    episode_dir,
    read_candidates,
    read_episode,
    scene_audio_rel,
)

CONFIG_KEY = "wan_audio_tts"

REPO_ROOT = Path(__file__).resolve().parents[2]


def _resolve_voice_wav(wav: str) -> str:
    p = Path(wav)
    tried: list[Path] = [p]
    if not p.is_absolute():
        tried.append(REPO_ROOT / p)
    tried.append(REPO_ROOT / "src" / "voices" / p.name)
    for cand in tried:
        if cand.is_file():
            return str(cand)
    hard_stop("W4", "voice_wav", wav,
              "próbka klonu głosu nie istnieje — sprawdzone ścieżki: "
              + "; ".join(str(t) for t in dict.fromkeys(tried))
              + " — wybierz głos z dropdownu w karcie R4 (zapisuje "
              "src/voices/{plik}) albo popraw reels_tts.voice.wav w configu")
    raise AssertionError("unreachable")


INTENT_TONE_DEFAULT = {
    "tension": "dramatyczny",
    "revelation": "autorytatywny",
    "calm": "spokojny",
    "dread": "szeptany",
    "pride": "autorytatywny",
}


def _resolve_tone(candidate: dict, scene: dict, tts_cfg: dict,
                  tone_params: dict) -> str:
    voice_cfg = tts_cfg.get("voice", {})
    fallback = voice_cfg.get("tone") or "spokojny"

    if tts_cfg.get("use_intent_tone", False):
        intent_map = dict(INTENT_TONE_DEFAULT)
        intent_map.update(tts_cfg.get("intent_tone", {}) or {})
        tone = intent_map.get(scene.get("scene_intent", ""), fallback)
    elif tts_cfg.get("use_llm_tone", True):
        tone = str(candidate.get("tone", "")).strip() or fallback
    else:
        tone = fallback

    if tone not in tone_params:
        hard_stop("W4", "tone", tone,
                  f"ton spoza TONE_PARAMS silnika — dostępne: {sorted(tone_params)}")
    return tone


def _select_candidates(data: dict, candidate_id: str | None) -> list[dict]:
    cands = data.get("candidates", [])
    if candidate_id:
        chosen = [c for c in cands if c.get("id") == candidate_id]
        if not chosen:
            hard_stop("W4", "candidate_id", candidate_id,
                      f"brak kandydata o tym id (są: {[c.get('id') for c in cands]})")
        return chosen
    approved = [c for c in cands if c.get("production_status") == "approved"]
    if not approved:
        hard_stop("W4", "production_status", "approved",
                  "żaden kandydat nie jest zatwierdzony — zatwierdź w karcie R1 "
                  "(albo podaj --candidate)")
    return approved


def _audio_present(ep_dir: Path, candidate_id: str, scene: dict) -> bool:
    return (ep_dir / scene_audio_rel(candidate_id, scene["id"])).is_file()


_URL_PATTERN = re.compile(
    r'(https?://[^\s]+'
    r'|www\.[^\s]+'
    r'|\b[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)*'
    r'\.(?:com|co\.uk|uk|org|net|io|pl|eu|dev|app|info|site)\b(?:/[^\s]*)?)'
)


def speakable_urls(text: str) -> str:
    def spell(match: re.Match) -> str:
        url = match.group(0)
        url = re.sub(r'^https?://', '', url)
        trailing = ''
        while url and url[-1] in '.,;:!?)':
            trailing = url[-1] + trailing
            url = url[:-1]
        url = url.rstrip('/')
        url = url.replace('/', ' slash ')
        url = url.replace('.', ', dot ')
        url = url.replace('-', ' dash ').replace('_', ' underscore ')
        url = re.sub(r'\s+', ' ', url).strip()
        url = url.lstrip(', ')
        return url + trailing

    result = _URL_PATTERN.sub(spell, text)
    result = re.sub(r'(\bdot [a-z]{2,}) ?\.\s*$', r'\1', result.rstrip())
    return result


_TTS_SAMPLE_RATE = 48000


def collapse_long_pauses(
    audio,
    sample_rate: int = _TTS_SAMPLE_RATE,
    max_pause_s: float = 0.6,
    threshold_db: float = -40.0,
):
    import numpy as np

    arr = np.asarray(audio, dtype=np.float32).reshape(-1)
    if arr.size == 0:
        return arr, 0.0

    amp = 10.0 ** (threshold_db / 20.0)
    silent = np.abs(arr) < amp
    max_pause = int(sample_rate * max_pause_s)

    edges = np.flatnonzero(np.diff(silent.astype(np.int8)))
    bounds = np.concatenate(([0], edges + 1, [arr.size]))

    keep_parts = []
    trimmed = 0
    for i in range(len(bounds) - 1):
        a, b = bounds[i], bounds[i + 1]
        run = arr[a:b]
        if silent[a] and (b - a) > max_pause:
            keep_parts.append(run[:max_pause])
            trimmed += (b - a) - max_pause
        else:
            keep_parts.append(run)

    if not trimmed:
        return arr, round(arr.size / sample_rate, 2)

    out = np.concatenate(keep_parts)
    return out, round(out.size / sample_rate, 2)


def run_r4(
    episode_id: str,
    candidate_id: str | None = None,
    only_scene: str | None = None,
    voice_wav: str | None = None,
) -> None:
    from src.phases import f3_tts as tts_engine

    cfg = load_config()
    tts_cfg = cfg.get(CONFIG_KEY)
    if not tts_cfg:
        hard_stop("W4", "config", CONFIG_KEY,
                  "brak sekcji wan_audio_tts w pipeline_config.yaml")
    voice_cfg = tts_cfg.get("voice", {})
    speaker_name = voice_cfg.get("name")
    episode_voice = ""
    try:
        episode_voice = (read_episode(episode_id).get("tts_voice_wav") or "").strip()
    except FileNotFoundError as exc:
        hard_stop("W4", "episode.json", episode_id, str(exc))
    voice_source = "config"
    speaker_wav = (voice_cfg.get("wav") or "").strip() or None
    if episode_voice:
        speaker_wav, voice_source = episode_voice, "odcinek (episode.json)"
    if voice_wav and voice_wav.strip():
        speaker_wav, voice_source = voice_wav.strip(), "CLI (--voice-wav)"
    if speaker_wav:
        speaker_wav = _resolve_voice_wav(speaker_wav)
    if not speaker_name and not speaker_wav:
        hard_stop("W4", "wan_audio_tts.voice", voice_cfg,
                  "podaj voice.wav (klon głosu — priorytet) albo voice.name "
                  "(opis głosu dla VoxCPM2), albo wybierz klon w karcie R4")
    language = (tts_cfg.get("language") or "en").strip()
    cuda_device = tts_cfg.get("cuda_device", "cuda:0")
    chunk_max = int(tts_cfg.get("chunk_max_chars", 220))
    chunk_min = int(tts_cfg.get("chunk_min_chars", 150))

    try:
        data = read_candidates(episode_id)
    except FileNotFoundError as exc:
        hard_stop("W4", "candidates.json", episode_id, str(exc))
    if only_scene and not candidate_id:
        hard_stop("W4", "only_scene", only_scene, "--only-scene wymaga --candidate")

    targets = _select_candidates(data, candidate_id)
    ep_dir = episode_dir(episode_id)

    jobs: list[tuple[dict, dict]] = []
    for candidate in targets:
        for scene in candidate.get("scenes", []):
            if only_scene:
                if scene.get("id") == only_scene:
                    jobs.append((candidate, scene))
            elif not _audio_present(ep_dir, candidate["id"], scene):
                jobs.append((candidate, scene))
    if only_scene and not jobs:
        hard_stop("W4", "only_scene", only_scene, "nie znaleziono takiej sceny u kandydata")
    missing_text = [f"{c['id']}/{s['id']}" for c, s in jobs
                    if not str(s.get("narration_text_en", "")).strip()]
    if missing_text:
        hard_stop("W4", "narration_text_en", missing_text,
                  "sceny bez tekstu narracji — uszkodzony candidates.json?")
    if not jobs:
        print("[W4] Nic do zrobienia — wszystkie sceny mają audio "
              "(regeneracja: --candidate + --only-scene).")
        return

    print(f"[W4] Głos: {'wav=' + speaker_wav if speaker_wav else 'speaker=' + str(speaker_name)} "
          f"[źródło: {voice_source}], "
          f"język: {language}, GPU: {cuda_device}, scen: {len(jobs)}")

    done = 0
    for candidate, scene in jobs:
        tone = _resolve_tone(candidate, scene, tts_cfg, tts_engine.TONE_PARAMS)
        print(f"[W4] {candidate['id']}/{scene['id']} [{scene.get('scene_intent')}] "
              f"ton={tone} -> TTS...")
        tts_text = speakable_urls(scene["narration_text_en"])
        audio, duration_s = tts_engine.synthesize_turn(
            text=tts_text,
            speaker_name=speaker_name,
            language=language,
            tone=tone,
            chunk_max_chars=chunk_max,
            chunk_min_chars=chunk_min,
            speaker_wav=speaker_wav,
            cuda_device=cuda_device,
        )
        if bool(tts_cfg.get("collapse_pauses", True)):
            audio, duration_s = collapse_long_pauses(
                audio,
                max_pause_s=float(tts_cfg.get("max_pause_s", 0.6)),
                threshold_db=float(tts_cfg.get("silence_threshold_db", -40.0)),
            )
        rel = scene_audio_rel(candidate["id"], scene["id"])
        out_file = ep_dir / rel
        out_file.parent.mkdir(parents=True, exist_ok=True)
        tts_engine.save_audio(audio, out_file)

        scene["duration_s"] = round(float(duration_s), 2)
        scene["tts_tone"] = tone
        candidate["r4_generated_at"] = datetime.now().isoformat(timespec="seconds")

        candidates_path(episode_id).write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        done += 1
        print(f"[W4]   OK ({done}/{len(jobs)}) {scene['duration_s']}s -> {rel}")

    for candidate in targets:
        durs = [s.get("duration_s") for s in candidate.get("scenes", []) if s.get("duration_s")]
        if durs:
            print(f"[W4] {candidate['id']}: sceny "
                  f"{', '.join(f'{d:g}s' for d in durs)} | suma narracji: {sum(durs):.1f}s")
    print(f"[W4] OK — {done} syntez zapisanych, candidates.json zaktualizowany.")


def main() -> None:
    parser = argparse.ArgumentParser(description="R4 — TTS (tryb Rolki FB)")
    parser.add_argument("episode_id", help="ID odcinka Rolki")
    parser.add_argument("--candidate", default=None, help="tylko ten kandydat (np. c1)")
    parser.add_argument("--only-scene", default=None,
                        help="wymuszona regeneracja jednej sceny (wymaga --candidate)")
    parser.add_argument("--voice-wav", default=None,
                        help="jednorazowe wymuszenie klonu głosu (ścieżka do .wav; "
                             "nadpisuje episode.json i config)")
    args = parser.parse_args()
    try:
        run_r4(args.episode_id, candidate_id=args.candidate,
               only_scene=args.only_scene, voice_wav=args.voice_wav)
    except PipelineStopError as exc:
        print(exc, flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()