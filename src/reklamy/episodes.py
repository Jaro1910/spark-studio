from __future__ import annotations

import copy
import hashlib
import json
import re
import unicodedata
from datetime import datetime
from pathlib import Path

from src.common.config import load_config

EPISODE_STATE_FILENAME = "episode.json"
FORM_FILENAME = "form.json"
SCRAPE_FILENAME = "scrape.json"
BRIEF_FILENAME = "brief.json"

INPUT_KINDS: dict[str, tuple[str, ...]] = {
    "photos": (".jpg", ".jpeg", ".png", ".webp"),
    "docs": (".docx", ".md", ".txt"),
    "examples": (".mp4", ".mov", ".webm", ".jpg", ".jpeg", ".png", ".webp"),
    "footage": (".mp4", ".mov", ".webm", ".mkv", ".m4v"),
    "logo": (".svg", ".png", ".webp", ".jpg", ".jpeg"),
    "presenter": (".jpg", ".jpeg", ".png", ".webp"),
}

PHOTO_TAGS = ("packshot", "in_use", "detail_label")

LANGUAGES: dict[str, str] = {
    "en": "English", "pl": "Polski", "de": "Deutsch", "fr": "Français",
    "es": "Español", "it": "Italiano", "pt": "Português", "nl": "Nederlands",
    "cs": "Čeština", "hu": "Magyar", "tr": "Türkçe", "ru": "Русский",
    "ar": "العربية", "zh-cn": "中文", "ja": "日本語", "ko": "한국어", "hi": "हिन्दी",
}

PLATFORMS: dict[str, str] = {
    "instagram_reels": "Instagram Reels",
    "facebook_reels": "Facebook Reels",
    "tiktok": "TikTok",
    "youtube_shorts": "YouTube Shorts",
    "instagram_feed": "Instagram (feed)",
    "youtube": "YouTube (poziomo)",
}

FORMATS = ("9:16", "1:1", "16:9")
AD_TYPES = ("auto", "broll", "presenter", "hybrid")
PRESENTER_MODES = ("none", "generate", "upload")
VOICE_KINDS = ("builtin", "clone")
DURATION_MIN_S, DURATION_MAX_S = 6, 30
MAX_BRAND_COLORS = 8

MODEL_SLOTS = ("K1", "K1_vlm", "KV_vlm", "K2", "K3", "K4", "K4_critic", "K5", "K7")

ARTIFACTS = {
    "footage": "footage.json",
    "dossier": "dossier.json",
    "candidates": "candidates.json",
    "scripts": "scripts.json",
    "storyboard": "storyboard.json",
    "frames": "frames.json",
    "audio": "audio.json",
    "video": "video.json",
    "final": "final.json",
}

DEFAULT_FORM: dict = {
    "sources": {"url": True, "photos": True, "documents": True, "examples": False,
                "footage": True},
    "product_url": "",
    "product": {
        "name": "", "category": "", "usp": "", "price": "", "offer": "",
        "claims_required": [], "disclaimers": [], "forbidden_words": [],
        "dimensions": "",
    },
    "brand": {"name": "", "website": "", "website_spoken": "", "pronunciation": [],
              "tone": "", "colors": "", "font": ""},
    "market": {
        "languages": ["en"],
        "platforms": ["instagram_reels", "tiktok"],
        "format": "9:16",
        "duration_s": 15,
    },
    "voice": {"kind": "builtin", "builtin": "", "clone_file": "", "consent": False},
    "presenter": {"mode": "none", "portrait_file": ""},
    "ad_type": "auto",
    "variants": {"hooks": 3, "angles": 1},
    "photos": [],
    "provenance": {},
    "price_confirmed": False,
}


def ads_root() -> Path:
    paths_cfg = load_config()["paths"]
    root = paths_cfg.get("ads_output_root")
    if not root:
        root = str(Path(paths_cfg["output_root"]) / "_reklamy")
    return Path(root)


def episode_dir(episode_id: str) -> Path:
    if not episode_id or "/" in episode_id or "\\" in episode_id or ".." in episode_id:
        raise ValueError(f"Niedozwolone episode_id: {episode_id!r}")
    return ads_root() / episode_id


def inputs_dir(episode_id: str, kind: str) -> Path:
    if kind not in INPUT_KINDS:
        raise ValueError(f"Nieznany rodzaj pliku {kind!r} — dozwolone: {sorted(INPUT_KINDS)}")
    return episode_dir(episode_id) / "inputs" / kind


def _read_json(path: Path, missing_msg: str) -> dict:
    if not path.exists():
        raise FileNotFoundError(missing_msg)
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _slugify(title: str) -> str:
    normalized = unicodedata.normalize("NFKD", title)
    ascii_only = normalized.encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", ascii_only).strip("-").lower()
    return slug[:40] or "reklama"


def list_episodes() -> list[str]:
    root = ads_root()
    if not root.exists():
        return []
    return sorted(
        (p.name for p in root.iterdir() if p.is_dir() and (p / EPISODE_STATE_FILENAME).exists()),
        reverse=True,
    )


def create_episode(title: str, now: datetime | None = None) -> str:
    title = (title or "").strip()
    if not title:
        raise ValueError("Tytuł odcinka nie może być pusty.")
    stamp = (now or datetime.now()).strftime("%Y%m%d_%H%M%S")
    episode_id = f"{stamp}_{_slugify(title)}"
    ep_dir = episode_dir(episode_id)
    ep_dir.mkdir(parents=True, exist_ok=False)
    for kind in INPUT_KINDS:
        (ep_dir / "inputs" / kind).mkdir(parents=True, exist_ok=True)
    _write_json(ep_dir / EPISODE_STATE_FILENAME, {
        "episode_id": episode_id,
        "title": title,
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "models": {},
    })
    form = copy.deepcopy(DEFAULT_FORM)
    form["title"] = title
    _write_json(ep_dir / FORM_FILENAME, form)
    return episode_id


def read_episode(episode_id: str) -> dict:
    return _read_json(episode_dir(episode_id) / EPISODE_STATE_FILENAME,
                      f"Odcinek reklamy nie istnieje: {episode_id}")


def set_models(episode_id: str, models: dict[str, str | None]) -> dict:
    state = read_episode(episode_id)
    current = dict(state.get("models") or {})
    for slot, name in models.items():
        if slot not in MODEL_SLOTS:
            raise ValueError(f"Nieznany slot modelu {slot!r} — dozwolone: {MODEL_SLOTS}")
        if name:
            current[slot] = str(name).strip()
        else:
            current.pop(slot, None)
    state["models"] = current
    _write_json(episode_dir(episode_id) / EPISODE_STATE_FILENAME, state)
    return state


def _deep_fill(defaults: dict, data: dict) -> dict:
    out = copy.deepcopy(data)
    for key, value in defaults.items():
        if key not in out:
            out[key] = copy.deepcopy(value)
        elif isinstance(value, dict) and isinstance(out[key], dict):
            out[key] = _deep_fill(value, out[key])
    return out


def read_form(episode_id: str) -> dict:
    data = _read_json(episode_dir(episode_id) / FORM_FILENAME,
                      f"Brak formularza odcinka {episode_id}")
    return _deep_fill(DEFAULT_FORM, data)


def _lines(value) -> list[str]:
    if isinstance(value, list):
        items = value
    else:
        items = str(value or "").splitlines()
    return [str(v).strip() for v in items if str(v).strip()]


def validate_form(form: dict) -> dict:
    f = _deep_fill(DEFAULT_FORM, form)
    p = f["product"]
    for key in ("claims_required", "disclaimers", "forbidden_words"):
        p[key] = _lines(p.get(key))
    for key in ("name", "category", "usp", "price", "offer", "dimensions"):
        p[key] = str(p.get(key) or "").strip()
    f["product_url"] = str(f.get("product_url") or "").strip()
    br = f["brand"]
    for key in ("name", "website", "website_spoken", "tone", "colors", "font"):
        br[key] = str(br.get(key) or "").strip()
    br["pronunciation"] = [x for x in _lines(br.get("pronunciation")) if "=" in x]
    colors = []
    for c in re.findall(r"#[0-9a-fA-F]{6}\b", br["colors"]):
        if c.upper() not in colors:
            colors.append(c.upper())
    br["colors"] = ", ".join(colors[:MAX_BRAND_COLORS])

    m = f["market"]
    m["languages"] = [x for x in (m.get("languages") or []) if x in LANGUAGES]
    m["platforms"] = [x for x in (m.get("platforms") or []) if x in PLATFORMS]
    if m.get("format") not in FORMATS:
        raise ValueError(f"format musi być jednym z {FORMATS}")
    duration = int(m.get("duration_s") or 15)
    if not DURATION_MIN_S <= duration <= DURATION_MAX_S:
        raise ValueError(f"duration_s musi być w zakresie {DURATION_MIN_S}-{DURATION_MAX_S}")
    m["duration_s"] = duration

    v = f["voice"]
    if v.get("kind") not in VOICE_KINDS:
        raise ValueError(f"voice.kind musi być jednym z {VOICE_KINDS}")
    v["consent"] = bool(v.get("consent"))

    if f["presenter"].get("mode") not in PRESENTER_MODES:
        raise ValueError(f"presenter.mode musi być jednym z {PRESENTER_MODES}")
    if f.get("ad_type") not in AD_TYPES:
        raise ValueError(f"ad_type musi być jednym z {AD_TYPES}")

    var = f["variants"]
    var["hooks"] = max(1, min(5, int(var.get("hooks") or 3)))
    var["angles"] = max(1, min(3, int(var.get("angles") or 1)))

    for photo in f.get("photos") or []:
        if photo.get("tag") and photo["tag"] not in PHOTO_TAGS:
            raise ValueError(f"tag zdjęcia musi być jednym z {PHOTO_TAGS} albo pusty")
    f["sources"] = {k: bool(f["sources"].get(k)) for k in DEFAULT_FORM["sources"]}
    f["price_confirmed"] = bool(f.get("price_confirmed"))
    return f


def write_form(episode_id: str, form: dict) -> dict:
    episode_dir(episode_id)
    if not (episode_dir(episode_id) / EPISODE_STATE_FILENAME).exists():
        raise FileNotFoundError(f"Odcinek reklamy nie istnieje: {episode_id}")
    clean = validate_form(form)
    ep_dir = episode_dir(episode_id)
    clean["photos"] = [p for p in clean.get("photos") or []
                       if (ep_dir / "inputs" / p.get("file", "")).is_file()]
    _write_json(ep_dir / FORM_FILENAME, clean)
    return clean


def _safe_filename(name: str) -> str:
    stem, dot, ext = Path(name).name.rpartition(".")
    if not dot:
        stem, ext = ext, ""
    normalized = unicodedata.normalize("NFKD", stem).encode("ascii", "ignore").decode("ascii")
    stem = re.sub(r"[^a-zA-Z0-9_-]+", "_", normalized).strip("_")[:60] or "plik"
    return f"{stem}.{ext.lower()}" if ext else stem


def save_input(episode_id: str, kind: str, filename: str, content: bytes,
               from_web: bool = False) -> str:
    target_dir = inputs_dir(episode_id, kind)
    suffix = Path(filename).suffix.lower()
    if suffix not in INPUT_KINDS[kind]:
        raise ValueError(f"Rozszerzenie {suffix!r} niedozwolone dla {kind} — "
                         f"dozwolone: {', '.join(INPUT_KINDS[kind])}")
    if not content:
        raise ValueError("Pusty plik.")
    target_dir.mkdir(parents=True, exist_ok=True)

    digest = hashlib.sha256(content).hexdigest()
    for existing in target_dir.iterdir():
        if existing.is_file() and hashlib.sha256(existing.read_bytes()).hexdigest() == digest:
            return f"{kind}/{existing.name}"

    name = _safe_filename(filename)
    if from_web and not name.startswith("web_"):
        name = f"web_{name}"
    path = target_dir / name
    n = 2
    while path.exists():
        path = target_dir / f"{Path(name).stem}_{n}{Path(name).suffix}"
        n += 1
    path.write_bytes(content)
    rel = f"{kind}/{path.name}"

    if kind == "photos":
        form = read_form(episode_id)
        if not any(p.get("file") == rel for p in form["photos"]):
            form["photos"].append({"file": rel, "tag": "", "tag_source": "",
                                   "from_web": from_web})
            _write_json(episode_dir(episode_id) / FORM_FILENAME, form)
    return rel


def save_input_stream(episode_id: str, kind: str, filename: str, stream) -> str:
    import shutil

    target_dir = inputs_dir(episode_id, kind)
    suffix = Path(filename).suffix.lower()
    if suffix not in INPUT_KINDS[kind]:
        raise ValueError(f"Rozszerzenie {suffix!r} niedozwolone dla {kind} — "
                         f"dozwolone: {', '.join(INPUT_KINDS[kind])}")
    target_dir.mkdir(parents=True, exist_ok=True)
    name = _safe_filename(filename)
    tmp = target_dir / f".{name}.part"
    with open(tmp, "wb") as out:
        shutil.copyfileobj(stream, out, length=8 * 1024 * 1024)
    size = tmp.stat().st_size
    if size == 0:
        tmp.unlink()
        raise ValueError("Pusty plik.")
    for existing in target_dir.iterdir():
        if existing.is_file() and existing.name == name and existing.stat().st_size == size:
            tmp.unlink()
            return f"{kind}/{existing.name}"
    path = target_dir / name
    n = 2
    while path.exists():
        path = target_dir / f"{Path(name).stem}_{n}{Path(name).suffix}"
        n += 1
    tmp.replace(path)
    return f"{kind}/{path.name}"


def final_file(episode_id: str, rel: str) -> Path:
    base = (episode_dir(episode_id) / "final").resolve()
    path = (base / rel).resolve()
    if base not in path.parents:
        raise ValueError(f"Niedozwolona ścieżka: {rel!r}")
    return path


def video_file(episode_id: str, rel: str) -> Path:
    base = (episode_dir(episode_id) / "video").resolve()
    path = (base / rel).resolve()
    if base not in path.parents:
        raise ValueError(f"Niedozwolona ścieżka: {rel!r}")
    return path


def audio_file(episode_id: str, rel: str) -> Path:
    base = (episode_dir(episode_id) / "audio").resolve()
    path = (base / rel).resolve()
    if base not in path.parents:
        raise ValueError(f"Niedozwolona ścieżka: {rel!r}")
    return path


def frame_file(episode_id: str, rel: str) -> Path:
    base = (episode_dir(episode_id) / "frames").resolve()
    path = (base / rel).resolve()
    if base not in path.parents:
        raise ValueError(f"Niedozwolona ścieżka: {rel!r}")
    return path


def footage_frame(episode_id: str, rel: str) -> Path:
    base = (episode_dir(episode_id) / "footage").resolve()
    path = (base / rel).resolve()
    if base not in path.parents:
        raise ValueError(f"Niedozwolona ścieżka: {rel!r}")
    return path


def list_inputs(episode_id: str) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for kind in INPUT_KINDS:
        d = inputs_dir(episode_id, kind)
        files = sorted(p for p in d.iterdir() if p.is_file()) if d.exists() else []
        out[kind] = [{"file": f"{kind}/{p.name}", "name": p.name, "size": p.stat().st_size}
                     for p in files if not p.name.startswith(".")]
    return out


def resolve_input(episode_id: str, rel: str) -> Path:
    base = (episode_dir(episode_id) / "inputs").resolve()
    path = (base / rel).resolve()
    if base not in path.parents:
        raise ValueError(f"Niedozwolona ścieżka: {rel!r}")
    return path


def delete_input(episode_id: str, rel: str) -> None:
    path = resolve_input(episode_id, rel)
    if not path.is_file():
        raise FileNotFoundError(f"Brak pliku: {rel}")
    path.unlink()
    form = read_form(episode_id)
    form["photos"] = [p for p in form["photos"] if p.get("file") != rel]
    if form["presenter"].get("portrait_file") == rel:
        form["presenter"]["portrait_file"] = ""
    _write_json(episode_dir(episode_id) / FORM_FILENAME, form)


def read_scrape(episode_id: str) -> dict:
    return _read_json(episode_dir(episode_id) / SCRAPE_FILENAME,
                      "Brak scrape.json — uruchom pobieranie danych ze strony (KS).")


def write_scrape(episode_id: str, data: dict) -> None:
    _write_json(episode_dir(episode_id) / SCRAPE_FILENAME, data)


def read_brief(episode_id: str) -> dict:
    return _read_json(episode_dir(episode_id) / BRIEF_FILENAME,
                      "Brak brief.json — uruchom K1.")


def write_brief(episode_id: str, data: dict) -> dict:
    facts = []
    for fact in data.get("facts") or []:
        text = str(fact.get("text") or "").strip()
        if text:
            fact["text"] = text
            fact["confirmed"] = bool(fact.get("confirmed"))
            facts.append(fact)
    data["facts"] = facts
    data["edited_at"] = datetime.now().isoformat(timespec="seconds")
    _write_json(episode_dir(episode_id) / BRIEF_FILENAME, data)
    return data


def apply_scrape_to_form(episode_id: str) -> dict:
    scrape = read_scrape(episode_id)
    form = read_form(episode_id)
    fields = scrape.get("fields") or {}
    mapping = {"name": "product.name", "category": "product.category",
               "price": "product.price"}
    filled = []
    for src_key, dotted in mapping.items():
        value = (fields.get(src_key) or {}).get("value")
        if not value:
            continue
        section, key = dotted.split(".")
        if not str(form[section].get(key) or "").strip():
            form[section][key] = str(value)
            form["provenance"][dotted] = "web"
            filled.append(dotted)
            if dotted == "product.price":
                form["price_confirmed"] = False
    if not form.get("product_url") and scrape.get("url"):
        form["product_url"] = scrape["url"]
    _write_json(episode_dir(episode_id) / FORM_FILENAME, form)
    return {"form": form, "filled": filled}


def artifact_path(episode_id: str, name: str) -> Path:
    if name not in ARTIFACTS:
        raise ValueError(f"Nieznany artefakt {name!r} — dozwolone: {sorted(ARTIFACTS)}")
    return episode_dir(episode_id) / ARTIFACTS[name]


def read_artifact(episode_id: str, name: str) -> dict:
    return _read_json(artifact_path(episode_id, name),
                      f"Brak {ARTIFACTS.get(name, name)} — uruchom odpowiednią fazę.")


def write_artifact(episode_id: str, name: str, data: dict) -> dict:
    if not isinstance(data, dict):
        raise ValueError("Artefakt musi być obiektem JSON.")
    _write_json(artifact_path(episode_id, name), data)
    return data


def with_status(episode_id: str) -> dict:
    ep_dir = episode_dir(episode_id)
    status = {
        "episode": read_episode(episode_id),
        "has_scrape": (ep_dir / SCRAPE_FILENAME).exists(),
        "has_brief": (ep_dir / BRIEF_FILENAME).exists(),
    }
    for name, filename in ARTIFACTS.items():
        status[f"has_{name}"] = (ep_dir / filename).exists()
    return status


def dump_debug(episode_id: str, phase: str, raw: str) -> Path:
    d = episode_dir(episode_id) / "_debug"
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"{phase}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"
    path.write_text(raw, encoding="utf-8")
    return path
