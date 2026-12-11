from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi import Response
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from src.common.config import load_config
from src.api import video_cost
from src.api.artifacts import PodcastArtifacts, list_artifacts, list_podcast_ids
from src.api.assembly import (
    build_face_restore_argv,
    build_static_keyframe_argv,
    build_video_backend_argv,
    get_assembly_settings,
)
from src.api.config_override import delete_override, read_override, write_override
from src.api.dialog import get_dialog_settings, get_gender_choices
from src.api.ingest import IngestResult, get_allowed_languages, get_supported_extensions, ingest_upload
from src.api.job_manager import Job, JobManager, PHASE_MODULES, PHASE_ORDER_NARRATION
from src.api.range_runner import RangeJob, RangeRunner
from src.api.keyframes import ManualKeyframeSlot, build_override_args, get_image_gen_settings, list_manual_keyframes
from src.api.llm import STAGE_KEYS, get_llm_settings, get_ollama_models
from src.api.video_gen import get_attention_backend_choices, get_video_gen_settings
from src.api.narration import (
    ImageStylePreset,
    MotionEffect,
    get_image_style_presets,
    get_motion_effects,
    get_narration_settings,
    get_tone_choices,
)
from src.api.speakers import (
    VoiceSample,
    delete_voice_sample,
    list_builtin_speakers,
    list_voice_samples,
    save_voice_sample,
)
from src.common.config import get_output_root
from src.common.errors import PipelineStopError
from src.reels.episodes import (
    CULTURES as REELS_CULTURES,
    read_settings as reels_read_settings,
    write_settings as reels_write_settings,
    create_episode as reels_create_episode,
    episode_dir as reels_episode_dir,
    list_episodes as reels_list_episodes,
    read_candidates as reels_read_candidates,
    with_artifact_status as reels_with_artifact_status,
    read_episode as reels_read_episode,
    set_episode_subtitles as reels_set_subtitles,
    set_episode_tts_voice as reels_set_tts_voice,
    update_candidate as reels_update_candidate,
)
from src.rolki_wan_audio.episodes import (
    CULTURES as WA_CULTURES,
    read_settings as wa_read_settings,
    write_settings as wa_write_settings,
    create_episode as wa_create_episode,
    episode_dir as wa_episode_dir,
    list_episodes as wa_list_episodes,
    read_candidates as wa_read_candidates,
    with_artifact_status as wa_with_artifact_status,
    read_episode as wa_read_episode,
    set_episode_subtitles as wa_set_subtitles,
    set_episode_tts_voice as wa_set_tts_voice,
    set_episode_upscale as wa_set_upscale,
    set_episode_video_resolution as wa_set_video_resolution,
    update_candidate as wa_update_candidate,
)
from src.api_video.episodes import (
    CULTURES as AV_CULTURES,
    create_episode as av_create_episode,
    episode_dir as av_episode_dir,
    list_episodes as av_list_episodes,
    read_candidates as av_read_candidates,
    read_episode as av_read_episode,
    set_episode_model as av_set_model,
    with_artifact_status as av_with_artifact_status,
    update_candidate as av_update_candidate,
)
from src.common.phase_runner import PHASE_ORDER

app = FastAPI(title="Spark Studio UI backend")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


class _PaidOk:

    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            video_cost.CONFIRMED.set(b"paid_ok=1" in scope.get("query_string", b"").split(b"&"))
        await self.inner(scope, receive, send)


app.add_middleware(_PaidOk)


@app.exception_handler(video_cost.NeedsConfirm)
async def _needs_confirm(request, exc: video_cost.NeedsConfirm) -> JSONResponse:
    return JSONResponse(status_code=409, content={"detail": exc.message, "paid_confirm": True, "requests": exc.requests})


_jobs = JobManager()
_ranges = RangeRunner(_jobs)

_JOB_LOG_DIR_NAME = "_job_logs"


def _job_log_dir() -> Path:
    return get_output_root() / _JOB_LOG_DIR_NAME


class JobOut(BaseModel):
    job_id: str
    phase: str
    podcast_id: str
    status: str
    returncode: int | None
    started_at: float
    finished_at: float | None
    log_path: str | None
    log_url: str | None
    error: str | None

    @staticmethod
    def from_job(job: Job) -> "JobOut":
        log_url: str | None = None
        if job.log_path is not None:
            try:
                rel = job.log_path.relative_to(get_output_root())
                log_url = f"/files/{rel.as_posix()}"
            except ValueError:
                log_url = None
        return JobOut(
            job_id=job.job_id,
            phase=job.phase,
            podcast_id=job.podcast_id,
            status=job.status,
            returncode=job.returncode,
            started_at=job.started_at,
            finished_at=job.finished_at,
            log_path=str(job.log_path) if job.log_path else None,
            log_url=log_url,
            error=job.error,
        )


class ConfigOverrideIn(BaseModel):

    model_config = {"extra": "allow"}


class IngestResultOut(BaseModel):
    podcast_id: str
    root: str


@app.get("/ingest/languages", response_model=list[str])
def get_ingest_languages() -> list[str]:
    return get_allowed_languages()


@app.get("/ingest/extensions", response_model=list[str])
def get_ingest_extensions() -> list[str]:
    return get_supported_extensions()


@app.post("/ingest", response_model=IngestResultOut)
async def post_ingest(
    title: str,
    source_language: str,
    language: str,
    file: UploadFile = File(...),
) -> IngestResultOut:
    if file.filename is None:
        raise HTTPException(422, "Brak nazwy pliku w uploadzie.")
    content = await file.read()
    try:
        result = ingest_upload(
            filename=file.filename,
            content=content,
            title=title,
            source_language=source_language,
            target_language=language,
        )
    except PipelineStopError as exc:
        raise HTTPException(422, str(exc.report)) from exc

    return IngestResultOut(podcast_id=result.podcast_id, root=result.root)


@app.get("/llm/models", response_model=list[str])
def get_llm_models() -> list[str]:
    return get_ollama_models()


class BackendsIn(BaseModel):
    changes: dict


@app.get("/backends")
def get_backends() -> dict:
    from src.common import backends
    return backends.public()


@app.post("/backends")
def set_backends(payload: BackendsIn) -> dict:
    from src.common import backends
    try:
        return backends.write(payload.changes)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.post("/backends/test/text")
def test_backends_text() -> dict:
    from src.common import backends
    from src.common.errors import PipelineStopError
    try:
        text, meta = backends.chat("Reply with the single word: OK", None, {"num_predict": 512}, 60, phase="TEST")
    except PipelineStopError as exc:
        raise HTTPException(502, str(exc)) from exc
    return {"reply": text.strip()[:200], "model": meta["model"]}


@app.get("/llm/stages", response_model=list[str])
def get_llm_stage_keys() -> list[str]:
    return STAGE_KEYS


@app.get("/llm/settings")
def get_llm_settings_endpoint() -> dict:
    return get_llm_settings()


class ManualKeyframeSlotOut(BaseModel):
    key: str
    filename: str
    available: bool

    @staticmethod
    def from_slot(slot: ManualKeyframeSlot) -> "ManualKeyframeSlotOut":
        return ManualKeyframeSlotOut(
            key=slot.key, filename=slot.filename, available=slot.available
        )


@app.get("/keyframes/manual", response_model=list[ManualKeyframeSlotOut])
def get_manual_keyframe_slots() -> list[ManualKeyframeSlotOut]:
    return [ManualKeyframeSlotOut.from_slot(s) for s in list_manual_keyframes()]


@app.get("/keyframes/settings")
def get_keyframe_settings() -> dict:
    return get_image_gen_settings()


@app.get("/video_gen/settings")
def get_video_gen_settings_endpoint() -> dict:
    return get_video_gen_settings()


@app.get("/video_gen/attention_backends", response_model=list[str])
def get_video_gen_attention_backends() -> list[str]:
    return get_attention_backend_choices()


@app.get("/dialog/settings")
def get_dialog_settings_endpoint() -> dict:
    return get_dialog_settings()


@app.get("/dialog/genders", response_model=list[str])
def get_dialog_genders_endpoint() -> list[str]:
    return get_gender_choices()


@app.get("/assembly/settings")
def get_assembly_settings_endpoint() -> dict:
    return get_assembly_settings()


class ImageStylePresetOut(BaseModel):
    key: str
    label: str
    suffix: str

    @staticmethod
    def from_preset(p: ImageStylePreset) -> "ImageStylePresetOut":
        return ImageStylePresetOut(key=p.key, label=p.label, suffix=p.suffix)


class MotionEffectOut(BaseModel):
    id: str
    label: str

    @staticmethod
    def from_effect(e: MotionEffect) -> "MotionEffectOut":
        return MotionEffectOut(id=e.id, label=e.label)


@app.get("/narration/settings")
def get_narration_settings_endpoint() -> dict:
    return get_narration_settings()


@app.get("/narration/image_style_presets", response_model=list[ImageStylePresetOut])
def get_narration_image_style_presets_endpoint() -> list[ImageStylePresetOut]:
    return [ImageStylePresetOut.from_preset(p) for p in get_image_style_presets()]


@app.get("/narration/motion_effects", response_model=list[MotionEffectOut])
def get_narration_motion_effects_endpoint() -> list[MotionEffectOut]:
    return [MotionEffectOut.from_effect(e) for e in get_motion_effects()]


@app.get("/narration/tone_choices", response_model=list[str])
def get_narration_tone_choices_endpoint() -> list[str]:
    return get_tone_choices()


@app.get("/podcasts")
def get_podcasts() -> list[str]:
    return list_podcast_ids()


@app.get("/phases")
def get_phases(mode: str = "dialog") -> list[str]:
    if mode == "narration":
        return PHASE_ORDER_NARRATION
    return PHASE_ORDER


@app.post("/run/{phase}", response_model=JobOut)
def run_phase(
    phase: str,
    podcast_id: str,
    override_keys: list[str] | None = Query(default=None),
    face_restore: bool | None = Query(default=None),
    video_backend: str | None = Query(default=None),
    static_keyframe: bool | None = Query(default=None),
    static_keyframe_source: str | None = Query(default=None),
    resume: bool = Query(default=False),
    style: str | None = Query(default=None),
    only_scene: int | None = Query(default=None),
    max_scenes: int | None = Query(default=None),
) -> JobOut:
    if phase not in PHASE_MODULES and phase != "F0":
        raise HTTPException(422, f"Nieznana faza: {phase!r}. Dostępne: {PHASE_ORDER}")
    if phase == "F0":
        raise HTTPException(
            422,
            "F0 ma inny kontrakt (plik wejściowy, nie istniejący podcast_id) — "
            "nieobsługiwane przez /run w tej wersji backendu.",
        )

    output_root = get_output_root()
    if not (output_root / podcast_id).exists():
        raise HTTPException(404, f"Nie znaleziono odcinka: {podcast_id}")

    extra_argv: list[str] = []
    if override_keys:
        if phase != "F2":
            raise HTTPException(
                422, f"override_keys jest obsługiwane tylko dla phase=F2, nie {phase!r}."
            )
        try:
            extra_argv = build_override_args(override_keys)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    if face_restore is not None:
        if phase != "F7":
            raise HTTPException(
                422, f"face_restore jest obsługiwane tylko dla phase=F7, nie {phase!r}."
            )
        extra_argv += build_face_restore_argv(face_restore)

    phase_video_backend: str | None = None
    if video_backend is not None:
        if phase == "F7":
            extra_argv += build_video_backend_argv(video_backend)
        elif phase == "F6":
            phase_video_backend = video_backend
        else:
            raise HTTPException(
                422, f"video_backend jest obsługiwane tylko dla phase=F6/F7, nie {phase!r}."
            )

    if static_keyframe is not None or static_keyframe_source is not None:
        if phase != "F7":
            raise HTTPException(
                422,
                f"static_keyframe/static_keyframe_source jest obsługiwane tylko "
                f"dla phase=F7, nie {phase!r}.",
            )
        if static_keyframe_source is not None and static_keyframe_source not in ("studio", "per_speaker"):
            raise HTTPException(
                422,
                "static_keyframe_source musi być 'studio' albo 'per_speaker'.",
            )
        extra_argv += build_static_keyframe_argv(static_keyframe, static_keyframe_source)

    if resume:
        if phase not in ("F6", "F6n"):
            raise HTTPException(
                422, f"resume jest obsługiwane tylko dla phase=F6/F6n, nie {phase!r}."
            )
        extra_argv += ["--resume"]

    if style is not None:
        if phase != "F2n_kf":
            raise HTTPException(
                422, f"style jest obsługiwane tylko dla phase=F2n_kf, nie {phase!r}."
            )
        extra_argv += ["--style", style]

    if only_scene is not None:
        if phase not in ("F6n", "F7n"):
            raise HTTPException(
                422,
                f"only_scene jest obsługiwane tylko dla phase=F6n/F7n, nie {phase!r}. "
                "F4n przetwarza wszystkie sceny w jednym przebiegu (brak flagi testowej).",
            )
        extra_argv += ["--only-scene", str(only_scene)]

    if max_scenes is not None:
        if phase not in ("F6n", "F7n"):
            raise HTTPException(
                422, f"max_scenes jest obsługiwane tylko dla phase=F6n/F7n, nie {phase!r}."
            )
        extra_argv += ["--max-scenes", str(max_scenes)]

    try:
        job = _jobs.start_phase(
            phase, podcast_id, log_dir=_job_log_dir(), extra_argv=extra_argv,
            video_backend=phase_video_backend,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

    return JobOut.from_job(job)


@app.get("/status/{job_id}", response_model=JobOut)
def get_status(job_id: str) -> JobOut:
    job = _jobs.get(job_id)
    if job is None:
        raise HTTPException(404, f"Nieznany job_id: {job_id}")
    return JobOut.from_job(job)


@app.get("/jobs/{job_id}/log", response_class=PlainTextResponse)
def get_job_log(job_id: str) -> str:
    job = _jobs.get(job_id)
    if job is None:
        raise HTTPException(404, f"Nieznany job_id: {job_id}")
    if job.log_path is None or not job.log_path.exists():
        raise HTTPException(404, f"Brak logu dla joba {job_id}")
    try:
        return job.log_path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise HTTPException(404, f"Nie udało się odczytać logu: {exc}") from exc


@app.get("/jobs", response_model=list[JobOut])
def get_jobs(podcast_id: str | None = None) -> list[JobOut]:
    return [JobOut.from_job(j) for j in _jobs.list_jobs(podcast_id=podcast_id)]


class RangeJobOut(BaseModel):
    range_job_id: str
    podcast_id: str
    phases: list[str]
    status: str
    current_phase: str | None
    started_at: float
    finished_at: float | None
    error: str | None
    phase_jobs: list[JobOut]

    @staticmethod
    def from_range_job(range_job: RangeJob, phase_jobs: list[Job]) -> "RangeJobOut":
        return RangeJobOut(
            range_job_id=range_job.range_job_id,
            podcast_id=range_job.podcast_id,
            phases=range_job.phases,
            status=range_job.status,
            current_phase=range_job.current_phase,
            started_at=range_job.started_at,
            finished_at=range_job.finished_at,
            error=range_job.error,
            phase_jobs=[JobOut.from_job(j) for j in phase_jobs],
        )


@app.post("/run_range", response_model=RangeJobOut)
def run_range(
    podcast_id: str,
    from_phase: str = Query(...),
    to_phase: str = Query(...),
) -> RangeJobOut:
    output_root = get_output_root()
    if not (output_root / podcast_id).exists():
        raise HTTPException(404, f"Nie znaleziono odcinka: {podcast_id}")

    try:
        range_job = _ranges.start_range(podcast_id, from_phase, to_phase, log_dir=_job_log_dir())
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

    return RangeJobOut.from_range_job(range_job, _ranges.jobs_for(range_job))


@app.get("/run_range/{range_job_id}", response_model=RangeJobOut)
def get_range_status(range_job_id: str) -> RangeJobOut:
    range_job = _ranges.get(range_job_id)
    if range_job is None:
        raise HTTPException(404, f"Nieznany range_job_id: {range_job_id}")
    return RangeJobOut.from_range_job(range_job, _ranges.jobs_for(range_job))


class VoiceSampleOut(BaseModel):
    filename: str
    relative_path: str
    size_bytes: int

    @staticmethod
    def from_sample(sample: VoiceSample) -> "VoiceSampleOut":
        return VoiceSampleOut(
            filename=sample.filename,
            relative_path=sample.relative_path,
            size_bytes=sample.size_bytes,
        )


@app.get("/speakers/builtin", response_model=list[str])
def get_builtin_speakers() -> list[str]:
    try:
        return list_builtin_speakers()
    except FileNotFoundError as exc:
        raise HTTPException(500, str(exc)) from exc


@app.get("/voices", response_model=list[VoiceSampleOut])
def get_voice_samples() -> list[VoiceSampleOut]:
    return [VoiceSampleOut.from_sample(s) for s in list_voice_samples()]


@app.post("/voices", response_model=VoiceSampleOut)
async def upload_voice_sample(file: UploadFile = File(...)) -> VoiceSampleOut:
    if file.filename is None:
        raise HTTPException(422, "Brak nazwy pliku w uploadzie.")
    content = await file.read()
    try:
        sample = save_voice_sample(file.filename, content)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return VoiceSampleOut.from_sample(sample)


@app.delete("/voices/{filename}")
def delete_voice(filename: str) -> dict:
    deleted = delete_voice_sample(filename)
    return {"status": "ok", "deleted": deleted}


@app.get("/artifacts/{podcast_id}", response_model=PodcastArtifacts)
def get_artifacts(podcast_id: str) -> PodcastArtifacts:
    try:
        return list_artifacts(podcast_id)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc


@app.get("/config/{podcast_id}")
def get_config_override(podcast_id: str) -> dict:
    try:
        return read_override(podcast_id)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc


@app.post("/config/{podcast_id}")
def post_config_override(podcast_id: str, override: ConfigOverrideIn) -> dict:
    try:
        write_override(podcast_id, override.model_dump(exclude_none=False))
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"status": "ok"}


@app.delete("/config/{podcast_id}")
def delete_config_override(podcast_id: str) -> dict:
    try:
        deleted = delete_override(podcast_id)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    return {"status": "ok", "deleted": deleted}


class ReelsIngestOut(BaseModel):
    episode_id: str


class ReelsSelectIn(BaseModel):
    candidate_id: str
    hook_index: int | None = None
    production_status: str | None = None


@app.get("/reels/cultures")
def reels_cultures() -> list[dict]:
    return [{"id": cid, "label": c["label"]} for cid, c in REELS_CULTURES.items()]


@app.get("/reels/episodes", response_model=list[str])
def reels_episodes() -> list[str]:
    return reels_list_episodes()


@app.post("/reels/ingest", response_model=ReelsIngestOut)
async def reels_ingest(
    file: UploadFile = File(...),
    title: str = Form(...),
    article_url: str = Form(...),
    culture: str = Form(...),
) -> ReelsIngestOut:
    content = await file.read()
    try:
        episode_id = reels_create_episode(
            title=title,
            article_url=article_url,
            source_filename=file.filename or "source.txt",
            source_bytes=content,
            culture=culture,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return ReelsIngestOut(episode_id=episode_id)


@app.get("/reels/candidates/{episode_id}")
def reels_candidates(episode_id: str) -> dict:
    if not reels_episode_dir(episode_id).exists():
        raise HTTPException(404, f"Nie znaleziono odcinka Rolki: {episode_id}")
    try:
        return reels_with_artifact_status(episode_id, reels_read_candidates(episode_id))
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc


@app.post("/reels/candidates/{episode_id}/select")
def reels_select(episode_id: str, payload: ReelsSelectIn) -> dict:
    if not reels_episode_dir(episode_id).exists():
        raise HTTPException(404, f"Nie znaleziono odcinka Rolki: {episode_id}")
    try:
        return reels_update_candidate(
            episode_id,
            payload.candidate_id,
            hook_index=payload.hook_index,
            production_status=payload.production_status,
        )
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.post("/reels/run_r1/{episode_id}", response_model=JobOut)
def reels_run_r1(
    episode_id: str,
    min_candidates: int | None = Query(default=None),
    max_candidates: int | None = Query(default=None),
) -> JobOut:
    if not reels_episode_dir(episode_id).exists():
        raise HTTPException(404, f"Nie znaleziono odcinka Rolki: {episode_id}")
    extra_argv: list[str] = []
    if min_candidates is not None:
        extra_argv += ["--min-candidates", str(min_candidates)]
    if max_candidates is not None:
        extra_argv += ["--max-candidates", str(max_candidates)]
    try:
        job = _jobs.start_phase(
            "R1", episode_id, log_dir=_job_log_dir(), extra_argv=extra_argv,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return JobOut.from_job(job)


class ReelsSettingsIn(BaseModel):
    api_key: str | None = None
    model: str | None = None
    delay_s: float | None = None


@app.get("/reels/keyframe_settings")
def reels_keyframe_settings_get() -> dict:
    s = reels_read_settings()
    return {
        "api_key_set": bool(s.get("api_key")),
        "model": s.get("model"),
        "delay_s": s.get("delay_s"),
    }


@app.post("/reels/keyframe_settings")
def reels_keyframe_settings_set(payload: ReelsSettingsIn) -> dict:
    s = reels_write_settings(payload.api_key, payload.model, payload.delay_s)
    return {
        "api_key_set": bool(s.get("api_key")),
        "model": s.get("model"),
        "delay_s": s.get("delay_s"),
    }


@app.get("/reels/keyframe/{episode_id}/{candidate_id}/{scene_id}")
def reels_keyframe_image(episode_id: str, candidate_id: str, scene_id: str) -> FileResponse:
    path = reels_episode_dir(episode_id) / "keyframes" / candidate_id / f"{scene_id}.png"
    if not path.exists():
        raise HTTPException(404, f"Brak keyframe: {episode_id}/{candidate_id}/{scene_id}")
    return FileResponse(path, media_type="image/png")


@app.post("/reels/run_r3/{episode_id}", response_model=JobOut)
def reels_run_r3(
    episode_id: str,
    candidate_id: str | None = Query(default=None),
    only_scene: str | None = Query(default=None),
    per_scene: bool = Query(default=False),
    mode: str | None = Query(default=None),
) -> JobOut:
    if not reels_episode_dir(episode_id).exists():
        raise HTTPException(404, f"Nie znaleziono odcinka Rolki: {episode_id}")
    if only_scene and not candidate_id:
        raise HTTPException(422, "only_scene wymaga candidate_id")
    tryb = mode or ("per-scene" if per_scene else "single")
    if tryb not in ("single", "cards", "per-scene"):
        raise HTTPException(422, f"Nieznany mode: {tryb!r} "
                                 f"(single, cards, per-scene)")
    extra_argv: list[str] = []
    if candidate_id:
        extra_argv += ["--candidate", candidate_id]
    if only_scene:
        extra_argv += ["--only-scene", only_scene]
    extra_argv += ["--mode", tryb]
    try:
        job = _jobs.start_phase(
            "R3P", episode_id, log_dir=_job_log_dir(), extra_argv=extra_argv,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return JobOut.from_job(job)


@app.get("/reels/audio/{episode_id}/{candidate_id}/{scene_id}")
def reels_audio_file(episode_id: str, candidate_id: str, scene_id: str) -> FileResponse:
    path = reels_episode_dir(episode_id) / "audio" / candidate_id / f"{scene_id}.wav"
    if not path.exists():
        raise HTTPException(404, f"Brak audio: {episode_id}/{candidate_id}/{scene_id}")
    return FileResponse(path, media_type="audio/wav")


@app.post("/reels/run_r4/{episode_id}", response_model=JobOut)
def reels_run_r4(
    episode_id: str,
    candidate_id: str | None = Query(default=None),
    only_scene: str | None = Query(default=None),
) -> JobOut:
    if not reels_episode_dir(episode_id).exists():
        raise HTTPException(404, f"Nie znaleziono odcinka Rolki: {episode_id}")
    if only_scene and not candidate_id:
        raise HTTPException(422, "only_scene wymaga candidate_id")
    extra_argv: list[str] = []
    if candidate_id:
        extra_argv += ["--candidate", candidate_id]
    if only_scene:
        extra_argv += ["--only-scene", only_scene]
    try:
        job = _jobs.start_phase(
            "R4", episode_id, log_dir=_job_log_dir(), extra_argv=extra_argv,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return JobOut.from_job(job)

class ReelsVoiceIn(BaseModel):
    wav: str = ""


@app.get("/reels/tts_voice/{episode_id}")
def reels_tts_voice_get(episode_id: str) -> dict:
    try:
        state = reels_read_episode(episode_id)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    return {"wav": state.get("tts_voice_wav", "")}


@app.post("/reels/tts_voice/{episode_id}")
def reels_tts_voice_set(episode_id: str, payload: ReelsVoiceIn) -> dict:
    try:
        state = reels_set_tts_voice(episode_id, payload.wav)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    return {"wav": state.get("tts_voice_wav", "")}


@app.post("/reels/run_r5/{episode_id}", response_model=JobOut)
def reels_run_r5(
    episode_id: str,
    candidate_id: str | None = Query(default=None),
    only_scene: str | None = Query(default=None),
) -> JobOut:
    if not reels_episode_dir(episode_id).exists():
        raise HTTPException(404, f"Nie znaleziono odcinka Rolki: {episode_id}")
    if only_scene and not candidate_id:
        raise HTTPException(422, "only_scene wymaga candidate_id")
    extra_argv: list[str] = []
    if candidate_id:
        extra_argv += ["--candidate", candidate_id]
    if only_scene:
        extra_argv += ["--only-scene", only_scene]
    try:
        job = _jobs.start_phase(
            "R5", episode_id, log_dir=_job_log_dir(), extra_argv=extra_argv,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return JobOut.from_job(job)


@app.get("/reels/clip/{episode_id}/{candidate_id}/{clip_id}")
def reels_clip_video(episode_id: str, candidate_id: str, clip_id: str) -> FileResponse:
    path = reels_episode_dir(episode_id) / "clips" / candidate_id / f"{clip_id}.mp4"
    if not path.exists():
        raise HTTPException(404, f"Brak klipu: {episode_id}/{candidate_id}/{clip_id}")
    return FileResponse(path, media_type="video/mp4")


@app.post("/reels/run_r6e/{episode_id}", response_model=JobOut)
def reels_run_r6e(
    episode_id: str,
    candidate_id: str | None = Query(default=None),
    force_all: bool = Query(default=False),
) -> JobOut:
    if not reels_episode_dir(episode_id).exists():
        raise HTTPException(404, f"Nie znaleziono odcinka Rolki: {episode_id}")
    extra_argv: list[str] = []
    if candidate_id:
        extra_argv += ["--candidate", candidate_id]
    if force_all:
        extra_argv += ["--all"]
    try:
        job = _jobs.start_phase(
            "R6E", episode_id, log_dir=_job_log_dir(), extra_argv=extra_argv,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return JobOut.from_job(job)


@app.post("/reels/run_r6/{episode_id}", response_model=JobOut)
def reels_run_r6(
    episode_id: str,
    candidate_id: str | None = Query(default=None),
    only_scene: str | None = Query(default=None),
    device: str | None = Query(default=None),
    max_clips: int | None = Query(default=None),
    steps: int | None = Query(default=None),
    guidance: float | None = Query(default=None),
    max_frames: int | None = Query(default=None),
    offload: str | None = Query(default=None),
    no_resume: bool = Query(default=False),
    engine: str | None = Query(default=None),
    audio_sync: bool = Query(default=False),
) -> JobOut:
    if not reels_episode_dir(episode_id).exists():
        raise HTTPException(404, f"Nie znaleziono odcinka Rolki: {episode_id}")
    if only_scene and not candidate_id:
        raise HTTPException(422, "only_scene wymaga candidate_id")

    engine = (engine or "wan").strip().lower()
    if engine != "wan":
        raise HTTPException(
            422, f"Nieznany engine: {engine!r} (dostepny: wan)"
        )

    extra_argv: list[str] = []
    if candidate_id:
        extra_argv += ["--candidate", candidate_id]
    if only_scene:
        extra_argv += ["--only-scene", only_scene]
    if device:
        extra_argv += ["--device", device]
    if max_clips is not None:
        extra_argv += ["--max-clips", str(max_clips)]
    if steps is not None:
        extra_argv += ["--steps", str(steps)]
    if guidance is not None:
        extra_argv += ["--guidance", str(guidance)]
    if no_resume:
        extra_argv += ["--no-resume"]
    try:
        job = _jobs.start_phase(
            "R6",
            episode_id, log_dir=_job_log_dir(), extra_argv=extra_argv,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return JobOut.from_job(job)


@app.get("/reels/final/{episode_id}/{candidate_id}")
def reels_final_video(episode_id: str, candidate_id: str) -> FileResponse:
    path = reels_episode_dir(episode_id) / "final" / f"{candidate_id}.mp4"
    if not path.exists():
        raise HTTPException(404, f"Brak zmontowanej rolki: {episode_id}/{candidate_id}")
    return FileResponse(path, media_type="video/mp4")


@app.get("/reels/segment/{episode_id}/{candidate_id}/{scene_id}")
def reels_segment_video(episode_id: str, candidate_id: str, scene_id: str) -> FileResponse:
    path = reels_episode_dir(episode_id) / "segments" / candidate_id / f"{scene_id}.mp4"
    if not path.exists():
        raise HTTPException(404, f"Brak segmentu: {episode_id}/{candidate_id}/{scene_id}")
    return FileResponse(path, media_type="video/mp4")


@app.post("/reels/run_r7/{episode_id}", response_model=JobOut)
def reels_run_r7(
    episode_id: str,
    candidate_id: str | None = Query(default=None),
    only_scene: str | None = Query(default=None),
    scenes_only: bool = Query(default=False),
    no_resume: bool = Query(default=False),
) -> JobOut:
    if not reels_episode_dir(episode_id).exists():
        raise HTTPException(404, f"Nie znaleziono odcinka Rolki: {episode_id}")
    if only_scene and not candidate_id:
        raise HTTPException(422, "only_scene wymaga candidate_id")
    extra_argv: list[str] = []
    if candidate_id:
        extra_argv += ["--candidate", candidate_id]
    if only_scene:
        extra_argv += ["--only-scene", only_scene]
    if scenes_only:
        extra_argv += ["--scenes-only"]
    if no_resume:
        extra_argv += ["--no-resume"]
    try:
        job = _jobs.start_phase(
            "R7", episode_id, log_dir=_job_log_dir(), extra_argv=extra_argv,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return JobOut.from_job(job)


@app.get("/reels/fonts")
def reels_fonts(refresh: bool = Query(default=False)) -> dict:
    from src.common.fonts import FONTS_DIR, list_fonts
    fonts = list_fonts()
    return {"fonts": fonts, "count": len(fonts), "skipped": 0,
            "dirs": [str(FONTS_DIR)], "cached": False}


@app.get("/reels/subtitle_preview")
def reels_subtitle_preview(
    text: str = Query(default="Trzy slowa naraz"),
    font_path: str = Query(default=""),
    font_size: int = Query(default=46),
    width: int = Query(default=720),
    text_color: str = Query(default="#FFFFFF"),
    outline_color: str = Query(default="#000000"),
    outline_width: int = Query(default=0),
    glow: bool = Query(default=False),
    glow_color: str = Query(default="#FFC864"),
    glow_radius: int = Query(default=0),
    rotation: float = Query(default=0.0),
) -> Response:
    import io as _io

    from PIL import Image

    from src.reels.r7_assembly import _resolve_font, render_text_image

    style = {
        "text_color": text_color, "outline_color": outline_color,
        "outline_width": outline_width, "glow": glow,
        "glow_color": glow_color, "glow_radius": glow_radius,
        "rotation": rotation,
    }
    rendered = render_text_image(text, width, 200, _resolve_font(font_path),
                                 font_size, style).convert("RGBA")
    overlay = Image.new("RGBA", (width, 260), (0, 0, 0, 0))
    overlay.paste(rendered, (0, (260 - rendered.height) // 2), rendered)
    bg = Image.new("RGBA", overlay.size, (40, 40, 40, 255))
    for y in range(0, overlay.size[1], 16):
        for x in range(0, overlay.size[0], 16):
            if (x // 16 + y // 16) % 2 == 0:
                bg.paste((150, 150, 150, 255), (x, y, x + 16, y + 16))
    bg.alpha_composite(overlay)
    buf = _io.BytesIO()
    bg.convert("RGB").save(buf, format="PNG")
    return Response(content=buf.getvalue(), media_type="image/png")


@app.get("/reels/subtitles/{episode_id}")
def reels_subtitles_get(episode_id: str) -> dict:
    from src.reels.r7_assembly import SECTIONS, STYLES, _cfg, migrate_legacy

    try:
        state = reels_read_episode(episode_id)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    acfg = _cfg(load_config(), episode_id)
    stored = migrate_legacy(state.get("subtitles") or {})
    return {
        "sections": list(SECTIONS),
        "override": {name: stored.get(name, {}) for name in SECTIONS},
        "effective": {name: acfg[name] for name in SECTIONS},
        "styles": STYLES,
    }


class ReelsSubtitlesIn(BaseModel):
    settings: dict = {}


@app.post("/reels/subtitles/{episode_id}")
def reels_subtitles_set(episode_id: str, payload: ReelsSubtitlesIn) -> dict:
    from src.reels.r7_assembly import SECTIONS

    settings = payload.settings or {}
    unknown = [k for k in settings if k not in SECTIONS]
    if unknown:
        raise HTTPException(422, f"nieznane sekcje: {unknown}; dozwolone: {list(SECTIONS)}")
    try:
        reels_set_subtitles(episode_id, settings)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    return reels_subtitles_get(episode_id)


@app.post("/reels/run_all/{episode_id}", response_model=JobOut)
def reels_run_all(
    episode_id: str,
    candidate_id: str | None = Query(default=None),
    assembly: str = Query(default="full"),
    from_phase: str = Query(default="R1"),
    to_phase: str = Query(default="R7"),
    min_candidates: int | None = Query(default=None),
    max_candidates: int | None = Query(default=None),
) -> JobOut:
    if not reels_episode_dir(episode_id).exists():
        raise HTTPException(404, f"Nie znaleziono odcinka Rolki: {episode_id}")
    if assembly not in ("full", "scenes", "both"):
        raise HTTPException(422, "assembly musi byc: full, scenes albo both")
    extra_argv: list[str] = ["--assembly", assembly,
                             "--from-phase", from_phase, "--to-phase", to_phase]
    if candidate_id:
        extra_argv += ["--candidate", candidate_id]
    if min_candidates is not None:
        extra_argv += ["--min-candidates", str(min_candidates)]
    if max_candidates is not None:
        extra_argv += ["--max-candidates", str(max_candidates)]
    try:
        job = _jobs.start_phase(
            "RALL", episode_id, log_dir=_job_log_dir(), extra_argv=extra_argv,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return JobOut.from_job(job)


@app.post("/reels/run_r2/{episode_id}", response_model=JobOut)
def reels_run_r2(
    episode_id: str,
    candidate_id: str | None = Query(default=None),
    only_scene: str | None = Query(default=None),
) -> JobOut:
    raise HTTPException(
        410,
        "Faza R2 (opisy graficzne) zostala usunieta — keyframe'y pochodza "
        "teraz z puli klatek (R3P losuje z keyframes/<kultura>/). Nic nie "
        "trzeba uruchamiac: po R1 przejdz od razu do R3P.",
    )


class WanAudioIngestOut(BaseModel):
    episode_id: str


class WanAudioSelectIn(BaseModel):
    candidate_id: str
    hook_index: int | None = None
    production_status: str | None = None


@app.get("/wan_audio/cultures")
def wan_audio_cultures() -> list[dict]:
    return [{"id": cid, "label": c["label"]} for cid, c in WA_CULTURES.items()]


@app.get("/wan_audio/episodes", response_model=list[str])
def wan_audio_episodes() -> list[str]:
    return wa_list_episodes()


@app.post("/wan_audio/ingest", response_model=WanAudioIngestOut)
async def wan_audio_ingest(
    file: UploadFile = File(...),
    title: str = Form(...),
    article_url: str = Form(...),
    culture: str = Form(...),
) -> WanAudioIngestOut:
    content = await file.read()
    try:
        episode_id = wa_create_episode(
            title=title,
            article_url=article_url,
            source_filename=file.filename or "source.txt",
            source_bytes=content,
            culture=culture,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return WanAudioIngestOut(episode_id=episode_id)


@app.get("/wan_audio/candidates/{episode_id}")
def wan_audio_candidates(episode_id: str) -> dict:
    if not wa_episode_dir(episode_id).exists():
        raise HTTPException(404, f"Nie znaleziono odcinka Wan Audio: {episode_id}")
    try:
        return wa_with_artifact_status(episode_id, wa_read_candidates(episode_id))
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc


@app.post("/wan_audio/candidates/{episode_id}/select")
def wan_audio_select(episode_id: str, payload: WanAudioSelectIn) -> dict:
    if not wa_episode_dir(episode_id).exists():
        raise HTTPException(404, f"Nie znaleziono odcinka Wan Audio: {episode_id}")
    try:
        return wa_update_candidate(
            episode_id, payload.candidate_id,
            hook_index=payload.hook_index,
            production_status=payload.production_status,
        )
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.post("/wan_audio/run_w1/{episode_id}", response_model=JobOut)
def wan_audio_run_w1(
    episode_id: str,
    min_candidates: int | None = Query(default=None),
    max_candidates: int | None = Query(default=None),
) -> JobOut:
    if not wa_episode_dir(episode_id).exists():
        raise HTTPException(404, f"Nie znaleziono odcinka Wan Audio: {episode_id}")
    extra_argv: list[str] = []
    if min_candidates is not None:
        extra_argv += ["--min-candidates", str(min_candidates)]
    if max_candidates is not None:
        extra_argv += ["--max-candidates", str(max_candidates)]
    try:
        job = _jobs.start_phase("W1", episode_id, log_dir=_job_log_dir(), extra_argv=extra_argv)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return JobOut.from_job(job)


class WanAudioSettingsIn(BaseModel):
    api_key: str | None = None
    model: str | None = None
    delay_s: float | None = None


@app.get("/wan_audio/keyframe_settings")
def wan_audio_keyframe_settings_get() -> dict:
    s = wa_read_settings()
    return {"api_key_set": bool(s.get("api_key")), "model": s.get("model"),
            "delay_s": s.get("delay_s")}


@app.post("/wan_audio/keyframe_settings")
def wan_audio_keyframe_settings_set(payload: WanAudioSettingsIn) -> dict:
    s = wa_write_settings(payload.api_key, payload.model, payload.delay_s)
    return {"api_key_set": bool(s.get("api_key")), "model": s.get("model"),
            "delay_s": s.get("delay_s")}


@app.get("/wan_audio/keyframe/{episode_id}/{candidate_id}/{scene_id}")
def wan_audio_keyframe_image(episode_id: str, candidate_id: str, scene_id: str) -> FileResponse:
    path = wa_episode_dir(episode_id) / "keyframes" / candidate_id / f"{scene_id}.png"
    if not path.exists():
        raise HTTPException(404, f"Brak keyframe: {episode_id}/{candidate_id}/{scene_id}")
    return FileResponse(path, media_type="image/png")


@app.post("/wan_audio/run_w3/{episode_id}", response_model=JobOut)
def wan_audio_run_w3(
    episode_id: str,
    candidate_id: str | None = Query(default=None),
    only_scene: str | None = Query(default=None),
    per_scene: bool = Query(default=False),
    mode: str | None = Query(default=None),
) -> JobOut:
    if not wa_episode_dir(episode_id).exists():
        raise HTTPException(404, f"Nie znaleziono odcinka Wan Audio: {episode_id}")
    if only_scene and not candidate_id:
        raise HTTPException(422, "only_scene wymaga candidate_id")
    tryb = mode or ("per-scene" if per_scene else "single")
    if tryb not in ("single", "cards", "per-scene"):
        raise HTTPException(422, f"Nieznany mode: {tryb!r} (single, cards, per-scene)")
    extra_argv: list[str] = []
    if candidate_id:
        extra_argv += ["--candidate", candidate_id]
    if only_scene:
        extra_argv += ["--only-scene", only_scene]
    extra_argv += ["--mode", tryb]
    try:
        job = _jobs.start_phase("W3", episode_id, log_dir=_job_log_dir(), extra_argv=extra_argv)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return JobOut.from_job(job)


@app.get("/wan_audio/audio/{episode_id}/{candidate_id}/{scene_id}")
def wan_audio_audio_file(episode_id: str, candidate_id: str, scene_id: str) -> FileResponse:
    path = wa_episode_dir(episode_id) / "audio" / candidate_id / f"{scene_id}.wav"
    if not path.exists():
        raise HTTPException(404, f"Brak audio: {episode_id}/{candidate_id}/{scene_id}")
    return FileResponse(path, media_type="audio/wav")


@app.post("/wan_audio/run_w4/{episode_id}", response_model=JobOut)
def wan_audio_run_w4(
    episode_id: str,
    candidate_id: str | None = Query(default=None),
    only_scene: str | None = Query(default=None),
) -> JobOut:
    if not wa_episode_dir(episode_id).exists():
        raise HTTPException(404, f"Nie znaleziono odcinka Wan Audio: {episode_id}")
    if only_scene and not candidate_id:
        raise HTTPException(422, "only_scene wymaga candidate_id")
    extra_argv: list[str] = []
    if candidate_id:
        extra_argv += ["--candidate", candidate_id]
    if only_scene:
        extra_argv += ["--only-scene", only_scene]
    try:
        job = _jobs.start_phase("W4", episode_id, log_dir=_job_log_dir(), extra_argv=extra_argv)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return JobOut.from_job(job)


class WanAudioVoiceIn(BaseModel):
    wav: str = ""


@app.get("/wan_audio/tts_voice/{episode_id}")
def wan_audio_tts_voice_get(episode_id: str) -> dict:
    try:
        state = wa_read_episode(episode_id)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    return {"wav": state.get("tts_voice_wav", "")}


@app.post("/wan_audio/tts_voice/{episode_id}")
def wan_audio_tts_voice_set(episode_id: str, payload: WanAudioVoiceIn) -> dict:
    try:
        state = wa_set_tts_voice(episode_id, payload.wav)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    return {"wav": state.get("tts_voice_wav", "")}


class WanAudioResolutionIn(BaseModel):
    width: int | None = None
    height: int | None = None


@app.get("/wan_audio/video_resolution/{episode_id}")
def wan_audio_video_resolution_get(episode_id: str) -> dict:
    try:
        state = wa_read_episode(episode_id)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    return {"width": state.get("video_width"), "height": state.get("video_height")}


@app.post("/wan_audio/video_resolution/{episode_id}")
def wan_audio_video_resolution_set(episode_id: str, payload: WanAudioResolutionIn) -> dict:
    try:
        state = wa_set_video_resolution(episode_id, payload.width, payload.height)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    return {"width": state.get("video_width"), "height": state.get("video_height")}


class WanAudioUpscaleIn(BaseModel):
    upscale: bool | None = None
    seedvr2: bool | None = None
    skip_black_hold: bool | None = None


@app.get("/wan_audio/upscale_settings/{episode_id}")
def wan_audio_upscale_get(episode_id: str) -> dict:
    try:
        state = wa_read_episode(episode_id)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    return {"upscale": state.get("upscale"), "seedvr2": state.get("seedvr2"),
            "skip_black_hold": state.get("scene_skip_black_hold")}


@app.post("/wan_audio/upscale_settings/{episode_id}")
def wan_audio_upscale_set(episode_id: str, payload: WanAudioUpscaleIn) -> dict:
    try:
        state = wa_set_upscale(episode_id, payload.upscale, payload.seedvr2,
                                payload.skip_black_hold)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    return {"upscale": state.get("upscale"), "seedvr2": state.get("seedvr2"),
            "skip_black_hold": state.get("scene_skip_black_hold")}


@app.post("/wan_audio/run_w5/{episode_id}", response_model=JobOut)
def wan_audio_run_w5(
    episode_id: str,
    candidate_id: str | None = Query(default=None),
    only_scene: str | None = Query(default=None),
) -> JobOut:
    if not wa_episode_dir(episode_id).exists():
        raise HTTPException(404, f"Nie znaleziono odcinka Wan Audio: {episode_id}")
    if only_scene and not candidate_id:
        raise HTTPException(422, "only_scene wymaga candidate_id")
    extra_argv: list[str] = []
    if candidate_id:
        extra_argv += ["--candidate", candidate_id]
    if only_scene:
        extra_argv += ["--only-scene", only_scene]
    try:
        job = _jobs.start_phase("W5", episode_id, log_dir=_job_log_dir(), extra_argv=extra_argv)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return JobOut.from_job(job)


@app.get("/wan_audio/clip/{episode_id}/{candidate_id}/{clip_id}")
def wan_audio_clip_video(episode_id: str, candidate_id: str, clip_id: str) -> FileResponse:
    path = wa_episode_dir(episode_id) / "clips" / candidate_id / f"{clip_id}.mp4"
    if not path.exists():
        raise HTTPException(404, f"Brak klipu: {episode_id}/{candidate_id}/{clip_id}")
    return FileResponse(path, media_type="video/mp4")


@app.post("/wan_audio/run_w6/{episode_id}", response_model=JobOut)
def wan_audio_run_w6(
    episode_id: str,
    candidate_id: str | None = Query(default=None),
    only_scene: str | None = Query(default=None),
    max_clips: int | None = Query(default=None),
    use_lora: bool | None = Query(default=None),
    width: int | None = Query(default=None),
    height: int | None = Query(default=None),
    no_resume: bool = Query(default=False),
) -> JobOut:
    if not wa_episode_dir(episode_id).exists():
        raise HTTPException(404, f"Nie znaleziono odcinka Wan Audio: {episode_id}")
    if only_scene and not candidate_id:
        raise HTTPException(422, "only_scene wymaga candidate_id")
    extra_argv: list[str] = []
    if candidate_id:
        extra_argv += ["--candidate", candidate_id]
    if only_scene:
        extra_argv += ["--only-scene", only_scene]
    if max_clips is not None:
        extra_argv += ["--max-clips", str(max_clips)]
    if use_lora is True:
        extra_argv += ["--use-lora"]
    elif use_lora is False:
        extra_argv += ["--no-lora"]
    if width is not None:
        extra_argv += ["--width", str(width)]
    if height is not None:
        extra_argv += ["--height", str(height)]
    if no_resume:
        extra_argv += ["--no-resume"]
    try:
        job = _jobs.start_phase("W6", episode_id, log_dir=_job_log_dir(), extra_argv=extra_argv)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return JobOut.from_job(job)


@app.get("/wan_audio/final/{episode_id}/{candidate_id}")
def wan_audio_final_video(episode_id: str, candidate_id: str) -> FileResponse:
    path = wa_episode_dir(episode_id) / "final" / f"{candidate_id}.mp4"
    if not path.exists():
        raise HTTPException(404, f"Brak finalnego wideo: {episode_id}/{candidate_id}")
    return FileResponse(path, media_type="video/mp4")


@app.get("/wan_audio/segment/{episode_id}/{candidate_id}/{scene_id}")
def wan_audio_segment_video(episode_id: str, candidate_id: str, scene_id: str) -> FileResponse:
    path = wa_episode_dir(episode_id) / "segments" / candidate_id / f"{scene_id}.mp4"
    if not path.exists():
        raise HTTPException(404, f"Brak segmentu: {episode_id}/{candidate_id}/{scene_id}")
    return FileResponse(path, media_type="video/mp4")


@app.post("/wan_audio/run_w7/{episode_id}", response_model=JobOut)
def wan_audio_run_w7(
    episode_id: str,
    candidate_id: str | None = Query(default=None),
    only_scene: str | None = Query(default=None),
    scenes_only: bool = Query(default=False),
    no_resume: bool = Query(default=False),
    upscale: bool | None = Query(default=None),
    seedvr2: bool | None = Query(default=None),
    skip_black_hold: bool | None = Query(default=None),
) -> JobOut:
    if not wa_episode_dir(episode_id).exists():
        raise HTTPException(404, f"Nie znaleziono odcinka Wan Audio: {episode_id}")
    if only_scene and not candidate_id:
        raise HTTPException(422, "only_scene wymaga candidate_id")
    extra_argv: list[str] = []
    if candidate_id:
        extra_argv += ["--candidate", candidate_id]
    if only_scene:
        extra_argv += ["--only-scene", only_scene]
    if scenes_only:
        extra_argv += ["--scenes-only"]
    if no_resume:
        extra_argv += ["--no-resume"]
    if upscale is True:
        extra_argv += ["--upscale"]
    elif upscale is False:
        extra_argv += ["--no-upscale"]
    if seedvr2 is True:
        extra_argv += ["--seedvr2"]
    elif seedvr2 is False:
        extra_argv += ["--no-seedvr2"]
    if skip_black_hold is True:
        extra_argv += ["--skip-black-hold"]
    elif skip_black_hold is False:
        extra_argv += ["--no-skip-black-hold"]
    try:
        job = _jobs.start_phase("W7", episode_id, log_dir=_job_log_dir(), extra_argv=extra_argv)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return JobOut.from_job(job)


@app.get("/wan_audio/fonts")
def wan_audio_fonts(refresh: bool = Query(default=False)) -> dict:
    return reels_fonts(refresh=refresh)


@app.get("/wan_audio/subtitle_preview")
def wan_audio_subtitle_preview(
    text: str = Query(default="Trzy slowa naraz"),
    font_path: str = Query(default=""),
    font_size: int = Query(default=46),
    width: int = Query(default=720),
    text_color: str = Query(default="#FFFFFF"),
    outline_color: str = Query(default="#000000"),
    outline_width: int = Query(default=0),
    glow: bool = Query(default=False),
    glow_color: str = Query(default="#FFC864"),
    glow_radius: int = Query(default=0),
    rotation: float = Query(default=0.0),
) -> Response:
    import io as _io

    from PIL import Image

    from src.rolki_wan_audio.w7_assembly import _resolve_font, render_text_image

    style = {
        "text_color": text_color, "outline_color": outline_color,
        "outline_width": outline_width, "glow": glow,
        "glow_color": glow_color, "glow_radius": glow_radius,
        "rotation": rotation,
    }
    rendered = render_text_image(text, width, 200, _resolve_font(font_path),
                                 font_size, style).convert("RGBA")
    overlay = Image.new("RGBA", (width, 260), (0, 0, 0, 0))
    overlay.paste(rendered, (0, (260 - rendered.height) // 2), rendered)
    bg = Image.new("RGBA", overlay.size, (40, 40, 40, 255))
    for y in range(0, overlay.size[1], 16):
        for x in range(0, overlay.size[0], 16):
            if (x // 16 + y // 16) % 2 == 0:
                bg.paste((150, 150, 150, 255), (x, y, x + 16, y + 16))
    bg.alpha_composite(overlay)
    buf = _io.BytesIO()
    bg.convert("RGB").save(buf, format="PNG")
    return Response(content=buf.getvalue(), media_type="image/png")


@app.get("/wan_audio/subtitles/{episode_id}")
def wan_audio_subtitles_get(episode_id: str) -> dict:
    from src.rolki_wan_audio.w7_assembly import SECTIONS, STYLES, _cfg, migrate_legacy

    try:
        state = wa_read_episode(episode_id)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    acfg = _cfg(load_config(), episode_id)
    stored = migrate_legacy(state.get("subtitles") or {})
    return {
        "sections": list(SECTIONS),
        "override": {name: stored.get(name, {}) for name in SECTIONS},
        "effective": {name: acfg[name] for name in SECTIONS},
        "styles": STYLES,
    }


class WanAudioSubtitlesIn(BaseModel):
    settings: dict = {}


@app.post("/wan_audio/subtitles/{episode_id}")
def wan_audio_subtitles_set(episode_id: str, payload: WanAudioSubtitlesIn) -> dict:
    from src.rolki_wan_audio.w7_assembly import SECTIONS

    settings = payload.settings or {}
    unknown = [k for k in settings if k not in SECTIONS]
    if unknown:
        raise HTTPException(422, f"nieznane sekcje: {unknown}; dozwolone: {list(SECTIONS)}")
    try:
        wa_set_subtitles(episode_id, settings)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    return wan_audio_subtitles_get(episode_id)


@app.post("/wan_audio/run_all/{episode_id}", response_model=JobOut)
def wan_audio_run_all(
    episode_id: str,
    candidate_id: str | None = Query(default=None),
    assembly: str = Query(default="full"),
    from_phase: str = Query(default="W1"),
    to_phase: str = Query(default="W7"),
    min_candidates: int | None = Query(default=None),
    max_candidates: int | None = Query(default=None),
    keyframe_source: str = Query(default="pool"),
) -> JobOut:
    if not wa_episode_dir(episode_id).exists():
        raise HTTPException(404, f"Nie znaleziono odcinka Wan Audio: {episode_id}")
    if assembly not in ("full", "scenes", "both"):
        raise HTTPException(422, "assembly musi byc: full, scenes albo both")
    if keyframe_source not in ("pool", "gemini"):
        raise HTTPException(422, "keyframe_source musi byc: pool albo gemini")
    extra_argv: list[str] = ["--assembly", assembly,
                             "--from-phase", from_phase, "--to-phase", to_phase,
                             "--keyframe-source", keyframe_source]
    if candidate_id:
        extra_argv += ["--candidate", candidate_id]
    if min_candidates is not None:
        extra_argv += ["--min-candidates", str(min_candidates)]
    if max_candidates is not None:
        extra_argv += ["--max-candidates", str(max_candidates)]
    try:
        job = _jobs.start_phase("WALL", episode_id, log_dir=_job_log_dir(), extra_argv=extra_argv)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return JobOut.from_job(job)


@app.post("/wan_audio/run_w2/{episode_id}", response_model=JobOut)
def wan_audio_run_w2(
    episode_id: str,
    candidate_id: str | None = Query(default=None),
    only_scene: str | None = Query(default=None),
) -> JobOut:
    if not wa_episode_dir(episode_id).exists():
        raise HTTPException(404, f"Nie znaleziono odcinka Wan Audio: {episode_id}")
    if only_scene and not candidate_id:
        raise HTTPException(422, "only_scene wymaga candidate_id")
    extra_argv: list[str] = []
    if candidate_id:
        extra_argv += ["--candidate", candidate_id]
    if only_scene:
        extra_argv += ["--only-scene", only_scene]
    try:
        job = _jobs.start_phase("W2", episode_id, log_dir=_job_log_dir(), extra_argv=extra_argv)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return JobOut.from_job(job)


@app.post("/wan_audio/run_w3_gemini/{episode_id}", response_model=JobOut)
def wan_audio_run_w3_gemini(
    episode_id: str,
    candidate_id: str | None = Query(default=None),
    only_scene: str | None = Query(default=None),
) -> JobOut:
    if not wa_episode_dir(episode_id).exists():
        raise HTTPException(404, f"Nie znaleziono odcinka Wan Audio: {episode_id}")
    if only_scene and not candidate_id:
        raise HTTPException(422, "only_scene wymaga candidate_id")
    extra_argv: list[str] = []
    if candidate_id:
        extra_argv += ["--candidate", candidate_id]
    if only_scene:
        extra_argv += ["--only-scene", only_scene]
    try:
        job = _jobs.start_phase("W3G", episode_id, log_dir=_job_log_dir(), extra_argv=extra_argv)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return JobOut.from_job(job)


class ApiVideoIngestOut(BaseModel):
    episode_id: str


class ApiVideoSelectIn(BaseModel):
    candidate_id: str
    hook_index: int | None = None
    production_status: str | None = None


@app.get("/api_video/cultures")
def api_video_cultures() -> list[dict]:
    return [{"id": cid, "label": c["label"]} for cid, c in AV_CULTURES.items()]


@app.get("/api_video/episodes", response_model=list[str])
def api_video_episodes() -> list[str]:
    return av_list_episodes()


@app.get("/api_video/models")
def api_video_models() -> dict:
    from src.api_video.a6_generate import FAL_VIDEO_MODELS, PROVIDERS
    return {
        "providers": sorted(PROVIDERS),
        "fal_models": [
            {"id": mid, "label": desc, "native_audio": audio}
            for mid, desc, audio in FAL_VIDEO_MODELS
        ],
    }


@app.post("/api_video/ingest", response_model=ApiVideoIngestOut)
async def api_video_ingest(
    file: UploadFile = File(...),
    title: str = Form(...),
    article_url: str = Form(...),
    culture: str = Form(...),
) -> ApiVideoIngestOut:
    content = await file.read()
    try:
        episode_id = av_create_episode(
            title=title, article_url=article_url,
            source_filename=file.filename or "source.txt",
            source_bytes=content, culture=culture,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return ApiVideoIngestOut(episode_id=episode_id)


@app.get("/api_video/candidates/{episode_id}")
def api_video_candidates(episode_id: str) -> dict:
    if not av_episode_dir(episode_id).exists():
        raise HTTPException(404, f"Nie znaleziono odcinka API Video: {episode_id}")
    try:
        return av_with_artifact_status(episode_id, av_read_candidates(episode_id))
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc


@app.post("/api_video/candidates/{episode_id}/select")
def api_video_select(episode_id: str, payload: ApiVideoSelectIn) -> dict:
    if not av_episode_dir(episode_id).exists():
        raise HTTPException(404, f"Nie znaleziono odcinka API Video: {episode_id}")
    try:
        return av_update_candidate(
            episode_id, payload.candidate_id,
            hook_index=payload.hook_index,
            production_status=payload.production_status,
        )
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


def _api_video_job(phase: str, episode_id: str, extra_argv: list[str]) -> JobOut:
    if not av_episode_dir(episode_id).exists():
        raise HTTPException(404, f"Nie znaleziono odcinka API Video: {episode_id}")
    try:
        job = _jobs.start_phase(phase, episode_id, log_dir=_job_log_dir(),
                                extra_argv=extra_argv)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return JobOut.from_job(job)


@app.post("/api_video/run_a1/{episode_id}", response_model=JobOut)
def api_video_run_a1(
    episode_id: str,
    min_candidates: int | None = Query(default=None),
    max_candidates: int | None = Query(default=None),
) -> JobOut:
    extra: list[str] = []
    if min_candidates is not None:
        extra += ["--min-candidates", str(min_candidates)]
    if max_candidates is not None:
        extra += ["--max-candidates", str(max_candidates)]
    return _api_video_job("A1", episode_id, extra)


@app.post("/api_video/run_a3/{episode_id}", response_model=JobOut)
def api_video_run_a3(
    episode_id: str,
    candidate_id: str | None = Query(default=None),
    only_scene: str | None = Query(default=None),
    mode: str | None = Query(default=None),
) -> JobOut:
    if only_scene and not candidate_id:
        raise HTTPException(422, "only_scene wymaga candidate_id")
    extra: list[str] = []
    if candidate_id:
        extra += ["--candidate", candidate_id]
    if only_scene:
        extra += ["--only-scene", only_scene]
    extra += ["--mode", mode or "per-scene"]
    return _api_video_job("A3", episode_id, extra)


@app.post("/api_video/run_a5/{episode_id}", response_model=JobOut)
def api_video_run_a5(
    episode_id: str,
    candidate_id: str | None = Query(default=None),
    only_scene: str | None = Query(default=None),
) -> JobOut:
    extra: list[str] = []
    if candidate_id:
        extra += ["--candidate", candidate_id]
    if only_scene:
        extra += ["--only-scene", only_scene]
    return _api_video_job("A5", episode_id, extra)


@app.post("/api_video/run_a6/{episode_id}", response_model=JobOut)
def api_video_run_a6(
    episode_id: str,
    candidate_id: str | None = Query(default=None),
    only_scene: str | None = Query(default=None),
    max_scenes: int | None = Query(default=None),
    no_resume: bool = Query(default=False),
) -> JobOut:
    if only_scene and not candidate_id:
        raise HTTPException(422, "only_scene wymaga candidate_id")
    extra: list[str] = []
    if candidate_id:
        extra += ["--candidate", candidate_id]
    if only_scene:
        extra += ["--only-scene", only_scene]
    if max_scenes is not None:
        extra += ["--max-scenes", str(max_scenes)]
    if no_resume:
        extra += ["--no-resume"]
    return _api_video_job("A6", episode_id, extra)


@app.post("/api_video/run_a7/{episode_id}", response_model=JobOut)
def api_video_run_a7(
    episode_id: str,
    candidate_id: str | None = Query(default=None),
    no_resume: bool = Query(default=False),
) -> JobOut:
    extra: list[str] = []
    if candidate_id:
        extra += ["--candidate", candidate_id]
    if no_resume:
        extra += ["--no-resume"]
    return _api_video_job("A7", episode_id, extra)


@app.post("/api_video/run_all/{episode_id}", response_model=JobOut)
def api_video_run_all(
    episode_id: str,
    candidate_id: str | None = Query(default=None),
    from_phase: str = Query(default="A1"),
    to_phase: str = Query(default="A7"),
) -> JobOut:
    extra = ["--from-phase", from_phase, "--to-phase", to_phase]
    if candidate_id:
        extra += ["--candidate", candidate_id]
    return _api_video_job("AALL", episode_id, extra)


class ApiVideoModelIn(BaseModel):
    provider: str | None = None
    model: str | None = None


@app.get("/api_video/model_settings/{episode_id}")
def api_video_model_get(episode_id: str) -> dict:
    try:
        state = av_read_episode(episode_id)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    return {"provider": state.get("gen_provider"), "model": state.get("gen_model")}


@app.post("/api_video/model_settings/{episode_id}")
def api_video_model_set(episode_id: str, payload: ApiVideoModelIn) -> dict:
    try:
        state = av_set_model(episode_id, payload.provider, payload.model)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    return {"provider": state.get("gen_provider"), "model": state.get("gen_model")}


@app.get("/api_video/keyframe/{episode_id}/{candidate_id}/{scene_id}")
def api_video_keyframe(episode_id: str, candidate_id: str, scene_id: str) -> FileResponse:
    path = av_episode_dir(episode_id) / "keyframes" / candidate_id / f"{scene_id}.png"
    if not path.exists():
        raise HTTPException(404, f"Brak keyframe: {episode_id}/{candidate_id}/{scene_id}")
    return FileResponse(path, media_type="image/png")


@app.get("/api_video/clip/{episode_id}/{candidate_id}/{scene_id}")
def api_video_clip(episode_id: str, candidate_id: str, scene_id: str) -> FileResponse:
    path = av_episode_dir(episode_id) / "clips" / candidate_id / f"{scene_id}.mp4"
    if not path.exists():
        raise HTTPException(404, f"Brak klipu: {episode_id}/{candidate_id}/{scene_id}")
    return FileResponse(path, media_type="video/mp4")


@app.get("/api_video/final/{episode_id}/{candidate_id}")
def api_video_final(episode_id: str, candidate_id: str) -> FileResponse:
    path = av_episode_dir(episode_id) / "final" / f"{candidate_id}.mp4"
    if not path.exists():
        raise HTTPException(404, f"Brak finalnego wideo: {episode_id}/{candidate_id}")
    return FileResponse(path, media_type="video/mp4")


from src.api.reklamy_routes import make_reklamy_router

app.include_router(make_reklamy_router(_jobs, _job_log_dir, JobOut.from_job))

from src.api.film_routes import make_film_router

app.include_router(make_film_router(_jobs, _job_log_dir, JobOut.from_job))


@app.on_event("startup")
def _mount_static_outputs() -> None:
    output_root = get_output_root()
    output_root.mkdir(parents=True, exist_ok=True)
    app.mount("/files", StaticFiles(directory=str(output_root)), name="files")

_UI_DIR = Path(__file__).resolve().parents[2] / "ui"


@app.get("/", include_in_schema=False)
def _ui_root() -> RedirectResponse:
    return RedirectResponse(url="/ui/")


class _UiFiles(StaticFiles):

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


app.mount("/ui", _UiFiles(directory=str(_UI_DIR), html=True), name="ui")
