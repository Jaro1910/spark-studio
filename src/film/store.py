from __future__ import annotations

import html
import json
import os
import re
import subprocess
import unicodedata
import zipfile
from datetime import datetime
from pathlib import Path

from src.common.config import load_config
from src.film import screenplay

SOURCE_EXT = (".docx", ".txt", ".md", ".pdf")
LANGUAGES = {"pl": "Polish", "en": "English"}
DEFAULT_SETTINGS = {
    "language": "pl",
    "target_minutes": None,
    "narrator": False,
    "narrator_voice": "a middle-aged man, deep warm calm storyteller voice, slow pace",
    "visual_style": "",
}


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def root() -> Path:
    paths = load_config()["paths"]
    return Path(paths.get("film_output_root") or Path(paths["output_root"]) / "_film")


def episode_dir(episode_id: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9_\-]+", episode_id or ""):
        raise ValueError(f"niepoprawny identyfikator filmu: {episode_id!r}")
    return root() / episode_id


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def _read(path: Path, default: dict | None = None) -> dict:
    if not path.is_file():
        if default is None:
            raise FileNotFoundError(f"brak pliku {path}")
        return json.loads(json.dumps(default))
    return json.loads(path.read_text(encoding="utf-8"))


def list_episodes() -> list[str]:
    r = root()
    if not r.is_dir():
        return []
    return sorted((d.name for d in r.iterdir() if (d / "episode.json").is_file()), reverse=True)


def read_episode(episode_id: str) -> dict:
    ep = _read(episode_dir(episode_id) / "episode.json")
    ep["settings"] = {**DEFAULT_SETTINGS, **(ep.get("settings") or {})}
    return ep


def write_episode(episode_id: str, ep: dict) -> None:
    _write(episode_dir(episode_id) / "episode.json", ep)


def read_analysis(episode_id: str) -> dict:
    return _read(episode_dir(episode_id) / "analysis.json", {"units": [], "digests": {}, "world": {}})


def write_analysis(episode_id: str, data: dict) -> None:
    _write(episode_dir(episode_id) / "analysis.json", data)


def read_characters(episode_id: str) -> dict:
    return _read(episode_dir(episode_id) / "characters.json", {"characters": []})


def write_characters(episode_id: str, data: dict) -> None:
    _write(episode_dir(episode_id) / "characters.json", data)


def read_scenes(episode_id: str) -> dict:
    return _read(episode_dir(episode_id) / "scenes.json", {"scenes": []})


def write_scenes(episode_id: str, data: dict) -> None:
    _write(episode_dir(episode_id) / "scenes.json", data)


def portrait_rel(cid: str) -> str:
    return f"portraits/{cid}.png"


def voice_rel(cid: str) -> str:
    return f"voices/{cid}.wav"


def line_rel(shot_id: str) -> str:
    return f"audio/{shot_id}_line.wav"


def narration_rel(shot_id: str) -> str:
    return f"audio/{shot_id}_nar.wav"


def frame_rel(shot_id: str) -> str:
    return f"frames/{shot_id}.png"


def video_rel(shot_id: str) -> str:
    return f"video/{shot_id}.mp4"


def upscaled_rel(shot_id: str) -> str:
    return f"upscaled/{shot_id}.mp4"


def music_rel(scene_id: str) -> str:
    return f"music/{scene_id}.wav"


def fx_rel(fx_id: str) -> str:
    return f"fx/{fx_id}.wav"


def segment_rel(scene_id: str) -> str:
    return f"segments/{scene_id}.mp4"


FINAL_REL = "final/film.mp4"
NARRATOR_ID = "narrator"


def _docx_text(path: Path) -> str:
    with zipfile.ZipFile(path) as z:
        xml = z.read("word/document.xml").decode("utf-8", errors="replace")
    out = []
    for para in re.findall(r"<w:p\b.*?</w:p>", xml, flags=re.S):
        style = re.search(r'<w:pStyle w:val="(?:Heading|Nagwek|Nagłówek|Title|Tytu)[^"0-9]*(\d)?"', para)
        body = re.sub(r"<w:tab\b[^>]*/>", "\t", para)
        body = re.sub(r"<w:br\b[^>]*/>|<w:cr\b[^>]*/>", "\n", body)
        body = html.unescape(re.sub(r"<[^>]+>", "", body)).strip()
        if style and body:
            body = "#" * int(style.group(1) or 1) + " " + body.replace("\n", " ")
        out.append(body)
    return "\n\n".join(out)


def _pdf_text(path: Path) -> str:
    try:
        proc = subprocess.run(["pdftotext", "-layout", str(path), "-"], capture_output=True, text=True)
    except FileNotFoundError as exc:
        raise OSError("brak programu pdftotext (pakiet poppler-utils)") from exc
    if proc.returncode != 0:
        raise OSError(proc.stderr.strip()[-200:] or "pdftotext nie odczytał pliku")
    return "\n".join(l for l in proc.stdout.replace("\f", "\n\n").splitlines() if not screenplay.PAGE_FOOTER.match(l.strip()))


def read_text_file(path: Path) -> str:
    ext = path.suffix.lower()
    text = _docx_text(path) if ext == ".docx" else _pdf_text(path) if ext == ".pdf" \
        else path.read_text(encoding="utf-8", errors="replace")
    lines = [l.rstrip() if ext == ".pdf" else re.sub(r"[ \t]+", " ", l).strip() for l in text.splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


_ROMAN = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100}


def _roman(token: str) -> int | None:
    t = token.lower()
    if not t or any(c not in _ROMAN for c in t):
        return None
    total = 0
    for i, c in enumerate(t):
        v = _ROMAN[c]
        total += -v if i + 1 < len(t) and _ROMAN[t[i + 1]] > v else v
    return total


def _plain(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s.lower().replace("ł", "l")) if not unicodedata.combining(c))


def _part_key(name: str) -> tuple:
    stem = _plain(Path(name).stem)
    if re.search(r"\b(prolog|wstep|intro|prologue)\b", stem):
        return (0, 0, stem)
    if re.search(r"\b(epilog|epilogue|zakonczenie)\b", stem):
        return (3, 0, stem)
    for token in re.findall(r"[a-z0-9]+", stem)[1:] or re.findall(r"[a-z0-9]+", stem):
        if token.isdigit():
            return (1, int(token), stem)
        n = _roman(token)
        if n is not None:
            return (1, n, stem)
    return (2, 0, stem)


def scan_sources(path: str, kind: str = "story") -> list[dict]:
    base = Path(path).expanduser()
    if not base.exists():
        raise ValueError(f"nie ma takiej ścieżki: {base}")
    files = [base] if base.is_file() else [p for p in base.rglob("*") if p.is_file() and p.suffix.lower() in SOURCE_EXT]
    files = [p for p in files if p.suffix.lower() in SOURCE_EXT and not p.name.startswith(("~", "."))]
    if not files:
        raise ValueError(f"w {base} nie ma plików {', '.join(SOURCE_EXT)}")
    rel = lambda p: p.relative_to(base) if base.is_dir() else Path(p.name)
    files.sort(key=lambda p: tuple(_part_key(part) for part in rel(p).parts))
    return [{"path": str(p), "name": str(rel(p)), "kind": kind} for p in files]


def import_sources(episode_id: str, found: list[dict]) -> list[dict]:
    d = episode_dir(episode_id)
    out = []
    for n, f in enumerate(found, 1):
        sid = f"{'src' if f['kind'] == 'story' else 'chr'}{n:03d}"
        try:
            text, note = read_text_file(Path(f["path"])), ""
        except (zipfile.BadZipFile, KeyError, OSError) as exc:
            text, note = "", f"nie da się odczytać ({type(exc).__name__})"
        (d / "sources").mkdir(parents=True, exist_ok=True)
        (d / "sources" / f"{sid}.txt").write_text(text, encoding="utf-8")
        out.append({"id": sid, "name": f["name"], "path": f["path"], "kind": f["kind"], "chars": len(text),
                    "role": screenplay.classify(f["name"], text, f["kind"]), "use": True, "note": note})
    by_dir: dict[str, list[dict]] = {}
    for s in out:
        by_dir.setdefault(str(Path(s["path"]).parent), []).append(s)
    for group in by_dir.values():
        stems: dict[str, list[dict]] = {}
        for s in group:
            stems.setdefault(Path(s["path"]).stem.lower(), []).append(s)
        for same in stems.values():
            keep = next((s for s in same if s["path"].lower().endswith(".docx") and s["chars"] >= 200), None)
            for s in same:
                if keep and s is not keep:
                    s.update(use=False, note=f"ten sam dokument co {Path(keep['path']).name}")
        live = [s for s in group if s["use"]]
        for s in live:
            others = sum(o["chars"] for o in live if o is not s)
            if s["chars"] < 200:
                s.update(use=False, note=s["note"] or "pusty plik")
            elif s["role"] == "prose" and len(live) >= 3 and s["chars"] > 0.6 * others:
                s.update(use=False, note="wygląda na zbiór pozostałych plików z tego katalogu")
    return out


def source_role(s: dict) -> str:
    return s.get("role") or ("characters" if s.get("kind") == "characters" else "prose")


def is_screenplay_film(ep: dict) -> bool:
    return any(s["use"] and source_role(s) == "screenplay" for s in ep["sources"])


def source_text(episode_id: str, sid: str) -> str:
    return (episode_dir(episode_id) / "sources" / f"{sid}.txt").read_text(encoding="utf-8")


def slug(text: str, limit: int = 40) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", _plain(text)).strip("_")
    return s[:limit].strip("_") or "film"


def create_episode(title: str, source_path: str, characters_path: str = "", settings: dict | None = None) -> dict:
    title = (title or "").strip()
    if not title:
        raise ValueError("podaj tytuł filmu")
    found = scan_sources(source_path, "story")
    if (characters_path or "").strip():
        found += scan_sources(characters_path, "characters")
    episode_id = f"{datetime.now():%Y%m%d_%H%M%S}_{slug(title)}"
    episode_dir(episode_id).mkdir(parents=True, exist_ok=False)
    ep = {"episode_id": episode_id, "title": title, "created_at": now(), "source_path": source_path,
          "characters_path": characters_path or "",
          "settings": {**DEFAULT_SETTINGS, **{k: v for k, v in (settings or {}).items() if k in DEFAULT_SETTINGS}},
          "sources": import_sources(episode_id, found)}
    write_episode(episode_id, ep)
    return ep


def save_settings(episode_id: str, settings: dict) -> dict:
    ep = read_episode(episode_id)
    for k, v in settings.items():
        if k not in DEFAULT_SETTINGS:
            raise ValueError(f"nieznane ustawienie: {k}")
        ep["settings"][k] = v
    if ep["settings"]["language"] not in LANGUAGES:
        raise ValueError(f"język: {ep['settings']['language']} — dozwolone: {', '.join(LANGUAGES)}")
    tm = ep["settings"]["target_minutes"]
    if tm is not None and not 1 <= float(tm) <= 600:
        raise ValueError("docelowa długość filmu: od 1 do 600 minut")
    write_episode(episode_id, ep)
    return ep


def save_sources(episode_id: str, items: list[dict]) -> dict:
    ep = read_episode(episode_id)
    by_id = {s["id"]: s for s in ep["sources"]}
    if sorted(i.get("id") for i in items) != sorted(by_id):
        raise ValueError("lista plików nie zgadza się z plikami filmu")
    for i in items:
        if i.get("role") is not None and i["role"] not in screenplay.ROLES:
            raise ValueError(f"nieznany rodzaj pliku: {i['role']}")
    ep["sources"] = [{**by_id[i["id"]], "use": bool(i.get("use")), "role": i.get("role") or source_role(by_id[i["id"]])}
                     for i in items]
    write_episode(episode_id, ep)
    return ep


def target_seconds(ep: dict) -> float:
    minutes = ep["settings"].get("target_minutes") or load_config()["film_analysis"]["default_target_minutes"]
    return float(minutes) * 60.0


def characters_by_id(episode_id: str) -> dict[str, dict]:
    return {c["id"]: c for c in read_characters(episode_id)["characters"]}


def needs_portrait(c: dict) -> bool:
    return c.get("role") == "main" or int(c.get("scene_count") or 0) >= 2


def iter_shots(scenes: dict):
    for sc in scenes["scenes"]:
        for sh in sc.get("shots") or []:
            yield sc, sh


def video_kind(shot: dict) -> str:
    if shot.get("kind") == "dialog" and shot.get("line") and shot.get("speaker") \
            and shot.get("face_visible") and shot["speaker"] in (shot.get("characters") or []):
        return "s2v"
    return "i2v"


def shot_status(d: Path, shot: dict) -> dict:
    sid = shot["id"]
    return {"has_line": (d / line_rel(sid)).is_file(), "has_narration": (d / narration_rel(sid)).is_file(),
            "has_frame": (d / frame_rel(sid)).is_file(), "has_video": (d / video_rel(sid)).is_file(),
            "has_upscaled": (d / upscaled_rel(sid)).is_file(),
            "fx_ready": sum((d / fx_rel(f["id"])).is_file() for f in shot.get("fx") or []),
            "video_kind": video_kind(shot)}


def scene_view(episode_id: str, scene: dict) -> dict:
    d = episode_dir(episode_id)
    shots = [{**sh, **shot_status(d, sh), "fx": [{**f, "has": (d / fx_rel(f["id"])).is_file()} for f in sh.get("fx") or []]}
             for sh in scene.get("shots") or []]
    return {**scene, "shots": shots, "has_music": (d / music_rel(scene["id"])).is_file(),
            "has_segment": (d / segment_rel(scene["id"])).is_file(),
            "shots_duration_s": round(sum(float(s.get("duration_s") or 0) for s in shots), 1)}


def scenes_overview(episode_id: str) -> dict:
    d = episode_dir(episode_id)
    out, totals = [], {"shots": 0, "frames": 0, "videos": 0, "upscaled": 0, "duration_s": 0.0}
    for sc in read_scenes(episode_id)["scenes"]:
        shots = sc.get("shots") or []
        st = [shot_status(d, s) for s in shots]
        row = {k: v for k, v in sc.items() if k != "shots"}
        row.update(shots=len(shots), shots_duration_s=round(sum(float(s.get("duration_s") or 0) for s in shots), 1),
                   lines=sum(1 for s in shots if s.get("line") or s.get("narration")),
                   lines_ready=sum(1 for s, x in zip(shots, st)
                                   if (not s.get("line") or x["has_line"]) and (not s.get("narration") or x["has_narration"])
                                   and (s.get("line") or s.get("narration"))),
                   frames=sum(x["has_frame"] for x in st), videos=sum(x["has_video"] for x in st),
                   upscaled=sum(x["has_upscaled"] for x in st), motions=sum(1 for s in shots if (s.get("motion") or {}).get("prompt")),
                   has_music=(d / music_rel(sc["id"])).is_file(), has_segment=(d / segment_rel(sc["id"])).is_file())
        out.append(row)
        totals["shots"] += len(shots)
        totals["frames"] += row["frames"]
        totals["videos"] += row["videos"]
        totals["upscaled"] += row["upscaled"]
        totals["duration_s"] += row["shots_duration_s"] or float(sc.get("duration_s") or 0)
    totals["duration_s"] = round(totals["duration_s"], 1)
    return {"scenes": out, "totals": totals, "has_final": (d / FINAL_REL).is_file()}


def characters_view(episode_id: str) -> dict:
    d = episode_dir(episode_id)
    out = []
    for c in read_characters(episode_id)["characters"]:
        out.append({**c, "needs_portrait": needs_portrait(c), "has_portrait": (d / portrait_rel(c["id"])).is_file(),
                    "has_voice": (d / voice_rel(c["id"])).is_file()})
    return {"characters": out, "narrator_has_voice": (d / voice_rel(NARRATOR_ID)).is_file()}


CHARACTER_FIELDS = ("name", "role", "gender", "age", "description", "portrait_prompt", "voice_description")
SCENE_FIELDS = ("title", "location", "time_of_day", "summary", "mood", "music_prompt", "duration_s")
SHOT_FIELDS = ("kind", "duration_s", "characters", "speaker", "line", "emotion", "narration", "visual",
               "frame_prompt", "camera", "face_visible", "fx", "motion_prompt")


def edit_character(episode_id: str, cid: str, fields: dict) -> dict:
    data = read_characters(episode_id)
    c = next((x for x in data["characters"] if x["id"] == cid), None)
    if c is None:
        raise ValueError(f"nie ma postaci {cid}")
    for k, v in fields.items():
        if k not in CHARACTER_FIELDS:
            raise ValueError(f"pole postaci nie do edycji: {k}")
        c[k] = v
    if c.get("role") not in ("main", "supporting", "minor"):
        raise ValueError("rola: main, supporting albo minor")
    write_characters(episode_id, data)
    return c


def edit_scene(episode_id: str, scene_id: str, fields: dict) -> dict:
    data = read_scenes(episode_id)
    sc = next((x for x in data["scenes"] if x["id"] == scene_id), None)
    if sc is None:
        raise ValueError(f"nie ma sceny {scene_id}")
    for k, v in fields.items():
        if k not in SCENE_FIELDS:
            raise ValueError(f"pole sceny nie do edycji: {k}")
        sc[k] = float(v) if k == "duration_s" else v
    write_scenes(episode_id, data)
    return sc


def edit_shot(episode_id: str, shot_id: str, fields: dict) -> dict:
    cfg = load_config()["film_analysis"]
    data = read_scenes(episode_id)
    known = set(characters_by_id(episode_id))
    for _, sh in iter_shots(data):
        if sh["id"] != shot_id:
            continue
        for k, v in fields.items():
            if k not in SHOT_FIELDS:
                raise ValueError(f"pole ujęcia nie do edycji: {k}")
            if k == "motion_prompt":
                sh.setdefault("motion", {})["prompt"] = str(v or "").strip()
            elif k == "duration_s":
                v = float(v)
                if not float(cfg["min_shot_s"]) <= v <= float(cfg["max_shot_s"]):
                    raise ValueError(f"długość ujęcia: od {cfg['min_shot_s']} do {cfg['max_shot_s']} s")
                sh[k] = round(v, 2)
            elif k == "characters":
                bad = [c for c in v if c not in known]
                if bad:
                    raise ValueError(f"nieznane postacie: {', '.join(bad)}")
                sh[k] = list(v)
            elif k == "speaker":
                if v and v not in known:
                    raise ValueError(f"nieznana postać: {v}")
                sh[k] = v or None
            elif k == "fx":
                sh[k] = normalize_fx(shot_id, v, float(sh.get("duration_s") or cfg["max_shot_s"]))
            elif k == "face_visible":
                sh[k] = bool(v)
            else:
                sh[k] = str(v or "").strip()
        if sh.get("kind") not in ("dialog", "action"):
            raise ValueError("rodzaj ujęcia: dialog albo action")
        if (sh.get("motion") or {}).get("prompt"):
            sh["motion"]["kind"] = video_kind(sh)
        write_scenes(episode_id, data)
        return sh
    raise ValueError(f"nie ma ujęcia {shot_id}")


def normalize_fx(shot_id: str, items, shot_s: float) -> list[dict]:
    out = []
    for it in items or []:
        if not isinstance(it, dict) or not str(it.get("prompt") or "").strip():
            continue
        try:
            start = max(0.0, float(it.get("start_s") or 0))
            dur = float(it.get("duration_s") or shot_s)
        except (TypeError, ValueError):
            start, dur = 0.0, shot_s
        start = min(start, max(0.0, shot_s - 0.5))
        out.append({"id": f"{shot_id}_fx{len(out) + 1}", "prompt": str(it["prompt"]).strip(),
                    "start_s": round(start, 2), "duration_s": round(max(0.5, min(dur, shot_s - start)), 2)})
    return out


def safe_file(episode_id: str, rel: str) -> Path:
    d = episode_dir(episode_id).resolve()
    p = (d / rel).resolve()
    if d not in p.parents or not p.is_file():
        raise FileNotFoundError(f"brak pliku: {rel}")
    return p
