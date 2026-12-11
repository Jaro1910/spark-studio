from __future__ import annotations

import json
import os
import re
import shutil
import unicodedata
from datetime import datetime
from pathlib import Path

from src.common.config import load_config

KINDS_BY_EXT = {
    "image": {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff", ".gif"},
    "video": {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v"},
    "audio": {".wav", ".mp3", ".m4a", ".flac", ".ogg", ".aac"},
    "document": {".pdf", ".docx", ".txt", ".md", ".csv", ".html", ".htm", ".json"},
}
MAX_BRAND_COLORS = 8
DEPENDS = {
    "recognition": (),
    "understanding": ("recognition",),
    "concepts": ("understanding",),
    "scripts": ("concepts",),
    "casting": ("scripts",),
    "frames": ("casting",),
}
APPROVAL_STAGES = tuple(DEPENDS)
ARTIFACTS = {"understanding": "understanding.json", "concepts": "concepts.json", "scripts": "scripts.json",
             "casting": "casting.json", "frames": "frames.json"}


def dependents(stage: str) -> list[str]:
    out = [stage]
    changed = True
    while changed:
        changed = False
        for s, deps in DEPENDS.items():
            if s not in out and any(d in out for d in deps):
                out.append(s)
                changed = True
    return out


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def ads_root() -> Path:
    paths = load_config()["paths"]
    root = paths.get("ads_output_root") or str(Path(paths["output_root"]) / "_reklamy_v2")
    return Path(root)


def _slug(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()[:40] or "odcinek"


def episode_dir(episode_id: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", episode_id or ""):
        raise ValueError(f"niepoprawne id odcinka: {episode_id!r}")
    return ads_root() / episode_id


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def list_episodes() -> list[str]:
    root = ads_root()
    if not root.exists():
        return []
    return sorted((p.name for p in root.iterdir() if (p / "task.json").is_file()), reverse=True)


def create_episode(name: str) -> dict:
    name = (name or "").strip()
    if not name:
        raise ValueError("podaj nazwę odcinka")
    episode_id = f"{datetime.now():%Y%m%d_%H%M%S}_{_slug(name)}"
    d = ads_root() / episode_id
    (d / "materials").mkdir(parents=True, exist_ok=False)
    task = {"id": episode_id, "name": name, "created_at": now(), "updated_at": now(),
            "task": "", "colors": [], "models": {"llm": None, "vlm": None, "critic": None},
            "materials": [], "approvals": {s: None for s in APPROVAL_STAGES}}
    _write_json(d / "task.json", task)
    return task


def read_task(episode_id: str) -> dict:
    path = episode_dir(episode_id) / "task.json"
    if not path.is_file():
        raise FileNotFoundError(f"nie ma odcinka reklamy: {episode_id}")
    task = _read_json(path)
    for stage in APPROVAL_STAGES:
        task["approvals"].setdefault(stage, None)
    task["models"].setdefault("critic", None)
    return task


def write_task(episode_id: str, task: dict) -> dict:
    task["updated_at"] = now()
    _write_json(episode_dir(episode_id) / "task.json", task)
    return task


def _clear_approvals(task: dict, from_stage: str = "recognition") -> None:
    for stage in dependents(from_stage):
        task["approvals"][stage] = None


def clear_from(episode_id: str, stage: str) -> dict:
    task = read_task(episode_id)
    _clear_approvals(task, stage)
    return write_task(episode_id, task)


def normalize_colors(values) -> list[str]:
    out: list[str] = []
    for v in values or []:
        m = re.fullmatch(r"#?([0-9a-fA-F]{6})", str(v).strip())
        if m and f"#{m.group(1).upper()}" not in out:
            out.append(f"#{m.group(1).upper()}")
    return out[:MAX_BRAND_COLORS]


def update_task(episode_id: str, text: str | None = None, colors=None, models: dict | None = None) -> dict:
    task = read_task(episode_id)
    if text is not None and text.strip() != task["task"]:
        task["task"] = text.strip()
        _clear_approvals(task)
    if colors is not None:
        task["colors"] = normalize_colors(colors)
    if models is not None:
        for slot in ("llm", "vlm", "critic"):
            if slot in models:
                task["models"][slot] = (models[slot] or None)
    return write_task(episode_id, task)


def kind_for(filename: str) -> str | None:
    ext = Path(filename).suffix.lower()
    for kind, exts in KINDS_BY_EXT.items():
        if ext in exts:
            return kind
    return None


def supported_extensions() -> list[str]:
    return sorted(e for exts in KINDS_BY_EXT.values() for e in exts)


def _next_material_id(task: dict) -> str:
    nums = [int(m["id"][1:]) for m in task["materials"] if re.fullmatch(r"m\d+", m["id"])]
    return f"m{(max(nums) + 1) if nums else 1:02d}"


def material(task: dict, material_id: str) -> dict:
    for m in task["materials"]:
        if m["id"] == material_id:
            return m
    raise KeyError(f"nie ma materiału {material_id}")


def add_file(episode_id: str, filename: str, stream, note: str = "") -> dict:
    kind = kind_for(filename)
    if kind is None:
        raise ValueError(f"nieobsługiwany format pliku: {filename} (obsługiwane: {', '.join(supported_extensions())})")
    task = read_task(episode_id)
    mid = _next_material_id(task)
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", Path(filename).name)
    rel = f"materials/{mid}_{safe}"
    dest = episode_dir(episode_id) / rel
    with dest.open("wb") as out:
        shutil.copyfileobj(stream, out)
    entry = {"id": mid, "kind": kind, "file": rel, "original_name": Path(filename).name,
             "size": dest.stat().st_size, "note": (note or "").strip(), "added_at": now()}
    task["materials"].append(entry)
    _clear_approvals(task)
    write_task(episode_id, task)
    return entry


def add_url(episode_id: str, url: str, note: str = "") -> dict:
    url = (url or "").strip()
    if not re.match(r"^https?://\S+$", url):
        raise ValueError("podaj pełny adres strony (http:// albo https://)")
    task = read_task(episode_id)
    entry = {"id": _next_material_id(task), "kind": "url", "url": url,
             "note": (note or "").strip(), "added_at": now()}
    task["materials"].append(entry)
    _clear_approvals(task)
    write_task(episode_id, task)
    return entry


def set_note(episode_id: str, material_id: str, note: str) -> dict:
    task = read_task(episode_id)
    m = material(task, material_id)
    if (note or "").strip() != m.get("note", ""):
        m["note"] = (note or "").strip()
        _clear_approvals(task)
        write_task(episode_id, task)
    return m


def delete_material(episode_id: str, material_id: str) -> None:
    task = read_task(episode_id)
    m = material(task, material_id)
    d = episode_dir(episode_id)
    if m.get("file"):
        (d / m["file"]).unlink(missing_ok=True)
    (d / "recognition" / f"{material_id}.json").unlink(missing_ok=True)
    shutil.rmtree(d / "recognition" / material_id, ignore_errors=True)
    task["materials"] = [x for x in task["materials"] if x["id"] != material_id]
    _clear_approvals(task)
    write_task(episode_id, task)


def material_path(episode_id: str, m: dict) -> Path:
    return episode_dir(episode_id) / m["file"]


def recognition_dir(episode_id: str, material_id: str) -> Path:
    return episode_dir(episode_id) / "recognition" / material_id


def read_recognition(episode_id: str, material_id: str) -> dict | None:
    path = episode_dir(episode_id) / "recognition" / f"{material_id}.json"
    return _read_json(path) if path.is_file() else None


def write_recognition(episode_id: str, material_id: str, data: dict) -> dict:
    _write_json(episode_dir(episode_id) / "recognition" / f"{material_id}.json", data)
    return data


def save_recognition_edit(episode_id: str, material_id: str, result: dict) -> dict:
    task = read_task(episode_id)
    material(task, material_id)
    rec = read_recognition(episode_id, material_id)
    if rec is None:
        raise FileNotFoundError(f"materiał {material_id} nie jest jeszcze rozpoznany")
    rec["result"] = result
    rec["edited_at"] = now()
    _clear_approvals(task)
    write_task(episode_id, task)
    return write_recognition(episode_id, material_id, rec)


def read_artifact(episode_id: str, name: str) -> dict | None:
    path = episode_dir(episode_id) / ARTIFACTS[name]
    return _read_json(path) if path.is_file() else None


def write_artifact(episode_id: str, name: str, data: dict) -> dict:
    _write_json(episode_dir(episode_id) / ARTIFACTS[name], data)
    return data


def save_artifact_edit(episode_id: str, name: str, data: dict) -> dict:
    if read_artifact(episode_id, name) is None:
        raise FileNotFoundError(f"{ARTIFACTS[name]} jeszcze nie istnieje — uruchom kartę")
    data["edited_at"] = now()
    clear_from(episode_id, name)
    return write_artifact(episode_id, name, data)


def set_approval(episode_id: str, stage: str, approved: bool) -> dict:
    if stage not in APPROVAL_STAGES:
        raise ValueError(f"nieznany etap: {stage}")
    task = read_task(episode_id)
    if not approved:
        _clear_approvals(task, stage)
        return write_task(episode_id, task)
    if not all(approved_stage(task, d) for d in DEPENDS[stage]):
        raise ValueError("najpierw zatwierdź poprzednią kartę")
    if stage == "recognition":
        missing = [m["id"] for m in task["materials"]
                   if (read_recognition(episode_id, m["id"]) or {}).get("status") != "done"]
        if not task["materials"] or missing:
            raise ValueError("najpierw rozpoznaj wszystkie materiały"
                             + (f" (brak: {', '.join(missing)})" if missing else ""))
    elif stage == "understanding":
        if read_artifact(episode_id, "understanding") is None:
            raise ValueError("najpierw uruchom kartę Zrozumienie")
    elif stage == "concepts":
        concepts = (read_artifact(episode_id, "concepts") or {}).get("concepts") or []
        if not any(c.get("selected") for c in concepts):
            raise ValueError("wybierz co najmniej jedną koncepcję do realizacji")
    elif stage == "scripts":
        scripts = (read_artifact(episode_id, "scripts") or {}).get("scripts") or []
        if not scripts:
            raise ValueError("najpierw napisz scenariusze")
        broken = [s["id"] for s in scripts if s.get("problems")]
        if broken:
            raise ValueError("scenariusze mają problemy techniczne do poprawy: " + ", ".join(broken))
    elif stage == "casting":
        c = read_artifact(episode_id, "casting")
        if not c:
            raise ValueError("najpierw uruchom kartę Obsada i głos")
        missing = [p["id"] for p in c.get("people") or [] if not p.get("chosen")]
        missing += [v["id"] for v in c.get("voices") or [] if not (v.get("source") or {}).get("type")]
        if missing:
            raise ValueError("wybierz portret każdej osoby i głos każdego mówiącego (brak: " + ", ".join(missing) + ")")
        if c.get("problems"):
            raise ValueError("plan obsady ma problemy do poprawy — popraw w karcie albo uruchom „Plan od nowa”")
    elif stage == "frames":
        f = read_artifact(episode_id, "frames")
        if not f:
            raise ValueError("najpierw uruchom kartę Klatki")
        missing = [f"{sid}:{scid}:{vk}" for sid, sc in (f.get("scripts") or {}).items()
                   for scid, scene in (sc.get("scenes") or {}).items()
                   for vk, var in (scene.get("variants") or {}).items() if not var.get("chosen")]
        if missing or f.get("problems"):
            raise ValueError("wybierz klatkę dla każdej sceny i wariantu" +
                             (f" (brak: {', '.join(missing[:8])})" if missing else "") +
                             ("; plan klatek ma problemy do poprawy" if f.get("problems") else ""))
    task["approvals"][stage] = now()
    return write_task(episode_id, task)


def approved_stage(task: dict, stage: str) -> bool:
    return bool((task.get("approvals") or {}).get(stage))


def safe_file(episode_id: str, rel: str) -> Path:
    base = episode_dir(episode_id).resolve()
    path = (base / rel).resolve()
    if base not in path.parents or not path.is_file():
        raise FileNotFoundError(rel)
    return path
