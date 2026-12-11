from __future__ import annotations

import json
import re
import unicodedata
from datetime import datetime
from pathlib import Path

from src.common.config import load_config


CULTURES: dict[str, dict[str, str]] = {
    "slavic": {
        "label": "Slavic Culture",
        "prompt": (
            "CULTURE: Early-medieval SLAVIC. Deities and terms: Perun, "
            "Veles, Mokosh, Svarog; zhertva (offering), Navia (afterlife). "
            "Material world: carved wooden idols, oak and birch groves, "
            "log-built settlements, linen and rough wool, embroidered "
            "geometric patterns, clay vessels, water and fire rites."
        ),
    },
    "celtic": {
        "label": "Celtic Culture",
        "prompt": (
            "CULTURE: Iron-age CELTIC. Terms: druids, Otherworld (Annwn), "
            "Brehon law, Samhain/Beltane. Material world: roundhouses, "
            "hill forts, standing stones, torcs, cauldrons, knotwork and "
            "La Tene ornament, mist over green hills, sacred wells."
        ),
    },
    "nordic": {
        "label": "Nordic Culture",
        "prompt": (
            "CULTURE: Viking-age NORDIC. Terms: Aesir and Vanir, Yggdrasil, "
            "blot (sacrifice), Thing assembly, seidr. Material world: "
            "longhouses and mead halls, runestones, pattern-welded blades, "
            "wool cloaks and furs, fjords, long winters, firelight."
        ),
    },
    "thracian_dacian": {
        "label": "Thracian & Dacian",
        "prompt": (
            "CULTURE: THRACIAN-DACIAN. Terms: Zalmoxis and immortality "
            "belief, the Thracian Rider, draco standard. Material world: "
            "mountain stone fortresses (murus dacicus), cave sanctuaries, "
            "master gold and silver work, wine vessels, falx blades, "
            "high Carpathian landscapes."
        ),
    },
    "scythian_sarmatian": {
        "label": "Scythian & Sarmatian",
        "prompt": (
            "CULTURE: SCYTHIAN-SARMATIAN steppe nomads. Terms: Tabiti fire "
            "goddess, sword cult, kurgan burials, Enarei shamans. Material "
            "world: endless steppe, horses and mounted archers, felt and "
            "leather, portable yurts, gold animal-style plaques, scale "
            "armor, wind and open sky."
        ),
    },
    "baltic": {
        "label": "Baltic Culture",
        "prompt": (
            "CULTURE: BALTIC (Lithuanian/Prussian/Latvian). Terms: Dievas, "
            "Perkunas, Zemyna, sacred fire aukuras, Velines. Material "
            "world: amber, sacred lime trees and groves, wooden roadside "
            "statues, geometric weaving and belt patterns, grass-snake "
            "(zalktis) symbolism, lake and forest land."
        ),
    },
    "germanic": {
        "label": "Germanic Culture",
        "prompt": (
            "CULTURE: continental GERMANIC tribes. Terms: Irminsul world "
            "pillar, wyrd (fate), Nerthus, the Wild Hunt, Thing law, "
            "weregild. Material world: sacred groves and bog offerings, "
            "timber-framed halls, bog-iron smelting, brooches and "
            "bracteates, dark forests and marshland."
        ),
    },
}
EPISODE_STATE_FILENAME = "episode.json"
ALLOWED_SOURCE_EXTENSIONS = (".docx", ".md", ".txt")


def reels_root() -> Path:
    cfg = load_config()
    paths_cfg = cfg["paths"]
    root = paths_cfg.get("api_video_output_root")
    if not root:
        root = str(Path(paths_cfg["output_root"]) / "_api_video")
    return Path(root)


SETTINGS_FILENAME = "reels_settings.json"
DEFAULT_SETTINGS = {
    "api_key": "",
    "model": "gemini-2.5-flash-image",
    "delay_s": 8,
}


def settings_path() -> Path:
    return reels_root() / SETTINGS_FILENAME


def read_settings() -> dict:
    path = settings_path()
    if not path.exists():
        return dict(DEFAULT_SETTINGS)
    merged = dict(DEFAULT_SETTINGS)
    merged.update(json.loads(path.read_text(encoding="utf-8")))
    return merged


def write_settings(api_key: str | None, model: str | None, delay_s: float | None) -> dict:
    current = read_settings()
    if api_key:
        current["api_key"] = api_key.strip()
    if model:
        current["model"] = model.strip()
    if delay_s is not None:
        current["delay_s"] = float(delay_s)
    settings_path().write_text(
        json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return current


def episode_dir(episode_id: str) -> Path:
    return reels_root() / episode_id


def episode_state_path(episode_id: str) -> Path:
    return episode_dir(episode_id) / EPISODE_STATE_FILENAME


CANDIDATES_FILENAME = "candidates.json"


def candidates_path(episode_id: str) -> Path:
    ep_dir = episode_dir(episode_id)
    new_path = ep_dir / CANDIDATES_FILENAME
    legacy = ep_dir / "analysis" / CANDIDATES_FILENAME
    if legacy.exists() and not new_path.exists():
        new_path.parent.mkdir(parents=True, exist_ok=True)
        legacy.replace(new_path)
    return new_path


def scene_audio_rel(candidate_id: str, scene_id: str) -> str:
    return f"audio/{candidate_id}/{scene_id}.wav"


def scene_keyframe_rel(candidate_id: str, scene_id: str) -> str:
    return f"keyframes/{candidate_id}/{scene_id}.png"


def clip_embed_rel(candidate_id: str, clip_id: str) -> str:
    return f"embeds/{candidate_id}/{clip_id}.pt"


def clip_video_rel(candidate_id: str, clip_id: str) -> str:
    return f"clips/{candidate_id}/{clip_id}.mp4"


def scene_segment_rel(candidate_id: str, scene_id: str) -> str:
    return f"segments/{candidate_id}/{scene_id}.mp4"


def final_video_rel(candidate_id: str) -> str:
    return f"final/{candidate_id}.mp4"


def artifact_exists(episode_id: str, rel_path: str) -> bool:
    return (episode_dir(episode_id) / rel_path).is_file()


def with_artifact_status(episode_id: str, data: dict) -> dict:
    out = json.loads(json.dumps(data))
    for cand in out.get("candidates", []):
        cid = cand.get("id", "")
        cand["has_final"] = artifact_exists(episode_id, final_video_rel(cid))
        for scene in cand.get("scenes", []):
            sid = scene.get("id", "")
            scene["has_audio"] = artifact_exists(episode_id, scene_audio_rel(cid, sid))
            scene["has_keyframe"] = artifact_exists(
                episode_id, scene_keyframe_rel(cid, sid))
            scene["has_segment"] = artifact_exists(
                episode_id, scene_segment_rel(cid, sid))
            for clip in scene.get("clips", []) or []:
                cl = clip.get("id", "")
                clip["has_embed"] = artifact_exists(episode_id, clip_embed_rel(cid, cl))
                clip["has_video"] = artifact_exists(episode_id, clip_video_rel(cid, cl))
    return out


def _slugify(title: str) -> str:
    normalized = unicodedata.normalize("NFKD", title)
    ascii_only = normalized.encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", ascii_only).strip("-").lower()
    return slug[:40] or "odcinek"


def list_episodes() -> list[str]:
    root = reels_root()
    if not root.exists():
        return []
    return sorted(
        (p.name for p in root.iterdir() if p.is_dir() and (p / EPISODE_STATE_FILENAME).exists()),
        reverse=True,
    )


def create_episode(
    title: str,
    article_url: str,
    source_filename: str,
    source_bytes: bytes,
    culture: str,
    now: datetime | None = None,
) -> str:
    title = (title or "").strip()
    article_url = (article_url or "").strip()
    culture = (culture or "").strip()
    if not title:
        raise ValueError("Tytuł odcinka nie może być pusty.")
    if not article_url:
        raise ValueError("URL artykułu (CTA) nie może być pusty.")
    if culture not in CULTURES:
        raise ValueError(
            f"Nieznana kultura {culture!r} — dozwolone: {sorted(CULTURES)}."
        )
    suffix = Path(source_filename).suffix.lower()
    if suffix not in ALLOWED_SOURCE_EXTENSIONS:
        raise ValueError(
            f"Niedozwolone rozszerzenie {suffix!r} — dozwolone: "
            f"{', '.join(ALLOWED_SOURCE_EXTENSIONS)}."
        )

    stamp = (now or datetime.now()).strftime("%Y%m%d_%H%M%S")
    episode_id = f"{stamp}_{_slugify(title)}"
    ep_dir = episode_dir(episode_id)
    raw_dir = ep_dir / "raw"
    raw_dir.mkdir(parents=True, exist_ok=False)
    (ep_dir / "analysis").mkdir(parents=True, exist_ok=True)

    safe_name = Path(source_filename).name
    (raw_dir / safe_name).write_bytes(source_bytes)

    state = {
        "episode_id": episode_id,
        "title": title,
        "article_url": article_url,
        "culture": culture,
        "source_file": f"raw/{safe_name}",
        "created_at": datetime.now().isoformat(timespec="seconds"),
    }
    episode_state_path(episode_id).write_text(
        json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return episode_id


def read_episode(episode_id: str) -> dict:
    path = episode_state_path(episode_id)
    if not path.exists():
        raise FileNotFoundError(f"Odcinek Rolki nie istnieje: {episode_id}")
    return json.loads(path.read_text(encoding="utf-8"))


def set_episode_tts_voice(episode_id: str, wav: str | None) -> dict:
    state = read_episode(episode_id)
    wav = (wav or "").strip()
    if wav:
        state["tts_voice_wav"] = wav
    else:
        state.pop("tts_voice_wav", None)
    episode_state_path(episode_id).write_text(
        json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return state


def set_episode_video_resolution(episode_id: str, width: int | None, height: int | None) -> dict:
    state = read_episode(episode_id)
    if width and height:
        state["video_width"] = int(width)
        state["video_height"] = int(height)
    else:
        state.pop("video_width", None)
        state.pop("video_height", None)
    episode_state_path(episode_id).write_text(
        json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return state


def set_episode_upscale(episode_id: str, upscale: bool | None,
                        seedvr2: bool | None) -> dict:
    state = read_episode(episode_id)
    if upscale is None:
        state.pop("upscale", None)
    else:
        state["upscale"] = bool(upscale)
    if seedvr2 is None:
        state.pop("seedvr2", None)
    else:
        state["seedvr2"] = bool(seedvr2)
    episode_state_path(episode_id).write_text(
        json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return state


def set_episode_model(episode_id: str, provider: str | None,
                      model: str | None) -> dict:
    state = read_episode(episode_id)
    for key, value in (("gen_provider", provider), ("gen_model", model)):
        if value:
            state[key] = str(value)
        else:
            state.pop(key, None)
    episode_state_path(episode_id).write_text(
        json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return state


def set_episode_subtitles(episode_id: str, settings: dict) -> dict:
    state = read_episode(episode_id)
    cleaned = {k: v for k, v in (settings or {}).items() if v not in (None, "")}
    if cleaned:
        state["subtitles"] = cleaned
    else:
        state.pop("subtitles", None)
    episode_state_path(episode_id).write_text(
        json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return state


_TYPOGRAPHIC_MAP = {
    "\u2018": "'", "\u2019": "'",
    "\u201c": '"', "\u201d": '"',
    "\u2026": "...",
    "\u00a0": " ", "\u202f": " ",
    "\u2032": "'", "\u2033": '"',
    "\u2212": "-",
}


def sanitize_text(text: str) -> str:
    if not text:
        return text
    out = str(text)
    for src, dst in _TYPOGRAPHIC_MAP.items():
        out = out.replace(src, dst)
    out = re.sub(r"\s*[\u2014\u2013]\s*", ", ", out)
    out = re.sub(r",\s*,", ",", out)
    out = re.sub(r",\s*([.!?])", r"\1", out)
    out = re.sub(r"[ \t]{2,}", " ", out)
    return out.strip()


def sanitize_candidate_texts(candidate: dict) -> bool:
    changed = False

    def fix(container: dict, key: str) -> None:
        nonlocal changed
        value = container.get(key)
        if isinstance(value, str):
            clean = sanitize_text(value)
            if clean != value:
                container[key] = clean
                changed = True

    for hook in candidate.get("hook_variants") or []:
        if isinstance(hook, dict):
            fix(hook, "card")
            fix(hook, "spoken")
    cta = candidate.get("cta")
    if isinstance(cta, dict):
        fix(cta, "spoken")
        fix(cta, "card")
    for scene in candidate.get("scenes") or []:
        if isinstance(scene, dict):
            fix(scene, "narration_text_en")
    return changed


def build_card_scene(kind: str, candidate: dict) -> dict:
    if kind == "intro":
        hooks = candidate.get("hook_variants") or []
        idx = candidate.get("selected_hook_index")
        hook = (hooks[idx] if isinstance(idx, int) and 0 <= idx < len(hooks)
                else (hooks[0] if hooks else {}))
        return {
            "id": "intro",
            "beat": "hook",
            "narration_text_en": str(hook.get("spoken", "")).strip(),
            "scene_intent": "intro",
            "visual_seed": str((candidate.get("intro") or {}).get("visual_seed", "")).strip(),
        }
    cta = candidate.get("cta") or {}
    return {
        "id": "cta",
        "beat": "call to action",
        "narration_text_en": str(cta.get("spoken", "")).strip(),
        "scene_intent": "cta",
        "visual_seed": str(cta.get("visual_seed", "")).strip(),
    }


def ensure_card_scenes(candidate: dict) -> bool:
    have = {s.get("scene_intent"): s for s in candidate.get("scenes", [])}
    changed = False

    if "intro" not in have:
        candidate["scenes"] = [build_card_scene("intro", candidate)] + candidate.get("scenes", [])
        changed = True
    if "cta" not in have:
        candidate.setdefault("scenes", []).append(build_card_scene("cta", candidate))
        changed = True

    for kind in ("intro", "cta"):
        scene = have.get(kind)
        if scene is None:
            continue
        fresh = build_card_scene(kind, candidate)
        for key in ("visual_seed", "narration_text_en"):
            if not str(scene.get(key, "")).strip() and str(fresh.get(key, "")).strip():
                scene[key] = fresh[key]
                changed = True
    return changed


def read_candidates(episode_id: str) -> dict:
    path = candidates_path(episode_id)
    if not path.exists():
        raise FileNotFoundError(
            f"Brak candidates.json dla {episode_id} — uruchom najpierw R1."
        )
    data = json.loads(path.read_text(encoding="utf-8"))
    changed = False
    for candidate in data.get("candidates", []):
        if ensure_card_scenes(candidate):
            changed = True
        if sanitize_candidate_texts(candidate):
            changed = True
    if changed:
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return data


def update_candidate(
    episode_id: str,
    candidate_id: str,
    hook_index: int | None = None,
    production_status: str | None = None,
) -> dict:
    data = read_candidates(episode_id)
    target = None
    for cand in data.get("candidates", []):
        if cand.get("id") == candidate_id:
            target = cand
            break
    if target is None:
        raise ValueError(f"Nieznany kandydat: {candidate_id!r}")

    if hook_index is not None:
        variants = target.get("hook_variants", [])
        if not (0 <= hook_index < len(variants)):
            raise ValueError(
                f"hook_index {hook_index} poza zakresem 0..{len(variants) - 1}."
            )
        target["selected_hook_index"] = hook_index

    if hook_index is not None:
        for scene in target.get("scenes", []):
            if scene.get("scene_intent") != "intro":
                continue
            variant = target["hook_variants"][hook_index]
            scene["narration_text_en"] = str(variant.get("spoken", "")).strip()
            scene.pop("duration_s", None)
            ep_dir = episode_dir(episode_id)
            stale = [ep_dir / scene_audio_rel(candidate_id, scene["id"]),
                     ep_dir / scene_segment_rel(candidate_id, scene["id"]),
                     ep_dir / final_video_rel(candidate_id)]
            stale += [ep_dir / clip_video_rel(candidate_id, c["id"])
                      for c in scene.get("clips", []) or []]
            for path in stale:
                path.unlink(missing_ok=True)

    if production_status is not None:
        allowed = ("candidate", "approved", "rejected")
        if production_status not in allowed:
            raise ValueError(f"production_status musi być jednym z {allowed}.")
        target["production_status"] = production_status

    candidates_path(episode_id).write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return data