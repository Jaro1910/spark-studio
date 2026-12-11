from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from src.api.job_manager import Job, JobManager, PHASE_ORDER_NARRATION
from src.common.config import load_config
from src.common.phase_runner import PHASE_ORDER

RangeStatus = Literal["running", "done", "failed"]


@dataclass
class RangeJob:

    range_job_id: str
    podcast_id: str
    phases: list[str]
    video_backend: str = "wan"
    status: RangeStatus = "running"
    current_phase: str | None = None
    job_ids: list[str] = field(default_factory=list)
    started_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    error: str | None = None


def _resolve_video_backend_for_podcast(podcast_id: str) -> str:
    from src.common.project_paths import existing_podcast_paths

    existing_podcast_paths(podcast_id)
    cfg = load_config()
    asm = cfg.get("assembly", {})
    return asm.get(
        "video_backend",
        "static" if bool(asm.get("static_keyframe", False)) else "wan",
    )


class RangeRunner:

    def __init__(self, job_manager: JobManager) -> None:
        self._jobs = job_manager
        self._ranges: dict[str, RangeJob] = {}
        self._lock = threading.Lock()

    def start_range(
        self,
        podcast_id: str,
        from_phase: str,
        to_phase: str,
        log_dir: Path | None = None,
    ) -> RangeJob:
        is_narration = from_phase in PHASE_ORDER_NARRATION
        order = PHASE_ORDER_NARRATION if is_narration else PHASE_ORDER

        if from_phase not in order or to_phase not in order:
            raise ValueError(
                f"Nieznana faza w zakresie, albo from_phase/to_phase z różnych "
                f"trybów (dialog/narracja). Dostępne dla tego from_phase: {order}"
            )

        start_index = order.index(from_phase)
        end_index = order.index(to_phase) + 1
        if end_index <= start_index:
            raise ValueError(
                f"--to-phase ({to_phase}) musi być >= --from-phase ({from_phase})"
            )

        phases = order[start_index:end_index]
        if "F0" in phases:
            raise ValueError(
                "F0 generuje podcast_id i ma inny kontrakt wejścia (plik "
                "wejściowy, nie istniejący podcast_id) — nie może być częścią "
                "zakresu odpalanego dla istniejącego odcinka. Zacznij zakres od F1/F1n."
            )

        if is_narration:
            video_backend = "wan"
        else:
            video_backend = _resolve_video_backend_for_podcast(podcast_id)
            if video_backend == "static":
                phases = [p for p in phases if p not in ("F4", "F5")]
                if not phases:
                    raise ValueError(
                        f"Po pominięciu F4/F5 (video_backend={video_backend!r}) "
                        f"nie zostały żadne fazy w zakresie {from_phase}-{to_phase}."
                    )

        from src.api import video_cost
        from src.common import backends
        if not video_cost.CONFIRMED.get() and backends.is_api("video") and video_backend == "wan" \
                and any(p in ("F6", "F6n") for p in phases):
            raise video_cost.NeedsConfirm(video_cost.unknown_message(), None)

        range_job_id = uuid.uuid4().hex[:12]
        range_job = RangeJob(
            range_job_id=range_job_id,
            podcast_id=podcast_id,
            phases=phases,
            video_backend=video_backend,
        )
        with self._lock:
            self._ranges[range_job_id] = range_job

        worker = threading.Thread(
            target=self._run_sequence, args=(range_job, log_dir), daemon=True
        )
        worker.start()
        return range_job

    def _run_sequence(self, range_job: RangeJob, log_dir: Path | None) -> None:
        from src.api import video_cost
        video_cost.CONFIRMED.set(True)
        for phase in range_job.phases:
            with self._lock:
                range_job.current_phase = phase

            phase_extra_argv: list[str] | None = None
            phase_video_backend: str | None = None
            if phase == "F6":
                phase_video_backend = range_job.video_backend
            elif phase == "F7":
                phase_extra_argv = ["--video-backend", range_job.video_backend]

            try:
                job = self._jobs.start_phase(
                    phase, range_job.podcast_id, log_dir=log_dir,
                    extra_argv=phase_extra_argv, video_backend=phase_video_backend,
                )
            except ValueError as exc:
                with self._lock:
                    range_job.status = "failed"
                    range_job.error = f"{phase}: nie udało się odpalić — {exc}"
                    range_job.finished_at = time.time()
                return

            with self._lock:
                range_job.job_ids.append(job.job_id)

            current = self._jobs.get(job.job_id)
            while current is not None and current.status == "running":
                time.sleep(1.0)
                current = self._jobs.get(job.job_id)

            if current is None or current.status == "failed":
                with self._lock:
                    range_job.status = "failed"
                    detail = current.error if current and current.error else f"returncode={current.returncode if current else '?'}"
                    range_job.error = f"{phase} zakończone błędem ({detail})"
                    range_job.finished_at = time.time()
                return

        with self._lock:
            range_job.status = "done"
            range_job.current_phase = None
            range_job.finished_at = time.time()

    def get(self, range_job_id: str) -> RangeJob | None:
        with self._lock:
            return self._ranges.get(range_job_id)

    def jobs_for(self, range_job: RangeJob) -> list[Job]:
        out = []
        for job_id in range_job.job_ids:
            job = self._jobs.get(job_id)
            if job is not None:
                out.append(job)
        return out