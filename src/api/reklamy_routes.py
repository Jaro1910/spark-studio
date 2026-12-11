from __future__ import annotations

from typing import Callable

from fastapi import APIRouter, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel

from src.reklamy import store


class EpisodeIn(BaseModel):
    name: str


class ApprovalIn(BaseModel):
    approved: bool


class ModelIn(BaseModel):
    slot: str
    name: str | None = None


class VideoCutsIn(BaseModel):
    video: str
    whisper: bool = False
    fragments: list[dict] = []


class AnalysisIn(BaseModel):
    video: str
    fragment_id: str
    analysis: dict


class RunK2In(BaseModel):
    only: list[str] = []
    force: bool = False


class ResearchIn(BaseModel):
    enabled: bool


class AnswersIn(BaseModel):
    answers: list[dict] = []


class HooksIn(BaseModel):
    hooks: list[str] = []


class ConceptEditIn(BaseModel):
    fields: dict


class ChooseIn(BaseModel):
    concept: str | None = None


class RunK4In(BaseModel):
    mode: str
    guidelines: str = ""
    concept: str | None = None
    remarks: list[int] = []


class ScriptEditIn(BaseModel):
    script: dict


class ChooseScriptIn(BaseModel):
    script: str | None = None


class RunK5In(BaseModel):
    mode: str
    guidelines: str = ""
    script: str | None = None
    remarks: list[int] = []


class CastPromptIn(BaseModel):
    character: str
    prompt: str = ""


class CastChooseIn(BaseModel):
    character: str
    file: str | None = None


class CastCountIn(BaseModel):
    count: int


class RunK6In(BaseModel):
    mode: str
    characters: list[str] = []
    only_missing: bool = False


class AudioVoiceIn(BaseModel):
    who: str
    type: str = "builtin"
    name: str = ""


class AudioSceneIn(BaseModel):
    scene: str
    tone: str | None = None
    tts_text: str | None = None


class AudioNamesIn(BaseModel):
    names: dict


class AudioMusicPromptIn(BaseModel):
    prompt: str = ""


class RunK7In(BaseModel):
    mode: str
    scenes: list[str] = []
    only_stale: bool = False


class FrameSceneIn(BaseModel):
    scene: str
    reference: str | None = None
    prompt: str | None = None
    count: int | None = None


class FrameFileIn(BaseModel):
    scene: str
    file: str | None = None


class FrameApproveIn(BaseModel):
    scene: str
    approved: bool


class FrameMotionIn(BaseModel):
    scene: str
    prompt: str = ""


class RunK8In(BaseModel):
    mode: str
    scenes: list[str] = []
    only_missing: bool = False
    scene: str | None = None
    file: str | None = None
    instruction: str = ""


class RunK9In(BaseModel):
    mode: str = "generate"
    scenes: list[str] = []
    only_stale: bool = True


class CastRecropIn(BaseModel):
    character: str
    file: str
    x: float = 0.0
    y: float = 0.0


class MemoryNoteIn(BaseModel):
    text: str
    card: str = ""


class MemoryNoteSetIn(BaseModel):
    active: bool | None = None
    delete: bool = False


class FrameRecropIn(BaseModel):
    scene: str
    file: str
    x: float = 0.0
    y: float = 0.0


class MontageSaveIn(BaseModel):
    sections: dict | None = None
    texts: dict | None = None
    options: dict | None = None
    framing: dict | None = None
    order: list | None = None
    stickers: dict | None = None


class MontageWatermarkIn(BaseModel):
    watermark: dict = {}


class MontageStickerIn(BaseModel):
    scene: str
    stickers: list | None = None
    t: float | None = None


class MontageFrameIn(BaseModel):
    scene: str
    framing: dict = {}


class MontagePreviewIn(BaseModel):
    section: str
    style: dict = {}
    text: str | None = None


def _require(episode_id: str) -> None:
    try:
        store.read_episode(episode_id)
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(404, str(exc)) from exc


def make_reklamy_router(jobs, log_dir: Callable, job_out: Callable) -> APIRouter:
    r = APIRouter(prefix="/reklamy")

    def _start(episode_id: str, phase: str, argv: list[str]) -> dict:
        running = [j for j in jobs.list_jobs(podcast_id=episode_id) if j.status == "running"]
        if running:
            raise HTTPException(409, f"dla tego odcinka trwa już job {running[0].phase} ({running[0].job_id})")
        try:
            job = jobs.start_phase(phase, episode_id, log_dir=log_dir(), extra_argv=argv)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return job_out(job).model_dump()

    @r.get("/meta")
    def meta() -> dict:
        return {"languages": store.LANGUAGES, "max_colors": store.MAX_COLORS,
                "file_fields": {k: {"ext": list(v["ext"]), "single": v["single"]}
                                for k, v in store.FILE_FIELDS.items()}}

    @r.get("/episodes", response_model=list[str])
    def episodes() -> list[str]:
        return store.list_episodes()

    @r.post("/episodes")
    def create(payload: EpisodeIn) -> dict:
        try:
            return store.create_episode(payload.name)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @r.get("/episodes/{episode_id}")
    def episode(episode_id: str) -> dict:
        _require(episode_id)
        return store.read_episode(episode_id)

    @r.get("/episodes/{episode_id}/form")
    def get_form(episode_id: str) -> dict:
        _require(episode_id)
        return store.read_form(episode_id)

    @r.post("/episodes/{episode_id}/form")
    def save_form(episode_id: str, payload: dict) -> dict:
        _require(episode_id)
        try:
            return store.save_fields(episode_id, payload)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @r.post("/episodes/{episode_id}/files/{field}")
    def upload(episode_id: str, field: str, files: list[UploadFile] = File(...)) -> dict:
        _require(episode_id)
        added, errors = [], []
        for f in files:
            try:
                added.append(store.add_file(episode_id, field, f.filename or "plik", f.file))
            except ValueError as exc:
                errors.append(str(exc))
        if not added and errors:
            raise HTTPException(422, "; ".join(errors))
        return {"added": added, "errors": errors}

    @r.delete("/episodes/{episode_id}/files/{field}")
    def delete(episode_id: str, field: str, path: str = Query(...)) -> dict:
        _require(episode_id)
        try:
            return store.delete_file(episode_id, field, path)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(404, f"brak pliku: {exc}") from exc

    @r.get("/episodes/{episode_id}/file")
    def file(episode_id: str, path: str = Query(...)) -> FileResponse:
        _require(episode_id)
        try:
            return FileResponse(store.safe_file(episode_id, path))
        except FileNotFoundError as exc:
            raise HTTPException(404, f"brak pliku: {exc}") from exc

    @r.post("/episodes/{episode_id}/approve/{card}")
    def approve(episode_id: str, card: str, payload: ApprovalIn) -> dict:
        _require(episode_id)
        try:
            return store.set_approval(episode_id, card, payload.approved)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @r.post("/episodes/{episode_id}/model")
    def set_model(episode_id: str, payload: ModelIn) -> dict:
        _require(episode_id)
        try:
            return store.set_model(episode_id, payload.slot, payload.name)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc


    @r.get("/episodes/{episode_id}/cuts")
    def get_cuts(episode_id: str) -> dict:
        _require(episode_id)
        try:
            return {"videos": store.cut_videos(episode_id)}
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @r.post("/episodes/{episode_id}/cuts")
    def save_cuts(episode_id: str, payload: VideoCutsIn) -> dict:
        _require(episode_id)
        try:
            return store.save_video_cuts(episode_id, payload.video, payload.whisper, payload.fragments)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(404, f"brak nagrania: {exc}") from exc

    @r.post("/episodes/{episode_id}/cuts/analysis")
    def save_analysis(episode_id: str, payload: AnalysisIn) -> dict:
        _require(episode_id)
        try:
            return store.save_fragment_analysis(episode_id, payload.video, payload.fragment_id, payload.analysis)
        except FileNotFoundError as exc:
            raise HTTPException(404, f"brak analizy fragmentu: {exc}") from exc

    @r.post("/episodes/{episode_id}/run/k2")
    def run_k2(episode_id: str, payload: RunK2In) -> dict:
        _require(episode_id)
        if not store.read_episode(episode_id)["approvals"].get("k1"):
            raise HTTPException(422, "najpierw zatwierdź kartę 1 (Materiały)")
        if not store.read_episode(episode_id)["models"].get("vlm"):
            raise HTTPException(422, "wybierz model wizyjny (VLM) z listy")
        argv = [a for key in payload.only for a in ("--only", key)] + (["--force"] if payload.force else [])
        return _start(episode_id, "K2", argv)


    @r.get("/episodes/{episode_id}/understanding")
    def get_understanding(episode_id: str) -> dict:
        _require(episode_id)
        return store.read_understanding(episode_id)

    @r.post("/episodes/{episode_id}/understanding/research")
    def set_research(episode_id: str, payload: ResearchIn) -> dict:
        _require(episode_id)
        return store.set_research(episode_id, payload.enabled)

    @r.post("/episodes/{episode_id}/understanding/answers")
    def save_answers(episode_id: str, payload: AnswersIn) -> dict:
        _require(episode_id)
        return store.save_answers(episode_id, payload.answers)

    @r.post("/episodes/{episode_id}/run/k3")
    def run_k3(episode_id: str) -> dict:
        _require(episode_id)
        ep = store.read_episode(episode_id)
        if not ep["approvals"].get("k2"):
            raise HTTPException(422, "najpierw zatwierdź kartę 2 (Cięcie wideo)")
        if not ep["models"].get("llm"):
            raise HTTPException(422, "wybierz model LLM z listy")
        return _start(episode_id, "K3", [])


    @r.get("/hooks")
    def get_hooks() -> dict:
        return {"hooks": store.read_hooks()}

    @r.post("/hooks")
    def set_hooks(payload: HooksIn) -> dict:
        return {"hooks": store.save_hooks(payload.hooks)}

    @r.get("/episodes/{episode_id}/concepts")
    def get_concepts(episode_id: str) -> dict:
        _require(episode_id)
        return store.read_concepts(episode_id)

    @r.post("/episodes/{episode_id}/concepts/choose")
    def choose(episode_id: str, payload: ChooseIn) -> dict:
        _require(episode_id)
        try:
            return store.choose_concept(episode_id, payload.concept)
        except FileNotFoundError as exc:
            raise HTTPException(404, f"brak koncepcji {exc}") from exc

    @r.post("/episodes/{episode_id}/concepts/{concept_id}")
    def edit(episode_id: str, concept_id: str, payload: ConceptEditIn) -> dict:
        _require(episode_id)
        try:
            return store.edit_concept(episode_id, concept_id, payload.fields)
        except FileNotFoundError as exc:
            raise HTTPException(404, f"brak koncepcji {exc}") from exc

    @r.delete("/episodes/{episode_id}/concepts/{concept_id}")
    def delete_concept(episode_id: str, concept_id: str) -> dict:
        _require(episode_id)
        try:
            return store.delete_concept(episode_id, concept_id)
        except FileNotFoundError as exc:
            raise HTTPException(404, f"brak koncepcji {exc}") from exc

    @r.post("/episodes/{episode_id}/run/k4")
    def run_k4(episode_id: str, payload: RunK4In) -> dict:
        _require(episode_id)
        ep = store.read_episode(episode_id)
        if not ep["approvals"].get("k3"):
            raise HTTPException(422, "najpierw zatwierdź kartę 3 (Zrozumienie)")
        if not ep["models"].get("llm") or not ep["models"].get("critic"):
            raise HTTPException(422, "wybierz model generatora (LLM) i model krytyka z listy")
        if payload.mode not in ("new", "more", "revise", "critic"):
            raise HTTPException(422, f"nieznany tryb: {payload.mode}")
        if payload.mode == "revise" and not payload.remarks and not payload.guidelines.strip():
            raise HTTPException(422, "zaznacz uwagi krytyka albo wpisz wytyczne")
        running = [j for j in jobs.list_jobs(podcast_id=episode_id) if j.status == "running"]
        if running:
            raise HTTPException(409, f"dla tego odcinka trwa już job {running[0].phase} ({running[0].job_id})")
        try:
            store.set_concepts_request(episode_id, payload.model_dump())
        except FileNotFoundError as exc:
            raise HTTPException(404, f"brak koncepcji {exc}") from exc
        return _start(episode_id, "K4", [])


    @r.get("/episodes/{episode_id}/scripts")
    def get_scripts(episode_id: str) -> dict:
        _require(episode_id)
        from src.reklamy import k5_script
        data = store.read_scripts(episode_id)
        return {**data, "fragments": store.fragment_index(episode_id), "limits": k5_script.limits(),
                "actor_photo": k5_script._has_actor_photo(episode_id)}

    @r.post("/episodes/{episode_id}/scripts/choose")
    def choose_script(episode_id: str, payload: ChooseScriptIn) -> dict:
        _require(episode_id)
        try:
            return store.choose_script(episode_id, payload.script)
        except FileNotFoundError as exc:
            raise HTTPException(404, f"brak scenariusza {exc}") from exc

    @r.post("/episodes/{episode_id}/scripts/{script_id}")
    def edit_script(episode_id: str, script_id: str, payload: ScriptEditIn) -> dict:
        _require(episode_id)
        from src.reklamy import k5_script
        try:
            return k5_script.edit_script(episode_id, script_id, payload.script)
        except FileNotFoundError as exc:
            raise HTTPException(404, f"brak scenariusza {exc}") from exc

    @r.delete("/episodes/{episode_id}/scripts/{script_id}")
    def delete_script(episode_id: str, script_id: str) -> dict:
        _require(episode_id)
        try:
            return store.delete_script(episode_id, script_id)
        except FileNotFoundError as exc:
            raise HTTPException(404, f"brak scenariusza {exc}") from exc

    @r.post("/episodes/{episode_id}/run/k5")
    def run_k5(episode_id: str, payload: RunK5In) -> dict:
        _require(episode_id)
        ep = store.read_episode(episode_id)
        if not ep["approvals"].get("k4"):
            raise HTTPException(422, "najpierw zatwierdź kartę 4 (Koncepcje)")
        if not ep["models"].get("llm") or not ep["models"].get("critic"):
            raise HTTPException(422, "wybierz model generatora (LLM) i model krytyka z listy")
        if payload.mode not in ("new", "more", "revise", "critic"):
            raise HTTPException(422, f"nieznany tryb: {payload.mode}")
        if payload.mode == "revise" and not payload.remarks and not payload.guidelines.strip():
            raise HTTPException(422, "zaznacz uwagi krytyka albo wpisz wytyczne")
        running = [j for j in jobs.list_jobs(podcast_id=episode_id) if j.status == "running"]
        if running:
            raise HTTPException(409, f"dla tego odcinka trwa już job {running[0].phase} ({running[0].job_id})")
        try:
            store.set_scripts_request(episode_id, payload.model_dump())
        except FileNotFoundError as exc:
            raise HTTPException(404, f"brak scenariusza {exc}") from exc
        return _start(episode_id, "K5", [])


    def _cast_call(fn, *args):
        from src.reklamy import k6_cast
        try:
            return getattr(k6_cast, fn)(*args)
        except FileNotFoundError as exc:
            raise HTTPException(404, f"brak pliku {exc}") from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @r.get("/episodes/{episode_id}/cast")
    def get_cast(episode_id: str) -> dict:
        _require(episode_id)
        return _cast_call("view", episode_id)

    @r.post("/episodes/{episode_id}/cast/prompt")
    def cast_prompt(episode_id: str, payload: CastPromptIn) -> dict:
        _require(episode_id)
        return _cast_call("set_prompt", episode_id, payload.character, payload.prompt)

    @r.post("/episodes/{episode_id}/cast/choose")
    def cast_choose(episode_id: str, payload: CastChooseIn) -> dict:
        _require(episode_id)
        return _cast_call("choose", episode_id, payload.character, payload.file)

    @r.post("/episodes/{episode_id}/cast/delete")
    def cast_delete(episode_id: str, payload: CastChooseIn) -> dict:
        _require(episode_id)
        return _cast_call("delete_portrait", episode_id, payload.character, payload.file or "")

    @r.post("/episodes/{episode_id}/cast/own")
    def cast_own(episode_id: str, character: str = Query(...), files: list[UploadFile] = File(...)) -> dict:
        _require(episode_id)
        from src.reklamy import k6_cast
        try:
            k6_cast.add_own_portraits(episode_id, character, [(f.filename or "", f.file) for f in files])
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return k6_cast.view(episode_id)

    @r.post("/episodes/{episode_id}/cast/actor_photo")
    def cast_actor_photo(episode_id: str, payload: CastChooseIn) -> dict:
        _require(episode_id)
        from src.reklamy import k6_cast
        try:
            k6_cast.use_actor_photo(episode_id, payload.character)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return k6_cast.view(episode_id)

    @r.post("/episodes/{episode_id}/cast/recrop")
    def cast_recrop(episode_id: str, payload: CastRecropIn) -> dict:
        _require(episode_id)
        _cast_call("recrop_portrait", episode_id, payload.character, payload.file, payload.x, payload.y)
        return _cast_call("view", episode_id)

    @r.post("/episodes/{episode_id}/cast/count")
    def cast_count(episode_id: str, payload: CastCountIn) -> dict:
        _require(episode_id)
        return _cast_call("set_count", episode_id, payload.count)

    @r.post("/episodes/{episode_id}/run/k6")
    def run_k6(episode_id: str, payload: RunK6In) -> dict:
        _require(episode_id)
        ep = store.read_episode(episode_id)
        if not ep["approvals"].get("k5"):
            raise HTTPException(422, "najpierw zatwierdź kartę 5 (Scenariusz)")
        if payload.mode not in ("prompts", "portraits"):
            raise HTTPException(422, f"nieznany tryb: {payload.mode}")
        if not ep["models"].get("llm"):
            raise HTTPException(422, "wybierz model LLM z listy (pisze prompty portretów)")
        running = [j for j in jobs.list_jobs(podcast_id=episode_id) if j.status == "running"]
        if running:
            raise HTTPException(409, f"dla tego odcinka trwa już job {running[0].phase} ({running[0].job_id})")
        data = store.read_cast(episode_id)
        data["request"] = payload.model_dump()
        store.write_cast(episode_id, data)
        return _start(episode_id, "K6", [])


    def _audio_call(fn, *args):
        from src.reklamy import k7_audio
        try:
            return getattr(k7_audio, fn)(*args)
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @r.get("/episodes/{episode_id}/audio")
    def get_audio(episode_id: str) -> dict:
        _require(episode_id)
        return _audio_call("view", episode_id)

    @r.post("/episodes/{episode_id}/audio/voice")
    def audio_voice(episode_id: str, payload: AudioVoiceIn) -> dict:
        _require(episode_id)
        return _audio_call("set_voice", episode_id, payload.who, payload.type, payload.name)

    @r.post("/episodes/{episode_id}/audio/scene")
    def audio_scene(episode_id: str, payload: AudioSceneIn) -> dict:
        _require(episode_id)
        return _audio_call("set_scene", episode_id, payload.scene, payload.tone, payload.tts_text)

    @r.post("/episodes/{episode_id}/audio/names")
    def audio_names(episode_id: str, payload: AudioNamesIn) -> dict:
        _require(episode_id)
        return _audio_call("set_names", episode_id, payload.names)

    @r.post("/episodes/{episode_id}/audio/music_prompt")
    def audio_music_prompt(episode_id: str, payload: AudioMusicPromptIn) -> dict:
        _require(episode_id)
        return _audio_call("set_music_prompt", episode_id, payload.prompt)

    @r.post("/episodes/{episode_id}/audio/music_file")
    def audio_music_file(episode_id: str, file: UploadFile = File(...)) -> dict:
        _require(episode_id)
        return _audio_call("add_music_file", episode_id, file.filename or "", file.file)

    @r.post("/episodes/{episode_id}/run/k7")
    def run_k7(episode_id: str, payload: RunK7In) -> dict:
        _require(episode_id)
        ep = store.read_episode(episode_id)
        if not ep["approvals"].get("k6"):
            raise HTTPException(422, "najpierw zatwierdź kartę 6 (Obsada)")
        if payload.mode not in ("prepare", "tts", "music"):
            raise HTTPException(422, f"nieznany tryb: {payload.mode}")
        if payload.mode == "prepare" and not ep["models"].get("llm"):
            raise HTTPException(422, "wybierz model LLM z listy")
        if payload.mode == "music" and not store.read_audio(episode_id)["music_prompt"] and not ep["models"].get("llm"):
            raise HTTPException(422, "wpisz prompt muzyki albo wybierz model LLM, który go napisze")
        running = [j for j in jobs.list_jobs(podcast_id=episode_id) if j.status == "running"]
        if running:
            raise HTTPException(409, f"dla tego odcinka trwa już job {running[0].phase} ({running[0].job_id})")
        data = store.read_audio(episode_id)
        data["request"] = payload.model_dump()
        store.write_audio(episode_id, data)
        return _start(episode_id, "K7", [])


    def _frames_call(fn, *args):
        from src.reklamy import k8_frames
        try:
            return getattr(k8_frames, fn)(*args)
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc
        except (ValueError, KeyError) as exc:
            raise HTTPException(422, str(exc)) from exc

    @r.get("/episodes/{episode_id}/frames")
    def get_frames(episode_id: str) -> dict:
        _require(episode_id)
        return _frames_call("view", episode_id)

    @r.post("/episodes/{episode_id}/frames/scene")
    def frames_scene(episode_id: str, payload: FrameSceneIn) -> dict:
        _require(episode_id)
        return _frames_call("set_scene", episode_id, payload.scene, payload.reference, payload.prompt, payload.count)

    @r.post("/episodes/{episode_id}/frames/choose")
    def frames_choose(episode_id: str, payload: FrameFileIn) -> dict:
        _require(episode_id)
        return _frames_call("choose", episode_id, payload.scene, payload.file)

    @r.post("/episodes/{episode_id}/frames/approve")
    def frames_approve(episode_id: str, payload: FrameApproveIn) -> dict:
        _require(episode_id)
        return _frames_call("approve", episode_id, payload.scene, payload.approved)

    @r.post("/episodes/{episode_id}/frames/motion")
    def frames_motion(episode_id: str, payload: FrameMotionIn) -> dict:
        _require(episode_id)
        return _frames_call("set_motion", episode_id, payload.scene, payload.prompt)

    @r.get("/episodes/{episode_id}/memory")
    def get_memory(episode_id: str) -> dict:
        _require(episode_id)
        from src.reklamy import memory
        return memory.view(episode_id)

    @r.post("/episodes/{episode_id}/memory/notes")
    def add_memory_note(episode_id: str, payload: MemoryNoteIn) -> dict:
        _require(episode_id)
        from src.reklamy import memory
        try:
            memory.add_note(episode_id, payload.text, payload.card)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return memory.view(episode_id)

    @r.post("/episodes/{episode_id}/memory/notes/{note_id}")
    def set_memory_note(episode_id: str, note_id: str, payload: MemoryNoteSetIn) -> dict:
        _require(episode_id)
        from src.reklamy import memory
        try:
            memory.set_note(episode_id, note_id, payload.active, payload.delete)
        except FileNotFoundError as exc:
            raise HTTPException(404, f"nie ma uwagi {note_id}") from exc
        return memory.view(episode_id)

    @r.post("/episodes/{episode_id}/frames/own")
    def frames_own(episode_id: str, scene: str = Query(...), file: UploadFile = File(...)) -> dict:
        _require(episode_id)
        from src.reklamy import k8_frames
        try:
            return k8_frames.add_own_frame(episode_id, scene, file.filename or "", file.file)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @r.post("/episodes/{episode_id}/frames/recrop")
    def frames_recrop(episode_id: str, payload: FrameRecropIn) -> dict:
        _require(episode_id)
        return _frames_call("recrop_own", episode_id, payload.scene, payload.file, payload.x, payload.y)

    @r.post("/episodes/{episode_id}/frames/delete")
    def frames_delete(episode_id: str, payload: FrameFileIn) -> dict:
        _require(episode_id)
        return _frames_call("delete_candidate", episode_id, payload.scene, payload.file or "")

    @r.post("/episodes/{episode_id}/run/k8")
    def run_k8(episode_id: str, payload: RunK8In) -> dict:
        _require(episode_id)
        ep = store.read_episode(episode_id)
        if not ep["approvals"].get("k7"):
            raise HTTPException(422, "najpierw zatwierdź kartę 7 (Audio)")
        if payload.mode not in ("plan", "frames", "edit", "motion"):
            raise HTTPException(422, f"nieznany tryb: {payload.mode}")
        if payload.mode == "plan" and not ep["models"].get("llm"):
            raise HTTPException(422, "wybierz model LLM z listy")
        if payload.mode == "motion" and not ep["models"].get("vlm"):
            raise HTTPException(422, "wybierz model wizyjny (VLM) z listy")
        if payload.mode == "edit" and not (payload.scene and payload.file and payload.instruction.strip()):
            raise HTTPException(422, "edycja: scena, klatka i instrukcja są wymagane")
        running = [j for j in jobs.list_jobs(podcast_id=episode_id) if j.status == "running"]
        if running:
            raise HTTPException(409, f"dla tego odcinka trwa już job {running[0].phase} ({running[0].job_id})")
        data = store.read_frames(episode_id)
        data["request"] = payload.model_dump()
        store.write_frames(episode_id, data)
        return _start(episode_id, "K8", [])


    @r.get("/episodes/{episode_id}/video")
    def get_video(episode_id: str) -> dict:
        _require(episode_id)
        from src.reklamy import k9_video
        try:
            return k9_video.view(episode_id)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @r.post("/episodes/{episode_id}/run/k9")
    def run_k9(episode_id: str, payload: RunK9In) -> dict:
        _require(episode_id)
        if not store.read_episode(episode_id)["approvals"].get("k8"):
            raise HTTPException(422, "najpierw zatwierdź kartę 8 (Klatki)")
        if payload.mode not in ("generate", "regenerate"):
            raise HTTPException(422, f"nieznany tryb: {payload.mode}")
        if payload.mode == "regenerate" and not payload.scenes:
            raise HTTPException(422, "wskaż scenę do ponownej generacji")
        running = [j for j in jobs.list_jobs(podcast_id=episode_id) if j.status == "running"]
        if running:
            raise HTTPException(409, f"dla tego odcinka trwa już job {running[0].phase} ({running[0].job_id})")
        data = store.read_video(episode_id)
        data["request"] = payload.model_dump()
        store.write_video(episode_id, data)
        return _start(episode_id, "K9", [])


    def _montage_call(fn, *args):
        from src.reklamy import k10_montage
        try:
            return getattr(k10_montage, fn)(*args)
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @r.get("/episodes/{episode_id}/montage")
    def get_montage(episode_id: str) -> dict:
        _require(episode_id)
        return _montage_call("view", episode_id)

    @r.post("/episodes/{episode_id}/montage")
    def save_montage(episode_id: str, payload: MontageSaveIn) -> dict:
        _require(episode_id)
        return _montage_call("save", episode_id, payload.sections, payload.texts, payload.options, payload.framing, payload.order, payload.stickers)

    @r.post("/episodes/{episode_id}/montage/preview")
    def montage_preview(episode_id: str, payload: MontagePreviewIn) -> Response:
        _require(episode_id)
        png = _montage_call("preview_png", episode_id, payload.section, payload.style, payload.text)
        return Response(content=png, media_type="image/png")

    @r.post("/episodes/{episode_id}/montage/asset")
    def montage_asset(episode_id: str, file: UploadFile = File(...)) -> dict:
        _require(episode_id)
        from src.reklamy import k10_stickers
        try:
            return k10_stickers.add_asset(episode_id, file.filename or "", file.file)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @r.post("/episodes/{episode_id}/montage/watermark_preview")
    def montage_watermark_preview(episode_id: str, payload: MontageWatermarkIn) -> Response:
        _require(episode_id)
        png = _montage_call("preview_watermark_png", episode_id, payload.watermark)
        return Response(content=png, media_type="image/png")

    @r.post("/episodes/{episode_id}/montage/sticker_preview")
    def montage_sticker_preview(episode_id: str, payload: MontageStickerIn) -> Response:
        _require(episode_id)
        png = _montage_call("preview_sticker_png", episode_id, payload.scene, payload.stickers, payload.t)
        return Response(content=png, media_type="image/png")

    @r.post("/episodes/{episode_id}/montage/frame")
    def montage_frame(episode_id: str, payload: MontageFrameIn) -> Response:
        _require(episode_id)
        png = _montage_call("preview_frame_png", episode_id, payload.scene, payload.framing)
        return Response(content=png, media_type="image/png")

    @r.post("/episodes/{episode_id}/run/k10")
    def run_k10(episode_id: str) -> dict:
        _require(episode_id)
        if not store.read_episode(episode_id)["approvals"].get("k9"):
            raise HTTPException(422, "najpierw zatwierdź kartę 9 (Wideo)")
        running = [j for j in jobs.list_jobs(podcast_id=episode_id) if j.status == "running"]
        if running:
            raise HTTPException(409, f"dla tego odcinka trwa już job {running[0].phase} ({running[0].job_id})")
        return _start(episode_id, "K10", [])

    return r
