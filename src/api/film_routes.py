from __future__ import annotations

import os
import shutil
import subprocess

from typing import Callable

from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

from src.film import store

PHASES = ("M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8", "M9", "MALL")


class FilmCreateIn(BaseModel):
    title: str
    source_path: str
    characters_path: str = ""
    settings: dict = {}


class FilmPickIn(BaseModel):
    directory: bool = True
    start: str = ""


class FilmSourcesIn(BaseModel):
    sources: list[dict]


class FilmFieldsIn(BaseModel):
    fields: dict


class FilmRunIn(BaseModel):
    scenes: list[str] = []
    only: list[str] = []
    voices: list[str] = []
    voices_only: bool = False
    unit: str | None = None
    what: str = "all"
    force: bool = False
    scenes_only: bool = False
    partial: bool = False
    first: str = "M1"
    last: str = "M9"


def _argv(phase: str, p: FilmRunIn) -> list[str]:
    argv: list[str] = []
    if phase == "MALL":
        return ["--from", p.first, "--to", p.last]
    if phase == "M1" and p.unit:
        argv += ["--unit", p.unit]
    if phase in ("M2", "M4", "M5", "M6", "M7", "M8", "M9") and p.scenes:
        argv += ["--scene", ",".join(p.scenes)]
    if phase in ("M3", "M4", "M5", "M6", "M7") and p.only:
        argv += ["--only", ",".join(p.only)]
    if phase == "M4" and p.voices:
        argv += ["--voices", ",".join(p.voices)] + (["--voices-only"] if p.voices_only else [])
    if phase == "M8":
        argv += ["--what", p.what]
    if phase == "M9":
        argv += (["--scenes-only"] if p.scenes_only else []) + (["--partial"] if p.partial else [])
    if p.force:
        argv.append("--force")
    return argv


def make_film_router(jobs, log_dir: Callable, job_out: Callable) -> APIRouter:
    r = APIRouter(prefix="/film")

    def _require(episode_id: str) -> dict:
        try:
            return store.read_episode(episode_id)
        except (FileNotFoundError, ValueError) as exc:
            raise HTTPException(404, str(exc)) from exc

    def _busy(episode_id: str) -> None:
        running = [j for j in jobs.list_jobs(podcast_id=episode_id) if j.status == "running"]
        if running:
            raise HTTPException(409, f"dla tego filmu trwa job {running[0].phase} ({running[0].job_id}) — poczekaj na koniec")

    def _edit(fn, *args):
        try:
            return fn(*args)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @r.get("/episodes", response_model=list[str])
    def episodes() -> list[str]:
        return store.list_episodes()

    @r.post("/episodes")
    def create(payload: FilmCreateIn) -> dict:
        return _edit(store.create_episode, payload.title, payload.source_path, payload.characters_path, payload.settings)

    @r.post("/pick")
    def pick(payload: FilmPickIn) -> dict:
        if not shutil.which("zenity"):
            raise HTTPException(500, "brak programu zenity — nie da się otworzyć okna wyboru")
        if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
            raise HTTPException(500, "serwer nie ma dostępu do ekranu (brak DISPLAY) — nie da się otworzyć okna wyboru")
        argv = ["zenity", "--file-selection",
                "--title", "Wybierz katalog" if payload.directory else "Wybierz plik"]
        if payload.directory:
            argv.append("--directory")
        else:
            argv += ["--file-filter", "Teksty (docx, pdf, txt, md) | " + " ".join(f"*{e}" for e in sorted(store.SOURCE_EXT)),
                     "--file-filter", "Wszystkie pliki | *"]
        start = os.path.expanduser(payload.start.strip())
        while start and not os.path.exists(start):
            start = os.path.dirname(start.rstrip("/"))
        if start:
            argv += ["--filename", start + "/" if os.path.isdir(start) and not start.endswith("/") else start]
        res = subprocess.run(argv, capture_output=True, text=True)
        if res.returncode == 1:
            return {"path": ""}
        if res.returncode != 0:
            raise HTTPException(500, f"okno wyboru nie zadziałało: {res.stderr.strip()[-300:]}")
        return {"path": res.stdout.rstrip("\n")}

    @r.get("/episodes/{episode_id}")
    def episode(episode_id: str) -> dict:
        ep = _require(episode_id)
        over = store.scenes_overview(episode_id)
        chars = store.read_characters(episode_id)["characters"]
        ep["sources"] = [{**s, "role": store.source_role(s)} for s in ep["sources"]]
        return {**ep, "languages": store.LANGUAGES, "target_s": store.target_seconds(ep),
                "screenplay": store.is_screenplay_film(ep),
                "stats": {**over["totals"], "scenes": len(over["scenes"]), "characters": len(chars),
                          "units": len(store.read_analysis(episode_id)["units"]), "has_final": over["has_final"]}}

    @r.post("/episodes/{episode_id}/settings")
    def settings(episode_id: str, payload: FilmFieldsIn) -> dict:
        _require(episode_id)
        _busy(episode_id)
        return _edit(store.save_settings, episode_id, payload.fields)

    @r.post("/episodes/{episode_id}/sources")
    def sources(episode_id: str, payload: FilmSourcesIn) -> dict:
        _require(episode_id)
        _busy(episode_id)
        return _edit(store.save_sources, episode_id, payload.sources)

    @r.get("/episodes/{episode_id}/characters")
    def characters(episode_id: str) -> dict:
        _require(episode_id)
        return store.characters_view(episode_id)

    @r.post("/episodes/{episode_id}/characters/{cid}")
    def character_edit(episode_id: str, cid: str, payload: FilmFieldsIn) -> dict:
        _require(episode_id)
        _busy(episode_id)
        return _edit(store.edit_character, episode_id, cid, payload.fields)

    @r.post("/episodes/{episode_id}/characters/{cid}/portrait")
    def character_portrait(episode_id: str, cid: str, file: UploadFile = File(...)) -> dict:
        _require(episode_id)
        _busy(episode_id)
        from PIL import Image
        data = store.read_characters(episode_id)
        c = next((x for x in data["characters"] if x["id"] == cid), None)
        if c is None:
            raise HTTPException(404, f"nie ma postaci {cid}")
        dest = store.episode_dir(episode_id) / store.portrait_rel(cid)
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            Image.open(file.file).convert("RGB").save(dest)
        except Exception as exc:
            raise HTTPException(422, f"to nie jest obraz: {exc}") from exc
        c.update(portrait_own=True, portrait_at=store.now())
        store.write_characters(episode_id, data)
        return c

    @r.get("/episodes/{episode_id}/scenes")
    def scenes(episode_id: str) -> dict:
        _require(episode_id)
        return {**store.scenes_overview(episode_id), "units": store.read_analysis(episode_id)["units"],
                "world": store.read_analysis(episode_id).get("world") or {}}

    @r.get("/episodes/{episode_id}/scenes/{scene_id}")
    def scene(episode_id: str, scene_id: str) -> dict:
        _require(episode_id)
        sc = next((s for s in store.read_scenes(episode_id)["scenes"] if s["id"] == scene_id), None)
        if sc is None:
            raise HTTPException(404, f"nie ma sceny {scene_id}")
        return store.scene_view(episode_id, sc)

    @r.post("/episodes/{episode_id}/scenes/{scene_id}")
    def scene_edit(episode_id: str, scene_id: str, payload: FilmFieldsIn) -> dict:
        _require(episode_id)
        _busy(episode_id)
        return _edit(store.edit_scene, episode_id, scene_id, payload.fields)

    @r.post("/episodes/{episode_id}/shots/{shot_id}")
    def shot_edit(episode_id: str, shot_id: str, payload: FilmFieldsIn) -> dict:
        _require(episode_id)
        _busy(episode_id)
        return _edit(store.edit_shot, episode_id, shot_id, payload.fields)

    @r.get("/episodes/{episode_id}/file")
    def file(episode_id: str, path: str) -> FileResponse:
        _require(episode_id)
        try:
            return FileResponse(store.safe_file(episode_id, path))
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc

    @r.post("/episodes/{episode_id}/run/{phase}")
    def run(episode_id: str, phase: str, payload: FilmRunIn) -> dict:
        _require(episode_id)
        phase = phase.upper()
        if phase not in PHASES:
            raise HTTPException(422, f"nieznana faza {phase} — dozwolone: {', '.join(PHASES)}")
        _busy(episode_id)
        try:
            job = jobs.start_phase(phase, episode_id, log_dir=log_dir(), extra_argv=_argv(phase, payload))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return job_out(job).model_dump()

    return r

