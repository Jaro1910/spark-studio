from __future__ import annotations

from typing import Callable

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse
from pydantic import BaseModel

from src.ads import store


class EpisodeIn(BaseModel):
    name: str


class TaskIn(BaseModel):
    task: str | None = None
    colors: list[str] | None = None
    models: dict | None = None


class UrlIn(BaseModel):
    url: str
    note: str = ""


class NoteIn(BaseModel):
    note: str = ""


class RecognitionEditIn(BaseModel):
    result: dict


class ApprovalIn(BaseModel):
    approved: bool


class ArtifactIn(BaseModel):
    data: dict


class ScriptsRunIn(BaseModel):
    script_id: str | None = None
    direction: str = ""


class CastingRunIn(BaseModel):
    mode: str = "default"
    person_id: str | None = None
    prompt: str = ""


class FramesRunIn(BaseModel):
    mode: str = "default"
    scene: str | None = None
    more: bool = False


class ConceptsRunIn(BaseModel):
    mode: str = "new"
    concept_id: str | None = None
    direction: str = ""


def _task_or_404(episode_id: str) -> dict:
    try:
        return store.read_task(episode_id)
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(404, str(exc)) from exc


def _recognition_view(episode_id: str, task: dict) -> list[dict]:
    out = []
    for m in task["materials"]:
        rec = store.read_recognition(episode_id, m["id"])
        status = (rec or {}).get("status") or "missing"
        stale = bool(rec) and rec.get("note_used", "") != m.get("note", "")
        out.append({"material": m, "status": status, "stale": stale, "recognition": rec})
    return out


def make_ads_router(jobs, log_dir: Callable, job_out: Callable) -> APIRouter:
    r = APIRouter(prefix="/ads")

    @r.get("/episodes", response_model=list[str])
    def episodes() -> list[str]:
        return store.list_episodes()

    @r.post("/episodes")
    def create(payload: EpisodeIn) -> dict:
        try:
            return store.create_episode(payload.name)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @r.get("/meta")
    def meta() -> dict:
        return {"extensions": store.supported_extensions(), "max_brand_colors": store.MAX_BRAND_COLORS}

    @r.get("/episodes/{episode_id}")
    def get_task(episode_id: str) -> dict:
        return _task_or_404(episode_id)

    @r.post("/episodes/{episode_id}/task")
    def set_task(episode_id: str, payload: TaskIn) -> dict:
        _task_or_404(episode_id)
        return store.update_task(episode_id, payload.task, payload.colors, payload.models)

    @r.post("/episodes/{episode_id}/materials")
    async def upload(episode_id: str, files: list[UploadFile] = File(...), note: str = Form("")) -> dict:
        _task_or_404(episode_id)
        added, errors = [], []
        for f in files:
            try:
                added.append(store.add_file(episode_id, f.filename or "plik", f.file, note))
            except ValueError as exc:
                errors.append(str(exc))
        if not added and errors:
            raise HTTPException(422, "; ".join(errors))
        return {"added": added, "errors": errors}

    @r.post("/episodes/{episode_id}/materials/url")
    def add_url(episode_id: str, payload: UrlIn) -> dict:
        _task_or_404(episode_id)
        try:
            return store.add_url(episode_id, payload.url, payload.note)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @r.post("/episodes/{episode_id}/materials/{material_id}")
    def set_note(episode_id: str, material_id: str, payload: NoteIn) -> dict:
        _task_or_404(episode_id)
        try:
            return store.set_note(episode_id, material_id, payload.note)
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc

    @r.delete("/episodes/{episode_id}/materials/{material_id}")
    def delete(episode_id: str, material_id: str) -> dict:
        _task_or_404(episode_id)
        try:
            store.delete_material(episode_id, material_id)
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        return {"deleted": material_id}

    @r.get("/episodes/{episode_id}/file")
    def file(episode_id: str, path: str = Query(...)) -> FileResponse:
        _task_or_404(episode_id)
        try:
            return FileResponse(store.safe_file(episode_id, path))
        except FileNotFoundError as exc:
            raise HTTPException(404, f"brak pliku: {exc}") from exc

    @r.get("/episodes/{episode_id}/text/{material_id}", response_class=PlainTextResponse)
    def text(episode_id: str, material_id: str) -> str:
        _task_or_404(episode_id)
        try:
            path = store.safe_file(episode_id, f"recognition/{material_id}/text.txt")
        except FileNotFoundError as exc:
            raise HTTPException(404, "brak tekstu — materiał nie był jeszcze rozpoznany") from exc
        return path.read_text(encoding="utf-8")

    @r.get("/episodes/{episode_id}/recognition")
    def recognition(episode_id: str) -> dict:
        task = _task_or_404(episode_id)
        return {"approved": task["approvals"].get("recognition"), "items": _recognition_view(episode_id, task)}

    @r.post("/episodes/{episode_id}/recognition/{material_id}")
    def edit_recognition(episode_id: str, material_id: str, payload: RecognitionEditIn) -> dict:
        _task_or_404(episode_id)
        try:
            return store.save_recognition_edit(episode_id, material_id, payload.result)
        except (KeyError, FileNotFoundError) as exc:
            raise HTTPException(404, str(exc)) from exc

    @r.post("/episodes/{episode_id}/approve/{stage}")
    def approve(episode_id: str, stage: str, payload: ApprovalIn) -> dict:
        _task_or_404(episode_id)
        try:
            return store.set_approval(episode_id, stage, payload.approved)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    def _start(episode_id: str, phase: str, argv: list[str]) -> dict:
        running = [j for j in jobs.list_jobs(podcast_id=episode_id) if j.status == "running"]
        if running:
            raise HTTPException(409, f"dla tego odcinka trwa już job {running[0].phase} ({running[0].job_id})")
        try:
            job = jobs.start_phase(phase, episode_id, log_dir=log_dir(), extra_argv=argv)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return job_out(job).model_dump()

    @r.get("/episodes/{episode_id}/artifact/{name}")
    def artifact(episode_id: str, name: str) -> dict:
        task = _task_or_404(episode_id)
        if name not in store.ARTIFACTS:
            raise HTTPException(404, f"nieznana karta: {name}")
        return {"approved": task["approvals"].get(name), "data": store.read_artifact(episode_id, name)}

    @r.post("/episodes/{episode_id}/artifact/{name}")
    def save_artifact(episode_id: str, name: str, payload: ArtifactIn) -> dict:
        _task_or_404(episode_id)
        if name not in store.ARTIFACTS:
            raise HTTPException(404, f"nieznana karta: {name}")
        data = payload.data
        if name == "scripts":
            from src.ads.scripts import revalidate
            data = revalidate(episode_id, data)
        elif name == "casting":
            from src.ads.casting import revalidate
            data = revalidate(episode_id, data)
        elif name == "frames":
            from src.ads.frames import revalidate
            data = revalidate(episode_id, data)
        try:
            return store.save_artifact_edit(episode_id, name, data)
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc

    @r.post("/episodes/{episode_id}/run/understand")
    def run_understand(episode_id: str, research: bool = False) -> dict:
        task = _task_or_404(episode_id)
        if not store.approved_stage(task, "recognition"):
            raise HTTPException(422, "najpierw zatwierdź rozpoznanie materiałów (karta 2)")
        return _start(episode_id, "AD3", ["--research"] if research else [])

    @r.post("/episodes/{episode_id}/run/concepts")
    def run_concepts(episode_id: str, payload: ConceptsRunIn) -> dict:
        task = _task_or_404(episode_id)
        if not store.approved_stage(task, "understanding"):
            raise HTTPException(422, "najpierw zatwierdź kartę Zrozumienie")
        argv: list[str] = []
        if payload.mode == "more":
            argv.append("--more")
        elif payload.mode == "redo":
            if not payload.concept_id:
                raise HTTPException(422, "podaj koncepcję do przepisania")
            argv += ["--redo", payload.concept_id]
        elif payload.mode != "new":
            raise HTTPException(422, f"nieznany tryb: {payload.mode}")
        if payload.direction.strip():
            argv += ["--direction", payload.direction.strip()]
        return _start(episode_id, "AD4", argv)

    @r.post("/episodes/{episode_id}/run/scripts")
    def run_scripts(episode_id: str, payload: ScriptsRunIn) -> dict:
        task = _task_or_404(episode_id)
        if not store.approved_stage(task, "concepts"):
            raise HTTPException(422, "najpierw zatwierdź wybór koncepcji (karta 4)")
        argv = ["--redo", payload.script_id] if payload.script_id else []
        if payload.direction.strip():
            argv += ["--direction", payload.direction.strip()]
        return _start(episode_id, "AD5", argv)

    @r.get("/voices")
    def voices() -> dict:
        from src.api.speakers import list_builtin_speakers, list_voice_samples
        from src.phases.f3_tts import TONE_PARAMS
        return {"builtin": list_builtin_speakers(), "library": [v.relative_path for v in list_voice_samples()],
                "tones": list(TONE_PARAMS)}

    @r.post("/episodes/{episode_id}/run/casting")
    def run_casting(episode_id: str, payload: CastingRunIn) -> dict:
        task = _task_or_404(episode_id)
        if not store.approved_stage(task, "scripts"):
            raise HTTPException(422, "najpierw zatwierdź scenariusze (karta 5)")
        argv: list[str] = []
        if payload.mode == "replan":
            argv = ["--replan"]
        elif payload.mode == "portrait":
            if not payload.person_id:
                raise HTTPException(422, "podaj osobę")
            argv = ["--portrait", payload.person_id] + (["--prompt", payload.prompt.strip()] if payload.prompt.strip() else [])
        elif payload.mode == "previews":
            argv = ["--previews"]
        elif payload.mode != "default":
            raise HTTPException(422, f"nieznany tryb: {payload.mode}")
        return _start(episode_id, "AD6", argv)

    @r.post("/episodes/{episode_id}/run/frames")
    def run_frames(episode_id: str, payload: FramesRunIn) -> dict:
        task = _task_or_404(episode_id)
        if not store.approved_stage(task, "casting"):
            raise HTTPException(422, "najpierw zatwierdź obsadę i głosy (karta 6)")
        argv: list[str] = []
        if payload.mode == "replan":
            argv = ["--replan"]
        elif payload.mode == "scene":
            if not payload.scene:
                raise HTTPException(422, "podaj scenę")
            argv = ["--scene", payload.scene] + (["--more"] if payload.more else [])
        elif payload.mode != "default":
            raise HTTPException(422, f"nieznany tryb: {payload.mode}")
        return _start(episode_id, "AD8", argv)

    @r.post("/episodes/{episode_id}/run/recognize")
    def run_recognize(episode_id: str, only: list[str] = Query(default=[]), force: bool = False) -> dict:
        task = _task_or_404(episode_id)
        if not task["materials"]:
            raise HTTPException(422, "odcinek nie ma materiałów — dodaj je w karcie 1")
        argv = [a for mid in only for a in ("--only", mid)] + (["--force"] if force else [])
        return _start(episode_id, "AD2", argv)

    return r
