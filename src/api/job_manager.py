from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from src.common.phase_runner import PHASE_ORDER
from src.common.venvs import venv_python

REPO_ROOT = Path(__file__).resolve().parent.parent.parent

JobStatus = Literal["running", "done", "failed"]

PHASE_MODULES: dict[str, str] = {
    "F0": "src.phases.f0_ingest",
    "F1": "src.phases.f1_dialog",
    "F2": "src.phases.f2_keyframes",
    "F3": "src.phases.f3_tts",
    "F4": "src.phases.f4_motion_prompts",
    "F5": "src.phases.f5_embed",
    "F6": "src.phases.f6_wan_video",
    "F7": "src.phases.f7_assembly",
    "F1n": "src.phases.f1n_narration",
    "F3n": "src.phases.f3_tts",
    "F4n_split": "src.phases.f4n_split",
    "F2n": "src.phases.f2n_scene_visuals",
    "F2n_kf": "src.phases.f2n_scene_keyframes",
    "F4n": "src.phases.f4n_motion_vlm",
    "F5n": "src.phases.f5_embed",
    "F6n": "src.phases.f6_wan_video",
    "F7n": "src.phases.f7_assembly",
    "R1": "src.reels.r1_analysis",
    "R3P": "src.reels.r3_pool",
    "R4": "src.reels.r4_tts",
    "R5": "src.reels.r5_motion",
    "R6E": "src.reels.r6_embed",
    "R6": "src.reels.r6_wan",
    "R7": "src.reels.r7_assembly",
    "RALL": "src.reels.run_all",
    "W1": "src.rolki_wan_audio.w1_analysis",
    "W2": "src.rolki_wan_audio.w2_visuals",
    "W3": "src.rolki_wan_audio.w3_pool",
    "W3G": "src.rolki_wan_audio.w3_keyframes",
    "W4": "src.rolki_wan_audio.w4_tts",
    "W5": "src.rolki_wan_audio.w5_prompt",
    "W6": "src.rolki_wan_audio.w6_s2v",
    "W7": "src.rolki_wan_audio.w7_assembly",
    "WALL": "src.rolki_wan_audio.run_all",
    "K2": "src.reklamy.k2_cut",
    "K3": "src.reklamy.k3_understand",
    "K4": "src.reklamy.k4_concepts",
    "K5": "src.reklamy.k5_script",
    "K6": "src.reklamy.k6_cast",
    "K7": "src.reklamy.k7_audio",
    "K8": "src.reklamy.k8_frames",
    "K9": "src.reklamy.k9_video",
    "K10": "src.reklamy.k10_montage",
    "M1": "src.film.m1_analysis",
    "M2": "src.film.m2_shots",
    "M3": "src.film.m3_characters",
    "M4": "src.film.m4_voices",
    "M5": "src.film.m5_frames",
    "M6": "src.film.m6_motion",
    "M7": "src.film.m7_video",
    "M8": "src.film.m8_audio",
    "M9": "src.film.m9_assembly",
    "MALL": "src.film.run_all",
}

PHASE_MODE_FLAG: dict[str, list[str]] = {
    "F3n": ["--mode", "narration"],
    "F5n": ["--mode", "narration"],
    "F6n": ["--mode", "narration"],
    "F7n": ["--mode", "narration"],
}

PHASE_ORDER_NARRATION: list[str] = [
    "F0", "F1n", "F3n", "F4n_split", "F2n", "F2n_kf", "F4n", "F5n", "F6n", "F7n",
]

F6_MODULE_BY_BACKEND: dict[str, str | None] = {
    "wan": "src.phases.f6_wan_video",
    "static": None,
}

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_WAN_PYTHON = venv_python(_REPO_ROOT / "venv-wan")
PHASE_PYTHON: dict[str, str] = {
    "F6": str(_WAN_PYTHON),
    "F6n": str(_WAN_PYTHON),
    "R6": str(_WAN_PYTHON),
}


def resolve_f6_module_and_python(video_backend: str | None) -> tuple[str, str]:
    if video_backend is None:
        return PHASE_MODULES["F6"], PHASE_PYTHON["F6"]
    if video_backend not in F6_MODULE_BY_BACKEND:
        raise ValueError(
            f"Nieznany video_backend: {video_backend!r}. "
            f"Dostępne: {sorted(F6_MODULE_BY_BACKEND)}"
        )
    module = F6_MODULE_BY_BACKEND[video_backend]
    if module is None:
        raise ValueError(
            f"video_backend={video_backend!r} nie używa fazy F6 "
            f"(F7 montuje keyframe bezpośrednio, bez generacji wideo)."
        )
    return module, str(_WAN_PYTHON)


@dataclass
class Job:

    job_id: str
    phase: str
    podcast_id: str
    extra_args: list[str]
    status: JobStatus = "running"
    returncode: int | None = None
    started_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    process: subprocess.Popen | None = field(default=None, repr=False)
    log_path: Path | None = None
    error: str | None = None


class JobManager:

    def __init__(self) -> None:
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()

    def start_phase(
        self,
        phase: str,
        podcast_id: str,
        log_dir: Path | None = None,
        extra_argv: list[str] | None = None,
        video_backend: str | None = None,
    ) -> Job:
        if phase == "F0":
            raise ValueError(
                "F0 generuje podcast_id i ma inny kontrakt wejścia (plik "
                "wejściowy + metadane, nie istniejący podcast_id) — nie jest "
                "wspierane przez /run. Patrz POST /ingest (jeśli/gdy dodane)."
            )
        if phase not in PHASE_MODULES:
            raise ValueError(f"Nieznana faza: {phase!r}. Dostępne: {PHASE_ORDER}")

        if phase == "F6":
            module, interpreter = resolve_f6_module_and_python(video_backend)
        else:
            module = PHASE_MODULES[phase]
            interpreter = PHASE_PYTHON.get(phase, sys.executable)
        mode_flag = PHASE_MODE_FLAG.get(phase, [])
        from src.api import video_cost
        video_cost.gate(phase, podcast_id, [*mode_flag, *(extra_argv or [])])
        extra_args = [podcast_id, *mode_flag, *(extra_argv or [])]
        cmd = [interpreter, "-m", module, *extra_args]

        job_id = uuid.uuid4().hex[:12]
        log_path: Path | None = None
        log_file = None
        if log_dir is not None:
            log_dir.mkdir(parents=True, exist_ok=True)
            log_path = log_dir / f"{job_id}_{phase}.log"
            log_file = log_path.open("w", encoding="utf-8")

        try:
            child_env = {
                **os.environ,
                "PYTHONIOENCODING": "utf-8",
                "PYTHONUTF8": "1",
                "PYTHONUNBUFFERED": "1",
            }
            process = subprocess.Popen(
                cmd,
                cwd=REPO_ROOT,
                stdout=log_file or subprocess.DEVNULL,
                stderr=subprocess.STDOUT if log_file else subprocess.DEVNULL,
                env=child_env,
            )
        except OSError as exc:
            job = Job(
                job_id=job_id,
                phase=phase,
                podcast_id=podcast_id,
                extra_args=extra_args,
                status="failed",
                returncode=None,
                finished_at=time.time(),
                log_path=log_path,
                error=str(exc),
            )
            with self._lock:
                self._jobs[job_id] = job
            if log_file:
                log_file.close()
            return job

        job = Job(
            job_id=job_id,
            phase=phase,
            podcast_id=podcast_id,
            extra_args=extra_args,
            process=process,
            log_path=log_path,
        )
        with self._lock:
            self._jobs[job_id] = job

        watcher = threading.Thread(
            target=self._watch, args=(job, log_file), daemon=True
        )
        watcher.start()
        return job

    def _watch(self, job: Job, log_file) -> None:
        assert job.process is not None
        returncode = job.process.wait()
        if log_file:
            log_file.close()
        with self._lock:
            job.returncode = returncode
            job.status = "done" if returncode == 0 else "failed"
            job.finished_at = time.time()

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def list_jobs(self, podcast_id: str | None = None) -> list[Job]:
        with self._lock:
            jobs = list(self._jobs.values())
        if podcast_id is not None:
            jobs = [j for j in jobs if j.podcast_id == podcast_id]
        return sorted(jobs, key=lambda j: j.started_at, reverse=True)