from __future__ import annotations

import json
import os
import re
import shutil
import unicodedata
from datetime import datetime
from pathlib import Path

from src.common.config import load_config

LANGUAGES: dict[str, str] = {
    "pl": "Polski", "en": "English", "de": "Deutsch", "fr": "Français", "es": "Español",
    "it": "Italiano", "pt": "Português", "nl": "Nederlands", "cs": "Čeština", "hu": "Magyar",
    "tr": "Türkçe", "ru": "Русский", "ar": "العربية", "zh-cn": "中文", "ja": "日本語",
    "ko": "한국어", "hi": "हिन्दी",
}

TEXT_FIELDS = ("product_name", "product_use", "price", "url", "style", "screen_url")

FILE_FIELDS: dict[str, dict] = {
    "product_photos": {"ext": (".jpg", ".jpeg", ".png", ".webp"), "single": False},
    "actor_photo": {"ext": (".jpg", ".jpeg", ".png", ".webp"), "single": True},
    "videos": {"ext": (".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi"), "single": False},
    "product_cards": {"ext": (".docx", ".pdf", ".txt"), "single": False},
    "logo": {"ext": (".png",), "single": True},
}

MAX_COLORS = 8
CARDS = ("k1", "k2", "k3", "k4", "k5", "k6", "k7", "k8", "k9", "k10")
MODEL_SLOTS = ("llm", "critic", "vlm")


def _journal(episode_id: str, card: str, text: str, kind: str) -> None:
    from src.reklamy import memory
    memory.log(episode_id, card, text, kind)


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def root() -> Path:
    paths = load_config()["paths"]
    value = paths.get("reklamy_output_root")
    if not value:
        raise RuntimeError("brak paths.reklamy_output_root w config/pipeline_config.yaml")
    return Path(value)


def episode_dir(episode_id: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", episode_id or "") or ".." in episode_id:
        raise ValueError(f"niepoprawne id odcinka: {episode_id!r}")
    return root() / episode_id


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _slug(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-").lower()[:40] or "reklama"


def empty_form() -> dict:
    form = {"language": "", "colors": []}
    for key in TEXT_FIELDS:
        form[key] = {"value": "", "use": True}
    for key, spec in FILE_FIELDS.items():
        form[key] = None if spec["single"] else []
    return form


def list_episodes() -> list[str]:
    r = root()
    if not r.exists():
        return []
    return sorted((p.name for p in r.iterdir() if (p / "episode.json").is_file()), reverse=True)


def create_episode(name: str) -> dict:
    name = (name or "").strip()
    if not name:
        raise ValueError("podaj nazwę odcinka")
    episode_id = f"{datetime.now():%Y%m%d_%H%M%S}_{_slug(name)}"
    d = root() / episode_id
    d.mkdir(parents=True, exist_ok=False)
    episode = {"id": episode_id, "name": name, "created_at": now(), "approvals": {c: None for c in CARDS},
               "models": {s: None for s in MODEL_SLOTS}}
    _write(d / "episode.json", episode)
    _write(d / "form.json", empty_form())
    return episode


def read_episode(episode_id: str) -> dict:
    path = episode_dir(episode_id) / "episode.json"
    if not path.is_file():
        raise FileNotFoundError(f"nie ma odcinka reklamy: {episode_id}")
    ep = _read(path)
    ep.setdefault("models", {})
    ep.setdefault("revisions", {})
    for slot in MODEL_SLOTS:
        ep["models"].setdefault(slot, None)
    return ep


def set_model(episode_id: str, slot: str, name: str | None) -> dict:
    if slot not in MODEL_SLOTS:
        raise ValueError(f"nieznany slot modelu: {slot}")
    ep = read_episode(episode_id)
    ep["models"][slot] = (name or "").strip() or None
    _write(episode_dir(episode_id) / "episode.json", ep)
    return ep


def clear_approvals_from(episode_id: str, card: str) -> dict:
    ep = read_episode(episode_id)
    for c in CARDS[CARDS.index(card):]:
        ep["approvals"][c] = None
    _write(episode_dir(episode_id) / "episode.json", ep)
    return ep


def set_approval(episode_id: str, card: str, approved: bool) -> dict:
    if card not in CARDS:
        raise ValueError(f"nieznana karta: {card}")
    ep = read_episode(episode_id)
    idx = CARDS.index(card)
    if approved and idx > 0 and not ep["approvals"].get(CARDS[idx - 1]):
        raise ValueError("najpierw zatwierdź poprzednią kartę")
    if not approved:
        if ep["approvals"].get(card):
            _journal(episode_id, card, f"Cofnięto zatwierdzenie karty {card}", "approval")
        return clear_approvals_from(episode_id, card)
    if card == "k2":
        missing = [f"{v['name']} {f['id']}" for v in cut_videos(episode_id) for f in v["fragments"]
                   if not f.get("analysis")]
        if missing:
            raise ValueError("fragmenty bez analizy — uruchom analizę: " + ", ".join(missing))
    if card == "k3":
        result = read_understanding(episode_id).get("result")
        if not result:
            raise ValueError("brak zrozumienia — uruchom kartę 3")
        if result.get("k2_rev") != ep["revisions"].get("k2"):
            raise ValueError("materiały zmieniły się po przeliczeniu — przelicz zrozumienie")
        if result.get("answers_rev") != read_understanding(episode_id).get("answers_rev"):
            raise ValueError("odpowiedzi zmieniły się po przeliczeniu — przelicz zrozumienie")
    if card == "k4":
        data = read_concepts(episode_id)
        if not data["chosen"]:
            raise ValueError("wybierz koncepcję")
        if data.get("k3_rev") != ep["revisions"].get("k3"):
            raise ValueError("zrozumienie (karta 3) zmieniło się — wygeneruj koncepcje od nowa")
    if card == "k5":
        data = read_scripts(episode_id)
        if not data["chosen"]:
            raise ValueError("wybierz wersję scenariusza")
        if data.get("k4_rev") != ep["revisions"].get("k4"):
            raise ValueError("koncepcja (karta 4) zmieniła się — wygeneruj scenariusz od nowa")
        chosen = next(x for x in data["scripts"] if x["id"] == data["chosen"])
        errors = [p["text"] for p in chosen.get("problems") or [] if p.get("level") == "error"]
        if errors:
            raise ValueError("scenariusz ma błędy do poprawy: " + "; ".join(errors))
    if card == "k6":
        from src.reklamy import k6_cast
        k6_cast.check_ready(episode_id)
    if card == "k7":
        from src.reklamy import k7_audio
        k7_audio.check_ready(episode_id)
    if card == "k8":
        from src.reklamy import k8_frames
        k8_frames.check_ready(episode_id)
    if card == "k9":
        from src.reklamy import k9_video
        k9_video.check_ready(episode_id)
    if card == "k10":
        from src.reklamy import k10_montage
        k10_montage.check_ready(episode_id)
    ep["approvals"][card] = now()
    ep["revisions"][card] = int(ep["revisions"].get(card) or 0) + 1
    _write(episode_dir(episode_id) / "episode.json", ep)
    _journal(episode_id, card, f"Zatwierdzono kartę {card}{_approval_detail(episode_id, card)}", "approval")
    return ep


def _approval_detail(episode_id: str, card: str) -> str:
    try:
        if card == "k3":
            r = read_understanding(episode_id).get("result") or {}
            return f": {len(r.get('facts') or [])} faktów, {len(r.get('assumptions') or [])} założeń"
        if card == "k4":
            d = read_concepts(episode_id)
            c = next((x for x in d["concepts"] if x["id"] == d["chosen"]), {})
            return f": koncepcja {c.get('id')} „{c.get('title')}” — hook: {c.get('hook')}; CTA: {c.get('cta')}"
        if card == "k5":
            d = read_scripts(episode_id)
            s = next((x for x in d["scripts"] if x["id"] == d["chosen"]), {})
            return f": scenariusz {s.get('id')} „{s.get('title')}”, {len(s.get('scenes') or [])} scen, ~{s.get('total_s')} s"
        if card == "k8":
            d = read_frames(episode_id)
            src = []
            for sid, e in d["scenes"].items():
                c = next((x for x in e.get("candidates") or [] if x["file"] == e.get("chosen")), {})
                src.append(f"{sid}: {'Twoje zdjęcie' if c.get('source') == 'own' else 'Qwen'}")
            return ": klatki — " + ", ".join(src) if src else ""
    except (OSError, ValueError, KeyError):
        return ""
    return ""


def read_form(episode_id: str) -> dict:
    read_episode(episode_id)
    path = episode_dir(episode_id) / "form.json"
    form = _read(path) if path.is_file() else {}
    base = empty_form()
    base.update(form)
    return base


def _write_form(episode_id: str, form: dict) -> dict:
    _write(episode_dir(episode_id) / "form.json", form)
    clear_approvals_from(episode_id, "k1")
    return form


def normalize_colors(values) -> list[str]:
    out: list[str] = []
    for v in values or []:
        m = re.fullmatch(r"#?([0-9a-fA-F]{6})", str(v).strip())
        if m and f"#{m.group(1).upper()}" not in out:
            out.append(f"#{m.group(1).upper()}")
    if len(out) > MAX_COLORS:
        raise ValueError(f"maksymalnie {MAX_COLORS} kolorów")
    return out


def save_fields(episode_id: str, data: dict) -> dict:
    form = read_form(episode_id)
    if "language" in data:
        lang = str(data["language"] or "")
        if lang and lang not in LANGUAGES:
            raise ValueError(f"nieznany język: {lang}")
        form["language"] = lang
    for key in TEXT_FIELDS:
        if key in data:
            item = data[key] or {}
            form[key] = {"value": str(item.get("value") or "").strip(), "use": bool(item.get("use", True))}
    if "colors" in data:
        form["colors"] = normalize_colors(data["colors"])
    for key, spec in FILE_FIELDS.items():
        uses = (data.get("file_use") or {}).get(key)
        if uses is None:
            continue
        items = [form[key]] if spec["single"] else form[key]
        for item in items:
            if item and item["file"] in uses:
                item["use"] = bool(uses[item["file"]])
    return _write_form(episode_id, form)


def _safe_name(name: str) -> str:
    stem, ext = os.path.splitext(Path(name).name)
    stem = unicodedata.normalize("NFKD", stem).encode("ascii", "ignore").decode("ascii")
    stem = re.sub(r"[^A-Za-z0-9_-]+", "_", stem).strip("_") or "plik"
    return f"{stem[:60]}{ext.lower()}"


def add_file(episode_id: str, field: str, filename: str, stream) -> dict:
    if field not in FILE_FIELDS:
        raise ValueError(f"nieznane pole pliku: {field}")
    spec = FILE_FIELDS[field]
    ext = os.path.splitext(filename or "")[1].lower()
    if ext not in spec["ext"]:
        raise ValueError(f"{filename}: niedozwolony format — dozwolone: {', '.join(spec['ext'])}")
    form = read_form(episode_id)
    d = episode_dir(episode_id) / "materials" / field
    d.mkdir(parents=True, exist_ok=True)
    name = _safe_name(filename)
    dest = d / name
    n = 2
    while dest.exists():
        dest = d / f"{Path(name).stem}_{n}{Path(name).suffix}"
        n += 1
    tmp = dest.with_suffix(dest.suffix + ".part")
    with tmp.open("wb") as out:
        shutil.copyfileobj(stream, out, length=8 * 1024 * 1024)
    if tmp.stat().st_size == 0:
        tmp.unlink()
        raise ValueError(f"{filename}: pusty plik")
    os.replace(tmp, dest)
    item = {"file": f"materials/{field}/{dest.name}", "name": Path(filename).name,
            "size": dest.stat().st_size, "use": True, "added_at": now()}
    if spec["single"]:
        old = form[field]
        if old:
            (episode_dir(episode_id) / old["file"]).unlink(missing_ok=True)
        form[field] = item
    else:
        form[field].append(item)
    _write_form(episode_id, form)
    return item


def delete_file(episode_id: str, field: str, rel: str) -> dict:
    if field not in FILE_FIELDS:
        raise ValueError(f"nieznane pole pliku: {field}")
    form = read_form(episode_id)
    if FILE_FIELDS[field]["single"]:
        if not form[field] or form[field]["file"] != rel:
            raise FileNotFoundError(rel)
        form[field] = None
    else:
        if rel not in [x["file"] for x in form[field]]:
            raise FileNotFoundError(rel)
        form[field] = [x for x in form[field] if x["file"] != rel]
    (episode_dir(episode_id) / rel).unlink(missing_ok=True)
    return _write_form(episode_id, form)


def safe_file(episode_id: str, rel: str) -> Path:
    base = episode_dir(episode_id).resolve()
    path = (base / rel).resolve()
    if base not in path.parents or not path.is_file():
        raise FileNotFoundError(rel)
    return path


def _probe_duration(path: Path) -> float:
    import subprocess

    import imageio_ffmpeg
    err = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-i", str(path)],
                         capture_output=True, text=True, encoding="utf-8", errors="replace").stderr
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", err)
    if not m:
        raise ValueError(f"ffmpeg nie odczytał długości nagrania: {path.name}")
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))


def read_cuts(episode_id: str) -> dict:
    path = episode_dir(episode_id) / "cuts.json"
    return _read(path) if path.is_file() else {"videos": {}}


def write_cuts(episode_id: str, cuts: dict) -> dict:
    _write(episode_dir(episode_id) / "cuts.json", cuts)
    return cuts


def cut_videos(episode_id: str) -> list[dict]:
    form = read_form(episode_id)
    cuts = read_cuts(episode_id)
    out, changed = [], False
    for item in form["videos"]:
        if not item.get("use"):
            continue
        entry = cuts["videos"].get(item["file"])
        if entry is None:
            entry = {"whisper": False, "fragments": []}
            cuts["videos"][item["file"]] = entry
            changed = True
        if "duration" not in entry:
            entry["duration"] = round(_probe_duration(episode_dir(episode_id) / item["file"]), 3)
            changed = True
        out.append({"file": item["file"], "name": item["name"], **entry})
    if changed:
        write_cuts(episode_id, cuts)
    return out


def save_video_cuts(episode_id: str, video: str, whisper: bool, fragments: list) -> dict:
    form = read_form(episode_id)
    if video not in [v["file"] for v in form["videos"]]:
        raise FileNotFoundError(video)
    cut_videos(episode_id)
    cuts = read_cuts(episode_id)
    entry = cuts["videos"][video]
    duration = float(entry["duration"])
    old = {f["id"]: f for f in entry.get("fragments") or []}
    used = [int(i[1:]) for i in old if re.fullmatch(r"f\d+", i)]
    next_n = (max(used) + 1) if used else 1
    new = []
    for f in fragments or []:
        try:
            a, b = round(float(f["start"]), 2), round(float(f["end"]), 2)
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("fragment musi mieć początek i koniec w sekundach") from exc
        if not (0 <= a < b <= duration + 0.01):
            raise ValueError(f"fragment {a}-{b} s poza nagraniem (0-{duration:.2f} s)")
        fid = f.get("id") if f.get("id") in old else None
        if fid is None:
            fid = f"f{next_n:02d}"
            next_n += 1
        prev = old.get(fid) or {}
        same = prev.get("start") == a and prev.get("end") == b
        new.append({"id": fid, "start": a, "end": b,
                    "analysis": prev.get("analysis") if same else None,
                    "transcript": prev.get("transcript") if same and whisper else None})
    if entry.get("whisper") != bool(whisper):
        for f in new:
            f["transcript"] = None
            f["analysis"] = None
    entry["whisper"] = bool(whisper)
    entry["fragments"] = sorted(new, key=lambda x: x["start"])
    write_cuts(episode_id, cuts)
    clear_approvals_from(episode_id, "k2")
    return entry


def save_fragment_analysis(episode_id: str, video: str, fragment_id: str, analysis: dict) -> dict:
    cuts = read_cuts(episode_id)
    frag = next((f for f in (cuts["videos"].get(video) or {}).get("fragments") or [] if f["id"] == fragment_id), None)
    if frag is None or not frag.get("analysis"):
        raise FileNotFoundError(f"{video}:{fragment_id}")
    frag["analysis"] = {**analysis, "edited_at": now()}
    write_cuts(episode_id, cuts)
    clear_approvals_from(episode_id, "k2")
    return frag


def read_understanding(episode_id: str) -> dict:
    path = episode_dir(episode_id) / "understanding.json"
    data = _read(path) if path.is_file() else {}
    data.setdefault("research", False)
    data.setdefault("answers", [])
    data.setdefault("result", None)
    data.setdefault("answers_rev", 0)
    return data


def write_understanding(episode_id: str, data: dict) -> dict:
    _write(episode_dir(episode_id) / "understanding.json", data)
    return data


def set_research(episode_id: str, enabled: bool) -> dict:
    data = read_understanding(episode_id)
    data["research"] = bool(enabled)
    return write_understanding(episode_id, data)


def save_answers(episode_id: str, answers: list) -> dict:
    data = read_understanding(episode_id)
    old = {a["id"] for a in data["answers"]}
    used = [int(i[1:]) for i in old if re.fullmatch(r"a\d+", i)]
    next_n = (max(used) + 1) if used else 1
    out = []
    for a in answers or []:
        text = str((a or {}).get("answer") or "").strip()
        if not text:
            continue
        aid = a.get("id") if a.get("id") in old else None
        if aid is None:
            aid = f"a{next_n}"
            next_n += 1
        out.append({"id": aid, "question": str(a.get("question") or "").strip(), "answer": text})
    if out == data["answers"]:
        return data
    data["answers"] = out
    data["answers_rev"] = int(data["answers_rev"]) + 1
    write_understanding(episode_id, data)
    for a in out:
        _journal(episode_id, "k3", f"Twoja odpowiedź na pytanie „{a['question']}”: {a['answer']}", "edit")
    clear_approvals_from(episode_id, "k3")
    return data


DEFAULT_HOOKS = [
    "Czy wiedziałeś, że…?",
    "Co jak brakuje…?",
    "Założę się, że nie wiedziałeś…",
    "Myślisz, że wiesz, jak…?",
    "Większość ludzi nie ma pojęcia, że…",
    "Nikt ci tego nie powiedział, ale…",
    "Zanim znowu…, zobacz to.",
    "Dlaczego nikt nie mówi o…?",
]

CONCEPT_FIELDS = ("title", "hook", "hook_visual", "idea", "flow", "cast", "cta", "why")
CONCEPT_LISTS = ("video", "facts")


def read_hooks() -> list[str]:
    path = root() / "hook_examples.json"
    return _read(path)["hooks"] if path.is_file() else list(DEFAULT_HOOKS)


def save_hooks(hooks: list) -> list[str]:
    out = []
    for h in hooks or []:
        h = str(h).strip()
        if h and h not in out:
            out.append(h)
    root().mkdir(parents=True, exist_ok=True)
    _write(root() / "hook_examples.json", {"hooks": out})
    return out


def read_concepts(episode_id: str) -> dict:
    path = episode_dir(episode_id) / "concepts.json"
    data = _read(path) if path.is_file() else {}
    data.setdefault("concepts", [])
    data.setdefault("chosen", None)
    data.setdefault("k3_rev", None)
    data.setdefault("request", None)
    return data


def write_concepts(episode_id: str, data: dict) -> dict:
    _write(episode_dir(episode_id) / "concepts.json", data)
    return data


def _concept(data: dict, concept_id: str) -> dict:
    c = next((x for x in data["concepts"] if x["id"] == concept_id), None)
    if c is None:
        raise FileNotFoundError(concept_id)
    return c


def edit_concept(episode_id: str, concept_id: str, fields: dict) -> dict:
    data = read_concepts(episode_id)
    c = _concept(data, concept_id)
    for k in CONCEPT_FIELDS:
        if k in fields:
            c[k] = str(fields[k] or "").strip()
    for k in CONCEPT_LISTS:
        if k in fields:
            c[k] = [str(x).strip() for x in fields[k] or [] if str(x).strip()]
    c["version"] = int(c.get("version") or 1) + 1
    c["edited_at"] = now()
    from src.reklamy.k4_concepts import hook_problems
    c["problems"] = [p for p in c.get("problems") or [] if not p.startswith("hook ma ")] + hook_problems(c.get("hook", ""))
    if c.get("review"):
        c["review"]["stale"] = True
    write_concepts(episode_id, data)
    changed = ", ".join(f"{k}: {c[k]}" for k in CONCEPT_FIELDS if k in fields)
    _journal(episode_id, "k4", f"Ręcznie poprawiłeś koncepcję {concept_id} „{c.get('title')}” — {changed}", "edit")
    if data["chosen"] == concept_id:
        clear_approvals_from(episode_id, "k4")
    return c


def delete_concept(episode_id: str, concept_id: str) -> dict:
    data = read_concepts(episode_id)
    _concept(data, concept_id)
    gone = _concept(data, concept_id)
    _journal(episode_id, "k4", f"Odrzuciłeś (usunąłeś) koncepcję {concept_id} „{gone.get('title')}” — hook: {gone.get('hook')}",
             "choice")
    data["concepts"] = [x for x in data["concepts"] if x["id"] != concept_id]
    if data["chosen"] == concept_id:
        data["chosen"] = None
        clear_approvals_from(episode_id, "k4")
    return write_concepts(episode_id, data)


def choose_concept(episode_id: str, concept_id: str | None) -> dict:
    data = read_concepts(episode_id)
    if concept_id:
        c = _concept(data, concept_id)
        _journal(episode_id, "k4", f"Wybrałeś koncepcję {concept_id} „{c.get('title')}”", "choice")
    data["chosen"] = concept_id or None
    write_concepts(episode_id, data)
    clear_approvals_from(episode_id, "k4")
    return data


def set_concepts_request(episode_id: str, request: dict) -> dict:
    data = read_concepts(episode_id)
    if request.get("concept"):
        _concept(data, request["concept"])
    data["request"] = request
    return write_concepts(episode_id, data)


def fragment_index(episode_id: str) -> dict:
    out = {}
    for vn, v in enumerate(cut_videos(episode_id), 1):
        for f in v["fragments"]:
            out[f"video:{vn}#{f['id']}"] = {"file": v["file"], "name": v["name"], "fragment": f["id"],
                                            "start": f["start"], "end": f["end"],
                                            "duration": round(f["end"] - f["start"], 2)}
    return out


def read_scripts(episode_id: str) -> dict:
    path = episode_dir(episode_id) / "scripts.json"
    data = _read(path) if path.is_file() else {}
    data.setdefault("scripts", [])
    data.setdefault("chosen", None)
    data.setdefault("k4_rev", None)
    data.setdefault("request", None)
    return data


def write_scripts(episode_id: str, data: dict) -> dict:
    _write(episode_dir(episode_id) / "scripts.json", data)
    return data


def _script(data: dict, script_id: str) -> dict:
    s = next((x for x in data["scripts"] if x["id"] == script_id), None)
    if s is None:
        raise FileNotFoundError(script_id)
    return s


def delete_script(episode_id: str, script_id: str) -> dict:
    data = read_scripts(episode_id)
    gone = _script(data, script_id)
    _journal(episode_id, "k5", f"Odrzuciłeś (usunąłeś) scenariusz {script_id} „{gone.get('title')}”", "choice")
    data["scripts"] = [x for x in data["scripts"] if x["id"] != script_id]
    if data["chosen"] == script_id:
        data["chosen"] = None
        clear_approvals_from(episode_id, "k5")
    return write_scripts(episode_id, data)


def choose_script(episode_id: str, script_id: str | None) -> dict:
    data = read_scripts(episode_id)
    if script_id:
        s = _script(data, script_id)
        _journal(episode_id, "k5", f"Wybrałeś scenariusz {script_id} „{s.get('title')}”", "choice")
    data["chosen"] = script_id or None
    write_scripts(episode_id, data)
    clear_approvals_from(episode_id, "k5")
    return data


def set_scripts_request(episode_id: str, request: dict) -> dict:
    data = read_scripts(episode_id)
    if request.get("script"):
        _script(data, request["script"])
    data["request"] = request
    return write_scripts(episode_id, data)


def read_cast(episode_id: str) -> dict:
    path = episode_dir(episode_id) / "cast.json"
    data = _read(path) if path.is_file() else {}
    data.setdefault("characters", {})
    data.setdefault("count", None)
    data.setdefault("k5_rev", None)
    data.setdefault("request", None)
    return data


def write_cast(episode_id: str, data: dict) -> dict:
    _write(episode_dir(episode_id) / "cast.json", data)
    return data


def read_audio(episode_id: str) -> dict:
    path = episode_dir(episode_id) / "audio.json"
    data = _read(path) if path.is_file() else {}
    for key, default in (("voices", {}), ("scenes", {}), ("spoken_names", {}), ("music", None),
                         ("music_prompt", ""), ("k5_rev", None), ("request", None)):
        data.setdefault(key, default)
    return data


def write_audio(episode_id: str, data: dict) -> dict:
    _write(episode_dir(episode_id) / "audio.json", data)
    return data


def read_frames(episode_id: str) -> dict:
    path = episode_dir(episode_id) / "frames.json"
    data = _read(path) if path.is_file() else {}
    data.setdefault("scenes", {})
    data.setdefault("request", None)
    return data


def write_frames(episode_id: str, data: dict) -> dict:
    _write(episode_dir(episode_id) / "frames.json", data)
    return data


def read_video(episode_id: str) -> dict:
    path = episode_dir(episode_id) / "video.json"
    data = _read(path) if path.is_file() else {}
    data.setdefault("scenes", {})
    data.setdefault("wan_jobs", [])
    data.setdefault("request", None)
    return data


def write_video(episode_id: str, data: dict) -> dict:
    _write(episode_dir(episode_id) / "video.json", data)
    return data


def read_montage(episode_id: str) -> dict:
    path = episode_dir(episode_id) / "montage.json"
    data = _read(path) if path.is_file() else {}
    for key, default in (("sections", {}), ("texts", {}), ("options", {}), ("segments", {}),
                         ("final", None), ("request", None)):
        data.setdefault(key, default)
    return data


def write_montage(episode_id: str, data: dict) -> dict:
    _write(episode_dir(episode_id) / "montage.json", data)
    return data
