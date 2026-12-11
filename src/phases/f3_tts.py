from __future__ import annotations

import argparse
import atexit
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed

import numpy as np

sys.stdout = io.TextIOWrapper(sys.__stdout__.buffer, encoding="utf-8")

from src.common.errors import PipelineStopError, hard_stop
from src.common.tts_pronunciation import apply_pronunciation_fixes
from src.common.config import load_config
from src.common import voxcpm_tts
from src.common.gpu_worker import GpuWorker, WorkerError
from src.common.project_paths import existing_podcast_paths

SAMPLE_RATE = 48000

TONE_PARAMS = {
    "spokojny":      {"temperature": 0.70, "length_penalty": 1.0,  "repetition_penalty": 10.0, "top_k": 50, "top_p": 0.85, "speed": 1.00},
    "ciepły":        {"temperature": 0.75, "length_penalty": 1.0,  "repetition_penalty": 8.0,  "top_k": 60, "top_p": 0.88, "speed": 0.95},
    "dramatyczny":   {"temperature": 0.85, "length_penalty": 0.9,  "repetition_penalty": 7.0,  "top_k": 70, "top_p": 0.90, "speed": 0.88},
    "szeptany":      {"temperature": 0.60, "length_penalty": 1.1,  "repetition_penalty": 12.0, "top_k": 40, "top_p": 0.80, "speed": 0.82},
    "autorytatywny": {"temperature": 0.65, "length_penalty": 1.0,  "repetition_penalty": 11.0, "top_k": 45, "top_p": 0.82, "speed": 1.00},
    "energiczny":    {"temperature": 0.90, "length_penalty": 0.85, "repetition_penalty": 6.0,  "top_k": 80, "top_p": 0.92, "speed": 1.12},
}


_engines: dict[str, GpuWorker] = {}


def _engine(cuda_device: str) -> GpuWorker:
    m = re.fullmatch(r"cuda:(\d+)", str(cuda_device or ""))
    device = m.group(1) if m else str(voxcpm_tts.config()["device"])
    if device not in _engines:
        worker = voxcpm_tts.engine(device).start()
        atexit.register(worker.close)
        _engines[device] = worker
    return _engines[device]


def _voice_cache() -> Path:
    path = Path(voxcpm_tts.config()["voice_cache"])
    path.mkdir(parents=True, exist_ok=True)
    return path


def _sha(*parts) -> str:
    return hashlib.sha1("\x1f".join(str(p) for p in parts).encode("utf-8")).hexdigest()[:16]


def _reference_from_wav(speaker_wav: str) -> Path:
    import soundfile as sf

    src = Path(speaker_wav)
    src = src if src.is_absolute() else Path.cwd() / src
    if not src.is_file():
        hard_stop(phase="F3", field="speaker_wav", value=str(src), reason="nie ma pliku próbki głosu")
    max_s = float(voxcpm_tts.config()["reference_max_s"])
    info = sf.info(str(src))
    if info.frames / info.samplerate <= max_s:
        return src
    st = src.stat()
    out = _voice_cache() / f"ref_{_sha(src, st.st_mtime_ns, st.st_size, max_s)}.wav"
    if not out.is_file():
        tmp = out.with_name(f"{out.stem}.{os.getpid()}.wav")
        proc = subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(src), "-t", f"{max_s}", "-ac", "1",
                               "-c:a", "pcm_s16le", str(tmp)], capture_output=True, text=True)
        if proc.returncode != 0:
            hard_stop(phase="F3", field="speaker_wav", value=str(src), reason=f"ffmpeg: {proc.stderr[-300:]}")
        os.replace(tmp, out)
    return out


def _reference_from_description(worker: GpuWorker, description: str, language: str) -> tuple[Path, str]:
    description = " ".join(str(description or "").split())
    if not description:
        hard_stop(phase="F3", field="głos", value=description,
                  reason="brak opisu głosu i brak próbki — wpisz opis głosu (np. „a middle-aged man, deep calm voice”) "
                         "albo wybierz próbkę do klonowania")
    from src.api.speakers import list_builtin_speakers
    if description in list_builtin_speakers():
        hard_stop(phase="F3", field="głos", value=description,
                  reason="to nazwa wbudowanego głosu XTTS, a silnik to teraz VoxCPM2 — wpisz opis głosu "
                         "(np. „a middle-aged man, deep calm voice”) albo wybierz próbkę do klonowania")
    cfg = voxcpm_tts.config()
    texts = cfg["sample_text"]
    text = texts.get((language or "").lower()[:2]) or texts["en"]
    out = _voice_cache() / f"opis_{_sha(description, text, cfg['seed'], cfg['cfg'], cfg['steps'])}.wav"
    if not out.is_file():
        print(f"[F3] Nowy głos z opisu: {description}", flush=True)
        tmp = out.with_name(f"{out.stem}.{os.getpid()}.wav")
        voxcpm_tts.synth(worker, text, tmp, description=description)
        out.with_suffix(".txt").write_text(f"{description}\n{text}\n", encoding="utf-8")
        os.replace(tmp, out)
    return out, text


XTTS_CHAR_LIMITS: dict[str, int] = {
    "en": 250, "de": 253, "fr": 273, "es": 239, "it": 213, "pt": 203,
    "pl": 224, "tr": 226, "ru": 182, "nl": 251, "cs": 186, "ar": 166,
    "zh-cn": 82, "hu": 224, "ko": 95, "ja": 71,
}
_XTTS_SAFETY_MARGIN = 10
_XTTS_DEFAULT_LIMIT = 200


def _effective_max_chars(configured_max: int, language: str | None) -> int:
    if not language:
        return configured_max
    lang = language.lower()
    cap = XTTS_CHAR_LIMITS.get(lang) or XTTS_CHAR_LIMITS.get(lang.split("-")[0], _XTTS_DEFAULT_LIMIT)
    return min(configured_max, cap - _XTTS_SAFETY_MARGIN)


def _split_long_sentence(sentence: str, max_chars: int) -> list[str]:
    if len(sentence) <= max_chars:
        return [sentence]

    parts = re.split(r"(?<=[,;:—–-])\s+", sentence)
    pieces: list[str] = []
    current = ""
    for part in parts:
        if not current:
            current = part
        elif len(current) + 1 + len(part) <= max_chars:
            current += " " + part
        else:
            pieces.append(current)
            current = part
    if current:
        pieces.append(current)

    final: list[str] = []
    for piece in pieces:
        if len(piece) <= max_chars:
            final.append(piece)
            continue
        cur = ""
        for word in piece.split():
            if not cur:
                cur = word
            elif len(cur) + 1 + len(word) <= max_chars:
                cur += " " + word
            else:
                final.append(cur)
                cur = word
        if cur:
            final.append(cur)
    return final


def chunk_text(text: str, max_chars: int = 220, min_chars: int = 150,
               language: str | None = None) -> list[str]:
    effective_max = _effective_max_chars(max_chars, language)

    text = re.sub(r"\n\s*\n", " ", text.strip())
    text = re.sub(r"\n", " ", text)

    sentences = re.split(r"(?<=[.!?])(?<!\.\.\.)\\ +", text)
    sentences = [s.strip() for s in sentences if s.strip()]

    if not sentences:
        return [text[:effective_max]] if text else []

    units: list[str] = []
    for s in sentences:
        units.extend(_split_long_sentence(s, effective_max))

    chunks: list[str] = []
    current = ""
    for s in units:
        if not current:
            current = s
        elif len(current) + 1 + len(s) <= effective_max:
            current += " " + s
        else:
            chunks.append(current.strip())
            current = s
    if current.strip():
        chunks.append(current.strip())

    result: list[str] = []
    for chunk in chunks:
        if result and len(chunk) < min_chars and len(result[-1]) + 1 + len(chunk) <= effective_max:
            result[-1] = result[-1] + " " + chunk
        else:
            result.append(chunk)

    return [c for c in result if c.strip()]


TRAILING_KEEP_S = 0.5
_TRAILING_TRIM_THRESHOLD = 0.02


def _trim_trailing_silence(audio_arr: "np.ndarray") -> "np.ndarray":
    if audio_arr.size == 0:
        return audio_arr
    peak = float(np.max(np.abs(audio_arr)))
    if peak <= 0.0:
        return audio_arr
    above = np.nonzero(np.abs(audio_arr) > peak * _TRAILING_TRIM_THRESHOLD)[0]
    if above.size == 0:
        return audio_arr
    last_audible = int(above[-1])
    keep_until = min(audio_arr.size, last_audible + 1 + int(SAMPLE_RATE * TRAILING_KEEP_S))
    return audio_arr[:keep_until]


_SENTENCE_FINAL_CHARS = (".", "!", "?", "…", ":", ";")
TRAILING_SILENCE_S = 0.25


def _ensure_final_punctuation(chunk: str) -> str:
    stripped = chunk.rstrip()
    if not stripped:
        return stripped
    core = stripped.rstrip("\"')\u201d\u201c\u2019\u00bb\u00ab\u201e")
    if core and not core.endswith(_SENTENCE_FINAL_CHARS):
        return stripped + "."
    return stripped


def synthesize_turn(
    text: str,
    speaker_name: str,
    language: str,
    tone: str,
    chunk_max_chars: int = 220,
    chunk_min_chars: int = 150,
    speaker_wav: str | None = None,
    cuda_device: str = "cuda",
) -> tuple[np.ndarray, float]:
    if tone not in TONE_PARAMS:
        hard_stop(
            phase="F3",
            field="tts.tone",
            value=tone,
            reason=f"nieznany ton, dostępne: {sorted(TONE_PARAMS)}",
        )

    if (language or "").lower().startswith("pl"):
        text = apply_pronunciation_fixes(text)

    chunks = chunk_text(text, max_chars=chunk_max_chars, min_chars=chunk_min_chars,
                        language=language)
    if not chunks:
        hard_stop(
            phase="F3",
            field="turn.text",
            value=text,
            reason="tekst tury jest pusty po podziale na chunki",
        )

    import soundfile as sf

    tone_style = str((voxcpm_tts.config().get("tone_styles") or {}).get(tone) or "")
    try:
        worker = _engine(cuda_device)
        if speaker_wav:
            reference, reference_text = _reference_from_wav(speaker_wav), ""
        else:
            reference, reference_text = _reference_from_description(worker, speaker_name, language)
    except WorkerError as exc:
        hard_stop(phase="F3", field="tts_voxcpm", value=speaker_wav or speaker_name, reason=str(exc))

    audio_arrays: list[np.ndarray] = []
    pause = np.zeros(int(SAMPLE_RATE * 0.3), dtype=np.float32)

    with tempfile.TemporaryDirectory(prefix="voxcpm_") as tmp:
        for i, chunk in enumerate(chunks):
            chunk = _ensure_final_punctuation(chunk)
            out = Path(tmp) / f"{i:04d}.wav"
            try:
                voxcpm_tts.synth(worker, chunk, out, emotion=tone_style, reference=reference,
                                 reference_text=reference_text)
                audio_arr, sr = sf.read(str(out), dtype="float32")
            except Exception as exc:
                hard_stop(
                    phase="F3",
                    field=f"turn.chunk[{i}]",
                    value=chunk[:200],
                    reason=f"synteza VoxCPM2 nie powiodła się: {exc}",
                )
            if sr != SAMPLE_RATE:
                hard_stop(phase="F3", field="sample_rate", value=sr,
                          reason=f"model zwrócił {sr} Hz, a silnik zakłada {SAMPLE_RATE} Hz")
            if audio_arr.ndim > 1:
                audio_arr = audio_arr.mean(axis=1)
            audio_arr = _trim_trailing_silence(audio_arr)
            audio_arrays.append(audio_arr)
            if i < len(chunks) - 1:
                audio_arrays.append(pause)

    audio_arrays.append(np.zeros(int(SAMPLE_RATE * TRAILING_SILENCE_S), dtype=np.float32))

    merged = np.concatenate(audio_arrays).astype(np.float32)

    peak = np.max(np.abs(merged))
    if peak > 0:
        merged = merged * (0.89 / peak)

    duration_s = round(len(merged) / SAMPLE_RATE, 2)
    return merged, duration_s


def resolve_tone(turn: dict, speaker: str, tts_cfg: dict) -> str:
    use_llm_tone = bool(tts_cfg.get("use_llm_tone", True))
    if use_llm_tone:
        turn_tone = turn.get("tone")
        if turn_tone:
            return turn_tone

    voice_cfg = tts_cfg["voices"].get(speaker)
    if isinstance(voice_cfg, dict):
        speaker_tone = voice_cfg.get("tone")
        if speaker_tone:
            return speaker_tone

    return tts_cfg["tone"]


def resolve_voice(speaker: str, tts_cfg: dict) -> tuple[str, str | None]:
    voice_cfg = tts_cfg["voices"].get(speaker)
    if isinstance(voice_cfg, dict):
        return voice_cfg.get("name"), voice_cfg.get("wav")
    return voice_cfg, None


def save_audio(audio: np.ndarray, output_path) -> None:
    import soundfile as sf
    sf.write(str(output_path), audio, SAMPLE_RATE)


def _detect_parallel_gpus() -> tuple[bool, str, str]:
    try:
        import torch
        if torch.cuda.is_available() and torch.cuda.device_count() >= 2:
            return True, "cuda:0", "cuda:1"
    except ImportError:
        pass
    return False, "cuda", "cuda"


def _run_speaker_subprocess(podcast_id: str, speaker: str, cuda_device: str) -> None:
    cmd = [
        sys.executable, "-m", "src.phases.f3_tts",
        podcast_id,
        "--speaker", speaker,
        "--cuda-device", cuda_device,
    ]
    label = f"F3-{speaker}({cuda_device})"
    print(f"[F3] Start subprocess {label}: {' '.join(cmd)}")
    
    result = subprocess.run(cmd, check=False, timeout=7200)
    
    if result.returncode != 0:
        raise RuntimeError(
            f"Subprocess {label} zakończył się kodem {result.returncode}. "
            f"Sprawdź logi powyżej."
        )
    print(f"[F3] Subprocess {label} — OK")


def run_f3_speaker(podcast_id: str, speaker: str, cuda_device: str) -> None:
    print(f"[F3-{speaker}@{cuda_device}] START - ładowanie modelu...")
    
    paths = existing_podcast_paths(podcast_id)
    cfg = load_config()
    tts_cfg = cfg["tts"]

    with paths.scenario_json.open("r", encoding="utf-8") as f:
        scenario = json.load(f)
    with paths.source_json.open("r", encoding="utf-8") as f:
        source_data = json.load(f)

    language = source_data["language"]
    turns = scenario["turns"]

    speaker_name, speaker_wav = resolve_voice(speaker, tts_cfg)
    speaker_turns = [
        (i, turn) for i, turn in enumerate(turns, start=1) if turn["speaker"] == speaker
    ]
    
    print(f"[F3-{speaker}@{cuda_device}] Załadowano {len(turns)} tur ({len(speaker_turns)} dla speakera {speaker})")

    for turn_index, turn in speaker_turns:
        tone = resolve_tone(turn, speaker, tts_cfg)
        print(f"[{speaker}@{cuda_device}] tura {turn_index}/{len(turns)}... (tone={tone})")
        
        try:
            audio, duration_s = synthesize_turn(
                turn["text"], speaker_name, language, tone,
                chunk_max_chars=tts_cfg["chunk_max_chars"],
                chunk_min_chars=tts_cfg["chunk_min_chars"],
                speaker_wav=speaker_wav,
                cuda_device=cuda_device,
            )

            wav_path = paths.audio_wav(turn_index, speaker)
            meta_path = paths.audio_meta_json(turn_index, speaker)

            save_audio(audio, wav_path)

            with meta_path.open("w", encoding="utf-8") as f:
                json.dump({"duration_s": duration_s}, f, ensure_ascii=False, indent=2)

            print(f"  zapisano {wav_path} (duration_s={duration_s:.2f})")
        except Exception as e:
            print(f"[{speaker}@{cuda_device}] BŁĄD przy turze {turn_index}: {e}")
            raise

    print(f"F3 speaker {speaker}@{cuda_device} — gotowe.")


def resolve_narrator_voice(narration_cfg: dict) -> tuple[str, str | None]:
    voice_cfg = narration_cfg["voice"]
    return voice_cfg.get("name"), voice_cfg.get("wav")


def resolve_narrator_tone(narration_cfg: dict) -> str:
    voice_cfg = narration_cfg["voice"]
    return voice_cfg.get("tone") or "spokojny"


def run_f3n(podcast_id: str, cuda_device: str = "cuda") -> None:
    if not hasattr(sys.stdout, "reconfigure"):
        import io
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    else:
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except (ValueError, AttributeError):
            pass

    paths = existing_podcast_paths(podcast_id)
    cfg = load_config()
    tts_cfg = cfg["tts"]
    narration_cfg = cfg["narration"]

    if not paths.scenes_json.exists():
        hard_stop(
            phase="F3n",
            field="scenario/scenes.json",
            value=str(paths.scenes_json),
            reason="plik nie istnieje — czy F1n zakończyło się poprawnie?",
        )
    if not paths.source_json.exists():
        hard_stop(
            phase="F3n",
            field="raw/source.json",
            value=str(paths.source_json),
            reason="plik nie istnieje — czy F0 zakończyło się poprawnie?",
        )

    with paths.scenes_json.open("r", encoding="utf-8") as f:
        data = json.load(f)
    with paths.source_json.open("r", encoding="utf-8") as f:
        source_data = json.load(f)

    language = source_data["language"]
    scenes = data["scenes"]

    speaker_name, speaker_wav = resolve_narrator_voice(narration_cfg)
    tone = resolve_narrator_tone(narration_cfg)
    print(f"[F3n] narrator: name={speaker_name!r} wav={speaker_wav!r} tone={tone!r}")
    print(f"[F3n] {len(scenes)} scen do syntezy...")

    for scene in scenes:
        idx = scene["scene_index"]
        print(f"[F3n] scena {idx}/{len(scenes)}...")
        try:
            audio, duration_s = synthesize_turn(
                scene["text"], speaker_name, language, tone,
                chunk_max_chars=tts_cfg["chunk_max_chars"],
                chunk_min_chars=tts_cfg["chunk_min_chars"],
                speaker_wav=speaker_wav,
                cuda_device=cuda_device,
            )

            wav_path = paths.scene_audio_wav(idx)
            meta_path = paths.scene_audio_meta_json(idx)
            save_audio(audio, wav_path)

            with meta_path.open("w", encoding="utf-8") as f:
                json.dump({"duration_s": duration_s}, f, ensure_ascii=False, indent=2)

            scene["duration_s"] = duration_s
            print(f"  zapisano {wav_path} (duration_s={duration_s:.2f})")
        except Exception as e:
            print(f"[F3n] BŁĄD przy scenie {idx}: {e}")
            raise

    with paths.scenes_json.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

    print("F3n — gotowe.")


def run_f3(podcast_id: str) -> None:
    paths = existing_podcast_paths(podcast_id)

    if not paths.scenario_json.exists():
        hard_stop(
            phase="F3",
            field="scenario/scenario.json",
            value=str(paths.scenario_json),
            reason="plik nie istnieje — czy F1d zakończyło się poprawnie?",
        )

    if not paths.source_json.exists():
        hard_stop(
            phase="F3",
            field="raw/source.json",
            value=str(paths.source_json),
            reason="plik nie istnieje — czy F0 zakończyło się poprawnie?",
        )

    parallel_ok, device_a, device_b = _detect_parallel_gpus()

    if parallel_ok:
        print(f"[F3] Tryb równoległy: speaker B -> {device_a} (szybsze), speaker A -> {device_b} (wolniejsze)")
        errors: list[str] = []

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = {
                pool.submit(_run_speaker_subprocess, podcast_id, "B", device_a): "B",
                pool.submit(_run_speaker_subprocess, podcast_id, "A", device_b): "A",
            }
            for future in as_completed(futures):
                speaker = futures[future]
                try:
                    future.result()
                except Exception as exc:
                    errors.append(f"Speaker {speaker}: {exc}")

        if errors:
            hard_stop(
                phase="F3",
                field="parallel_subprocess",
                value=errors,
                reason="co najmniej jeden subprocess speakera zakończył się błędem",
            )
    else:
        print("[F3] Tryb sekwencyjny (1 GPU lub brak CUDA) — A potem B na tym samym urządzeniu")
        for speaker in ("A", "B"):
            run_f3_speaker(podcast_id, speaker, "cuda")

    print("F3 — gotowe.")


def main() -> None:
    parser = argparse.ArgumentParser(description="F3 — TTS (VoxCPM2)")
    parser.add_argument("podcast_id")
    parser.add_argument(
        "--speaker",
        choices=["A", "B"],
        default=None,
        help="Syntetyzuj tylko jednego speakera (tryb subprocess równoległy).",
    )
    parser.add_argument(
        "--cuda-device",
        default="cuda",
        help="Urządzenie CUDA dla tego procesu, np. cuda:0, cuda:1 (domyślnie: cuda).",
    )
    parser.add_argument(
        "--mode",
        choices=["dialog", "narration"],
        default="dialog",
        help="dialog (domyślnie, scenario.json A/B) albo narration "
             "(tryb Rolki, scenes.json, jeden narrator).",
    )
    args = parser.parse_args()

    try:
        if args.mode == "narration":
            run_f3n(args.podcast_id, cuda_device=args.cuda_device)
        elif args.speaker is not None:
            run_f3_speaker(args.podcast_id, args.speaker, args.cuda_device)
        else:
            run_f3(args.podcast_id)
    except PipelineStopError as exc:
        print(str(exc.report), file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()