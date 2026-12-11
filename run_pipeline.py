from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

from src.common.phase_runner import PhaseSpec, PHASE_ORDER, run_phase
from src.common.config import load_config
from src.common.venvs import venv_python

PHASE_MODULES = {
    "F0": "src.phases.f0_ingest",
    "F1": "src.phases.f1_dialog",
    "F2": "src.phases.f2_keyframes",
    "F3": "src.phases.f3_tts",
    "F4": "src.phases.f4_motion_prompts",
    "F5": "src.phases.f5_embed",
    "F6": "src.phases.f6_wan_video",
    "F7": "src.phases.f7_assembly",
}

F6_MODULE_BY_BACKEND = {
    "wan": "src.phases.f6_wan_video",
    "static": None,
}

PHASES_SKIPPED_BY_BACKEND = {
    "wan": set(),
    "static": {"F4", "F5", "F6"},
}

_REPO_ROOT = Path(__file__).resolve().parent
_WAN_PYTHON = venv_python(_REPO_ROOT / "venv-wan")

PHASE_PYTHON = {
    "F6": str(_WAN_PYTHON),
}


def resolve_f6_python(backend: str) -> str | None:
    if backend == "wan":
        return str(_WAN_PYTHON)
    return None

F6_DUAL_SHARDS = (("cuda:0", "0", None), ("cuda:1", "1", 0.0))
F6_STAGGER_SECONDS = 45

F6_SUBPROCESS_ENV = {
    "PYTORCH_CUDA_ALLOC_CONF": "max_split_size_mb:128",
    "PYTHONIOENCODING": "utf-8",
}


def run_f6_dual_gpu(
    podcast_id: str,
    stagger_seconds: int = F6_STAGGER_SECONDS,
    max_clips: int | None = None,
) -> int:
    env = os.environ.copy()
    env.update(F6_SUBPROCESS_ENV)
    procs: list[subprocess.Popen] = []
    for i, (device, shard_index, cache_thr) in enumerate(F6_DUAL_SHARDS):
        if i > 0 and stagger_seconds > 0:
            print(f"    (stagger {stagger_seconds}s przed startem sharda {shard_index})", flush=True)
            time.sleep(stagger_seconds)
        cmd = [
            str(_WAN_PYTHON), "-m", PHASE_MODULES["F6"], podcast_id,
            "--device", device,
            "--shard-index", shard_index,
            "--shard-count", str(len(F6_DUAL_SHARDS)),
        ]
        if cache_thr is not None:
            cmd += ["--cache-threshold", str(cache_thr)]
        if max_clips is not None:
            cmd += ["--max-clips", str(max_clips)]
        print(f"=== Start F6 shard {shard_index} -> {device} (cache={cache_thr if cache_thr is not None else 'config'}) ===", flush=True)
        procs.append(subprocess.Popen(cmd, env=env))

    codes = [p.wait() for p in procs]
    failed = next((c for c in codes if c != 0), 0)
    if failed != 0:
        print(
            f"\n!!! F6 (dual-GPU) — shardy zwróciły {codes}, HARD-STOP, "
            f"dalsze fazy NIE są odpalane.",
            file=sys.stderr, flush=True,
        )
        return failed
    print("=== F6 (dual-GPU) OK ===", flush=True)
    return 0


def run_f0_and_get_podcast_id(
    input_file: str, title: str, source_language: str, language: str
) -> str:
    cmd = [
        sys.executable, "-m", PHASE_MODULES["F0"],
        input_file,
        "--title", title,
        "--source-language", source_language,
        "--language", language,
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    print(result.stdout)

    if result.returncode != 0:
        print(result.stderr, file=sys.stderr)
        sys.exit(result.returncode)

    for line in result.stdout.splitlines():
        if line.startswith("PODCAST_ID="):
            return line.removeprefix("PODCAST_ID=").strip()

    print("Nie udało się odczytać PODCAST_ID ze stdout F0.", file=sys.stderr)
    sys.exit(1)


def main() -> None:
    from src.common.project_paths import existing_podcast_paths

    parser = argparse.ArgumentParser(description="Podcast pipeline — orchestrator")
    parser.add_argument("input_file", nargs="?", help="Ścieżka do .docx/.txt/.md (pomiń przy --resume)")
    parser.add_argument("--title", help="Tytuł odcinka")
    parser.add_argument("--source-language", help="Język tekstu źródłowego")
    parser.add_argument("--language", help="Docelowy język dialogu/TTS")
    parser.add_argument("--resume", metavar="PODCAST_ID", help="Wznów istniejący odcinek")
    parser.add_argument(
        "--from-phase",
        default="F1",
        choices=PHASE_ORDER,
        help="Przy --resume: od której fazy zacząć (domyślnie F1)",
    )
    parser.add_argument(
        "--to-phase",
        default=None,
        choices=PHASE_ORDER,
        help="Ostatnia faza do odpalenia, włącznie (domyślnie: do końca, F7). "
             "Przydatne, gdy dalsze fazy są jeszcze stubami.",
    )
    parser.add_argument(
        "--video-backend",
        choices=["wan", "static"],
        default=None,
        help="Backend wideo dla F6/F7 (domyślnie: assembly.video_backend z configu, "
             "albo 'wan' jeśli config nie ma tego klucza). Nadpisuje config TYLKO "
             "dla tego przebiegu — nie zapisuje nic na dysk.",
    )
    args = parser.parse_args()

    if args.resume:
        podcast_id = args.resume
        start_index = PHASE_ORDER.index(args.from_phase)
    else:
        if not (args.input_file and args.title and args.source_language and args.language):
            parser.error(
                "Bez --resume wymagane są: input_file, --title, --source-language, --language"
            )
        podcast_id = run_f0_and_get_podcast_id(
            args.input_file, args.title, args.source_language, args.language
        )
        print(f"\nF0 OK — podcast_id = {podcast_id}\n")
        start_index = 1

    end_index = PHASE_ORDER.index(args.to_phase) + 1 if args.to_phase else len(PHASE_ORDER)
    if end_index <= start_index:
        parser.error(f"--to-phase ({args.to_phase}) musi być >= --from-phase ({args.from_phase})")

    existing_podcast_paths(podcast_id)
    cfg = load_config()
    asm = cfg.get("assembly", {})
    video_backend = args.video_backend or asm.get(
        "video_backend",
        "static" if bool(asm.get("static_keyframe", False)) else "wan",
    )
    if video_backend not in F6_MODULE_BY_BACKEND:
        parser.error(f"Nieznany video_backend: {video_backend!r}")

    skipped_phases = PHASES_SKIPPED_BY_BACKEND[video_backend]
    remaining_phases = [
        phase for phase in PHASE_ORDER[start_index:end_index]
        if phase not in skipped_phases
    ]
    if skipped_phases:
        print(
            f"[run_pipeline] video_backend={video_backend} -> pomijam fazy: "
            f"{sorted(skipped_phases & set(PHASE_ORDER[start_index:end_index]))}",
            flush=True,
        )

    specs: list[PhaseSpec] = []
    for phase in remaining_phases:
        if phase == "F6":
            f6_module = F6_MODULE_BY_BACKEND[video_backend]
            if f6_module is None:
                print("[run_pipeline] video_backend=static -> F6 pomijane (F7 montuje keyframe bezpośrednio)", flush=True)
                continue
            specs.append(PhaseSpec(
                name=phase, module=f6_module, extra_args=[podcast_id],
                python_executable=resolve_f6_python(video_backend),
            ))
        elif phase == "F7":
            specs.append(PhaseSpec(
                name=phase, module=PHASE_MODULES[phase],
                extra_args=[podcast_id, "--video-backend", video_backend],
                python_executable=PHASE_PYTHON.get(phase),
            ))
        else:
            specs.append(PhaseSpec(
                name=phase, module=PHASE_MODULES[phase], extra_args=[podcast_id],
                python_executable=PHASE_PYTHON.get(phase),
            ))

    for spec in specs:
        code = run_phase(spec)
        if code != 0:
            sys.exit(code)

    print(f"\n=== Pipeline (zakres {remaining_phases[0]}-{remaining_phases[-1]}) zakończony OK — podcast_id = {podcast_id} ===")


if __name__ == "__main__":
    main()