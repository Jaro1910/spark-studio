from __future__ import annotations

import argparse
import hashlib
import random
import shutil
import sys
from datetime import datetime
from pathlib import Path

from src.common import backends
from src.common.config import load_config
from src.common.errors import PipelineStopError, hard_stop
from src.reklamy import common
from src.reklamy.episodes import episode_dir, read_artifact, read_form, resolve_input, write_artifact

PHASE = "K6"


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _cfg() -> dict:
    return load_config().get("ads_frames") or {}


def _qwen():
    if backends.is_api("image"):
        from src.common import api_image
        return api_image
    qdir = Path(load_config()["paths"].get("qwen_service_dir") or "")
    if not (qdir / "qwen_client.py").is_file():
        hard_stop(PHASE, "paths.qwen_service_dir", str(qdir), "brak qwen_client.py w katalogu usługi Qwen")
    if str(qdir) not in sys.path:
        sys.path.insert(0, str(qdir))
    import qwen_client
    return qwen_client


def frame_size(fmt: str) -> tuple[int, int]:
    sizes = _cfg().get("sizes") or {}
    w, h = sizes.get(fmt) or {"9:16": [992, 1760], "1:1": [1216, 1216], "16:9": [1760, 992]}[fmt]
    return int(w), int(h)


def shot_signature(shot: dict, presenter_file: str) -> str:
    key = "|".join([shot.get("type", ""), shot.get("start_frame", ""), shot.get("product_photo", ""),
                    shot.get("camera", ""), presenter_file if shot.get("type") == "s2v" else ""])
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]


_detector = None


def face_check(path: Path) -> dict:
    global _detector
    import cv2
    cfg = _cfg()
    if _detector is None:
        import torch
        from facexlib.detection import init_detection_model
        device = "cuda" if torch.cuda.is_available() else "cpu"
        _detector = init_detection_model("retinaface_resnet50", half=False, device=device)
    img = cv2.imread(str(path))
    if img is None:
        return {"pass": False, "reason": "nie da się wczytać klatki", "faces": 0}
    import torch
    with torch.no_grad():
        dets = _detector.detect_faces(img, 0.8)
    faces = len(dets)
    if faces != 1:
        return {"pass": False, "faces": faces,
                "reason": "brak twarzy" if faces == 0 else f"{faces} twarze w kadrze (ma być jedna)"}
    x1, y1, x2, y2, _score, *lm = dets[0]
    height_ratio = (y2 - y1) / img.shape[0]
    (lx, ly), (rx, ry), (nx, ny) = (lm[0], lm[1]), (lm[2], lm[3]), (lm[4], lm[5])
    eye_dist = max(abs(rx - lx), 1.0)
    yaw = abs(nx - (lx + rx) / 2) / eye_dist
    min_h = float(cfg.get("s2v_min_face_height", 0.15))
    max_yaw = float(cfg.get("s2v_max_yaw", 0.35))
    reasons = []
    if height_ratio < min_h:
        reasons.append(f"twarz za mała ({height_ratio:.0%} wysokości kadru, min. {min_h:.0%})")
    if yaw > max_yaw:
        reasons.append(f"twarz odwrócona od kamery (odchylenie {yaw:.2f}, maks. {max_yaw})")
    return {"pass": not reasons, "faces": 1, "height_ratio": round(float(height_ratio), 3),
            "yaw": round(float(yaw), 3), "reason": "; ".join(reasons)}


TEMPLATE_KEYS = ("style_suffix", "negative_prompt", "presenter_prompt", "presenter_negative",
                 "s2v_prompt", "s2v_negative", "product_prompt", "scene_prompt")


def templates(frames: dict | None) -> dict:
    base = dict(_cfg().get("prompts") or {})
    for key, value in ((frames or {}).get("templates") or {}).items():
        if key in TEMPLATE_KEYS and str(value).strip():
            base[key] = str(value)
    return base


DEFAULT_PERSONA = "a friendly, trustworthy adult in their thirties"
DEFAULT_PRODUCT_FORM = "product"


def product_vars(brief: dict) -> dict:
    prof = common.profile(brief)
    return {"persona": prof["presenter_persona"] or DEFAULT_PERSONA,
            "product_form": prof["physical_form"] or DEFAULT_PRODUCT_FORM}


def _fill(template: str, scene: str, style: str, pvars: dict) -> str:
    out = template.replace("{scene}", scene).replace("{style}", style)
    for key, value in pvars.items():
        out = out.replace("{" + key + "}", value)
    return out.strip()


def render_shot(episode_id: str, board_id: str, shot: dict, form: dict, portrait: str | None,
                n: int, tpl: dict, pvars: dict, override: str = "") -> dict:
    qwen = _qwen()
    cfg = _cfg()
    width, height = frame_size(form["market"]["format"])
    style = tpl.get("style_suffix", "")
    seed = random.randint(0, 2**32 - 1)
    kw = dict(width=width, height=height, steps=int(cfg.get("steps", 25)), seed=seed,
              true_cfg_scale=float(cfg.get("true_cfg_scale", 4.0)))
    scene = f"{shot['start_frame']} Camera: {shot.get('camera') or 'static'}."
    if shot["type"] == "s2v":
        if not portrait:
            hard_stop(PHASE, "presenter", None, "ujęcie s2v wymaga portretu prezentera (K0 albo --portrait)")
        mode = "edit_presenter"
        prompt = override or _fill(tpl["s2v_prompt"], scene, style, pvars)
        res = qwen.edit(portrait, prompt, negative_prompt=_fill(tpl.get("s2v_negative") or " ", "", "", pvars) or " ",
                        **kw)
    elif shot.get("product_photo"):
        mode = "edit_product"
        photo = resolve_input(episode_id, shot["product_photo"])
        prompt = override or _fill(tpl["product_prompt"], scene, style, pvars)
        res = qwen.edit(str(photo), prompt, negative_prompt=_fill(tpl.get("negative_prompt") or " ", "", "", pvars)
                        or " ", **kw)
    else:
        mode = "generate"
        prompt = override or _fill(tpl["scene_prompt"], scene, style, pvars)
        res = qwen.generate(prompt, negative_prompt=_fill(tpl.get("negative_prompt") or " ", "", "", pvars) or " ",
                            **kw)

    dest = episode_dir(episode_id) / "frames" / board_id / f"{shot['id']}_c{n}.png"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(res["path"], dest)
    cand = {"file": f"{board_id}/{dest.name}", "seed": res["seed"], "mode": mode, "prompt": prompt,
            "prompt_source": "ujęcie (UI)" if override else "szablon",
            "width": res["width"], "height": res["height"], "seconds": res.get("seconds"),
            "model": "qwen-image-2.1", "created_at": _now()}
    if shot["type"] == "s2v":
        cand["face_check"] = face_check(dest)
    print(f"[{PHASE}] {board_id}:{shot['id']} [{mode}] -> {dest.name} ({res.get('seconds')} s)"
          + (f" | twarz: {'OK' if cand['face_check']['pass'] else cand['face_check']['reason']}"
             if "face_check" in cand else ""), flush=True)
    return cand


def ensure_portrait(episode_id: str, form: dict, frames: dict, force: bool, tpl: dict,
                    pvars: dict) -> str | None:
    mode = form["presenter"]["mode"]
    if mode == "none":
        return None
    if mode == "upload":
        rel = form["presenter"].get("portrait_file") or ""
        if not rel:
            hard_stop(PHASE, "presenter.portrait_file", None, "wybrano wgranego prezentera bez portretu (K0)")
        frames["presenter"] = {"source": "upload", "file": rel}
        return str(resolve_input(episode_id, rel))
    p = frames.get("presenter") or {}
    path = episode_dir(episode_id) / "frames" / "presenter.png"
    if p.get("source") == "generated" and path.exists() and not force:
        return str(path)
    cfg = _cfg()
    prompt = _fill(tpl["presenter_prompt"], "", tpl.get("style_suffix", ""), pvars)
    res = _qwen().generate(prompt, width=1024, height=1024, steps=int(cfg.get("steps", 25)),
                           negative_prompt=_fill(tpl.get("presenter_negative") or " ", "", "", pvars) or " ",
                           true_cfg_scale=float(cfg.get("true_cfg_scale", 4.0)))
    path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(res["path"], path)
    check = face_check(path)
    frames["presenter"] = {"source": "generated", "file": "presenter.png", "prompt": prompt,
                           "seed": res["seed"], "face_check": check, "created_at": _now()}
    print(f"[{PHASE}] portret prezentera: {path.name} | twarz: {'OK' if check['pass'] else check['reason']}",
          flush=True)
    return str(path)


def run(episode_id: str, only_shot: str | None = None, new_portrait: bool = False) -> dict:
    brief = common.require_ready(episode_id, PHASE)
    pvars = product_vars(brief)
    form = read_form(episode_id)
    boards = read_artifact(episode_id, "storyboard").get("storyboards") or []
    if not boards:
        hard_stop(PHASE, "storyboard.json", None, "brak storyboardów — uruchom K5")
    try:
        frames = read_artifact(episode_id, "frames")
    except FileNotFoundError:
        frames = {"boards": {}, "approved": {}}
    frames.setdefault("boards", {})
    frames.setdefault("approved", {})

    blocking = [(b["script_id"], i) for b in boards for i in b.get("issues") or [] if i["level"] == "error"]
    if blocking:
        hard_stop(PHASE, "storyboard.json", None,
                  "storyboard ma błędy — popraw w K5: " + "; ".join(f"{b}: {i['message']}" for b, i in blocking[:5]))

    from src.reels.r5_motion import zwolnij_ollame
    zwolnij_ollame(load_config().get("ads_llm", {}).get("base_url", "http://localhost:11434"), tag=f"[{PHASE}]")

    tpl = templates(frames)
    missing = [k for k in ("presenter_prompt", "s2v_prompt", "product_prompt", "scene_prompt") if not tpl.get(k)]
    if missing:
        hard_stop(PHASE, "ads_frames.prompts", missing, "brak szablonów promptów w configu")
    needs_presenter = any(s["type"] == "s2v" for b in boards for s in b.get("shots") or [])
    portrait = (ensure_portrait(episode_id, form, frames, new_portrait, tpl, pvars)
                if needs_presenter or new_portrait else None)
    pres = frames.get("presenter") or {}
    presenter_file = f"{pres.get('file', '')}#{pres.get('seed', '')}"

    target = tuple(only_shot.split(":", 1)) if only_shot else None
    done = 0
    for board in boards:
        bid = board["script_id"]
        bframes = frames["boards"].setdefault(bid, {})
        for shot in board.get("shots") or []:
            if shot["type"] not in ("i2v", "s2v"):
                continue
            if target and (bid, shot["id"]) != target:
                continue
            entry = bframes.setdefault(shot["id"], {"candidates": [], "selected": None})
            sig = shot_signature(shot, presenter_file)
            stale = entry.get("signature") not in (None, sig)
            if stale:
                print(f"[{PHASE}] {bid}:{shot['id']} opis ujęcia się zmienił — nowe klatki", flush=True)
                entry.update({"candidates": [], "selected": None})
                frames["approved"][bid] = False
            if entry["candidates"] and not target:
                continue
            count = 1 if target else int(_cfg().get("candidates_per_shot", 1))
            for _ in range(count):
                n = len(entry["candidates"]) + 1
                entry["candidates"].append(render_shot(episode_id, bid, shot, form, portrait, n, tpl, pvars,
                                                       entry.get("prompt_override") or ""))
                done += 1
            entry["signature"] = sig
            if entry["selected"] is None or target:
                entry["selected"] = len(entry["candidates"]) - 1
            if target:
                frames["approved"][bid] = False
            write_artifact(episode_id, "frames", frames)

    frames["generated_at"] = _now()
    write_artifact(episode_id, "frames", frames)
    if target and not done:
        hard_stop(PHASE, "--shot", only_shot, "nie znaleziono ujęcia wideo o takim id")
    print(f"[{PHASE}] OK — nowych klatek: {done}. Przejrzyj, wybierz i zatwierdź w UI, zanim ruszy K8.",
          flush=True)
    return frames


def main() -> None:
    parser = argparse.ArgumentParser(description="K6 — klatki startowe (tryb Reklamy)")
    parser.add_argument("episode_id")
    parser.add_argument("--shot", default=None, help="<script_id>:<shot_id> — nowy kandydat jednego ujęcia")
    parser.add_argument("--portrait", action="store_true", help="wygeneruj nowy portret prezentera")
    args = parser.parse_args()
    try:
        run(args.episode_id, args.shot, args.portrait)
    except PipelineStopError as exc:
        print(exc, flush=True)
        sys.exit(1)
    except FileNotFoundError as exc:
        print(f"[HARD-STOP @ {PHASE}] {exc}", flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
