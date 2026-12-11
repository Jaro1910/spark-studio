from __future__ import annotations

import argparse
import copy
import hashlib
import json
import random
import shutil
from pathlib import Path
import sys

from src.common import llm_client
from src.common.config import load_config
from src.common.errors import PipelineStopError, hard_stop
from src.reels.r5_motion import zwolnij_ollame
from src.reklamy import memory, own_image, store
from src.reklamy.k3_understand import PIPELINE, production_settings
from src.reklamy.k6_cast import QWEN_PROMPT_RULE, _qwen, chosen_script, size
from src.reklamy.llm_json import _parse, ask_json

PHASE = "K8"

PLAN_SYSTEM = PIPELINE + (
    "\n\nYour stage: keyframes. For every generated scene write the prompt of its FIRST FRAME for Qwen-Image "
    "(the frame is then animated by WAN 2.2: i2v scenes by motion, s2v scenes by the character's voice). Rules:\n"
    + QWEN_PROMPT_RULE +
    "- One moment, one composition, vertical frame; describe subject, action pose, setting, light, colors, "
    "camera distance and angle. Keep the whole ad visually consistent (same world, light and look).\n"
    "- s2v: the speaking character faces the camera, face clearly visible, mouth closed and relaxed, "
    "head and shoulders or waist-up.\n"
    "- The product may appear, but never invent product features that the facts do not state. Whenever the "
    "product is visible, use a product photo as the reference and describe the product in its original colours "
    "(keep the original colours of the product).\n"
    "- Exactly ONE reference image (or none) per frame — choose from the REFERENCES list. With a reference "
    "the prompt is an EDIT instruction for that image: keep the person's face/identity or the product's exact "
    "look and put it into the new scene. Choose 'none' when no reference helps.\n"
    "- Decide how many candidate images to generate for each frame (harder frames need more).\n"
    "Prompts in English. Respond with a JSON object only."
)

PLAN_PROMPT = """PRODUCTION SETTINGS:
{settings}

CHARACTERS:
{characters}

REFERENCES (id — what it is):
{references}

SCENES THAT NEED A FIRST FRAME:
{scenes}

Return JSON:
{{"frames": [{{"scene": "<scene id>", "reference": "<reference id or none>", "why": "<why this reference>",
  "prompt": "<image prompt or edit instruction>", "candidates": 3}}]}}"""

MOTION_I2V = (
    "You write motion prompts for an image-to-video model (WAN 2.2 I2V). The attached image is the first "
    "frame; preserve its subject, identity, composition and look. Describe ONE continuous take covering the "
    "whole scene length: the visible action from the scene, natural secondary motion (fabric, hair, smoke, "
    "water, leaves, light) and one smooth, readable camera move. Only elements visible or strongly implied by "
    "the image. No cuts, no new objects, no text. Affirmative descriptions, physically coherent, moderate "
    "speed. 60-150 English words. Respond with JSON only: {\"motion\": \"...\"}"
)

MOTION_S2V = (
    "You write scene-description prompts for an audio-driven video model (WAN 2.2 S2V). The model animates the "
    "mouth from the audio — never mention the mouth, lips, jaw, speaking or any words. The attached image is "
    "the keyframe; preserve identity, clothing, pose and location. Describe a natural, living performance of "
    "everything except the mouth (breathing, blinks, small head and shoulder movement, hands resting, no big "
    "gestures) plus gentle environmental motion visible in the image and one smooth camera move. One "
    "continuous take. 60-150 English words. Respond with JSON only: {\"motion\": \"...\"}"
)

MOTION_PROMPT = """SCENE {id} ({kind}), length about {length:.1f} s
What happens: {action}
What is seen: {visual}
Tone of the voice: {tone}
Write the motion prompt for this scene."""


def frame_scenes(script: dict) -> list[dict]:
    return [sc for sc in script["scenes"] if sc["kind"] in ("i2v", "s2v")]


def _sig(sc: dict) -> str:
    raw = json.dumps([sc["kind"], sc.get("visual"), sc.get("action"), sc.get("characters"), sc.get("speaker")],
                     ensure_ascii=False)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def references(episode_id: str) -> dict:
    out: dict = {}
    cast = store.read_cast(episode_id)
    script = chosen_script(episode_id)
    for c in script["characters"]:
        chosen = ((cast["characters"].get(c["id"]) or {}).get("chosen"))
        if chosen:
            out[f"portrait:{c['id']}"] = {"label": f"portret {c['id']} — {c.get('name') or ''}", "file": chosen}
    for i, p in enumerate([p for p in store.read_form(episode_id)["product_photos"] if p.get("use")], 1):
        out[f"product:{i}"] = {"label": f"zdjęcie produktu {i} — {p['name']}", "file": p["file"]}
    return out


def _entry(data: dict, sid: str) -> dict:
    return data["scenes"].setdefault(sid, {"reference": None, "why": "", "prompt": "", "count": 3, "candidates": [],
                                           "chosen": None, "approved": False, "motion": None, "sig": None})


def sync(episode_id: str, data: dict) -> dict:
    script = chosen_script(episode_id)
    ids = {sc["id"] for sc in frame_scenes(script)}
    data["scenes"] = {k: v for k, v in data["scenes"].items() if k in ids}
    for sc in frame_scenes(script):
        _entry(data, sc["id"])
    return data


def _audio_len(episode_id: str, sid: str) -> float:
    a = ((store.read_audio(episode_id)["scenes"].get(sid) or {}).get("audio") or {})
    return float(a.get("duration_s") or 0)


def view(episode_id: str) -> dict:
    data = sync(episode_id, store.read_frames(episode_id))
    script = chosen_script(episode_id)
    refs = references(episode_id)
    audio = store.read_audio(episode_id)["scenes"]
    names = {c["id"]: c.get("name") or c["id"] for c in script["characters"]}
    scenes, problems = [], []
    for sc in frame_scenes(script):
        e = data["scenes"][sc["id"]]
        issues = []
        if e["sig"] and e["sig"] != _sig(sc):
            issues.append({"level": "warning", "text": "scena zmieniła się w scenariuszu po wygenerowaniu klatek"})
        if e["reference"] and e["reference"] != "none" and e["reference"] not in refs:
            issues.append({"level": "error", "text": f"referencja {e['reference']} już nie istnieje — wybierz inną"})
        if not e["chosen"] or not e["approved"]:
            issues.append({"level": "error", "text": "brak zatwierdzonej klatki"})
        elif not (e.get("motion") or {}).get("prompt"):
            issues.append({"level": "error", "text": "brak opisu ruchu dla WAN"})
        elif (e["motion"] or {}).get("frame") != e["chosen"]:
            issues.append({"level": "error", "text": "opis ruchu dotyczy innej klatki — opisz ponownie"})
        problems += [{"level": i["level"], "text": f"{sc['id']}: {i['text']}"} for i in issues]
        scenes.append({"id": sc["id"], "kind": sc["kind"], "visual": sc.get("visual", ""), "action": sc.get("action", ""),
                       "characters": [names.get(x, x) for x in sc.get("characters") or []],
                       "speaker": names.get(sc.get("speaker"), sc.get("speaker")) if sc["kind"] == "s2v" else "",
                       "narration": sc.get("narration") if sc["kind"] == "i2v" else sc.get("speech"),
                       "tone": (audio.get(sc["id"]) or {}).get("tone"), "length_s": max(float(sc.get("duration_s") or 0),
                                                                                      _audio_len(episode_id, sc["id"])),
                       **{k: e[k] for k in ("reference", "why", "prompt", "count", "candidates", "chosen", "approved", "motion")},
                       "issues": issues})
    w, h = size()
    return {"script": {"id": script["id"], "title": script["title"]}, "scenes": scenes,
            "references": refs, "size": [w, h], "problems": problems}


def check_ready(episode_id: str) -> None:
    errors = [p["text"] for p in view(episode_id)["problems"] if p["level"] == "error"]
    if errors:
        raise ValueError("do poprawy: " + "; ".join(errors))


def _save(episode_id: str, data: dict) -> dict:
    store.write_frames(episode_id, data)
    store.clear_approvals_from(episode_id, "k8")
    return view(episode_id)


def set_scene(episode_id: str, sid: str, reference: str | None, prompt: str | None, count: int | None) -> dict:
    data = sync(episode_id, store.read_frames(episode_id))
    if sid not in data["scenes"]:
        raise ValueError(f"scena bez klatki: {sid}")
    e = data["scenes"][sid]
    if reference is not None:
        if reference not in ("none", "") and reference not in references(episode_id):
            raise ValueError(f"nieznana referencja: {reference}")
        e["reference"] = reference or "none"
    if prompt is not None:
        e["prompt"] = prompt.strip()
    if count is not None:
        if int(count) < 1:
            raise ValueError("liczba kandydatów: co najmniej 1")
        e["count"] = int(count)
    return _save(episode_id, data)


def choose(episode_id: str, sid: str, file: str | None) -> dict:
    data = sync(episode_id, store.read_frames(episode_id))
    e = data["scenes"][sid]
    if file and file not in [c["file"] for c in e["candidates"]]:
        raise FileNotFoundError(file)
    e["chosen"], e["approved"] = file or None, False
    if file:
        c = next(c for c in e["candidates"] if c["file"] == file)
        memory.log(episode_id, "k8", f"{sid}: wybrałeś klatkę — " + (f"Twoje zdjęcie „{c.get('name')}”"
                   if c.get("source") == "own" else f"Qwen ({c.get('source')}, prompt: {c.get('prompt', '')[:200]})"), "choice")
    return _save(episode_id, data)


def approve(episode_id: str, sid: str, approved: bool) -> dict:
    data = sync(episode_id, store.read_frames(episode_id))
    e = data["scenes"][sid]
    if approved and not e["chosen"]:
        raise ValueError("najpierw wybierz kandydata")
    e["approved"] = bool(approved)
    return _save(episode_id, data)


def set_motion(episode_id: str, sid: str, prompt: str) -> dict:
    data = sync(episode_id, store.read_frames(episode_id))
    e = data["scenes"][sid]
    if not e["chosen"]:
        raise ValueError("najpierw wybierz klatkę")
    e["motion"] = {**(e.get("motion") or {}), "prompt": prompt.strip(), "frame": e["chosen"], "edited_at": store.now()}
    return _save(episode_id, data)


def delete_candidate(episode_id: str, sid: str, file: str) -> dict:
    data = sync(episode_id, store.read_frames(episode_id))
    e = data["scenes"][sid]
    if file not in [c["file"] for c in e["candidates"]]:
        raise FileNotFoundError(file)
    gone = next(c for c in e["candidates"] if c["file"] == file)
    e["candidates"] = [c for c in e["candidates"] if c["file"] != file]
    (store.episode_dir(episode_id) / file).unlink(missing_ok=True)
    if gone.get("original"):
        (store.episode_dir(episode_id) / gone["original"]).unlink(missing_ok=True)
    if e["chosen"] == file:
        e["chosen"], e["approved"] = None, False
    return _save(episode_id, data)


def _crop_own(episode_id: str, original: str, sid: str, x: float, y: float) -> str:
    return own_image.crop(episode_id, original, f"frames/{sid}", x, y, size())


def add_own_frame(episode_id: str, sid: str, name: str, fileobj) -> dict:
    data = sync(episode_id, store.read_frames(episode_id))
    if sid not in data["scenes"]:
        raise ValueError(f"scena {sid} nie ma klatki do wygenerowania (to np. Twój fragment wideo)")
    rel_orig = own_image.save_upload(episode_id, f"frames/{sid}", name, fileobj)
    rel = _crop_own(episode_id, rel_orig, sid, 0.0, 0.0)
    memory.log(episode_id, "k8", f"{sid}: dodałeś własne zdjęcie „{Path(name).name}” jako kandydata klatki", "edit")
    data = sync(episode_id, store.read_frames(episode_id))
    _entry(data, sid)["candidates"].append({"source": "own", "name": Path(name).name, "original": rel_orig,
                                            "x": 0.0, "y": 0.0, "file": rel, "seed": None, "created_at": store.now()})
    return _save(episode_id, data)


def recrop_own(episode_id: str, sid: str, file: str, x: float, y: float) -> dict:
    data = sync(episode_id, store.read_frames(episode_id))
    e = data["scenes"][sid]
    c = next((c for c in e["candidates"] if c["file"] == file), None)
    if not c or c.get("source") != "own":
        raise FileNotFoundError(file)
    rel = _crop_own(episode_id, c["original"], sid, float(x), float(y))
    (store.episode_dir(episode_id) / file).unlink(missing_ok=True)
    c.update({"file": rel, "x": float(x), "y": float(y)})
    if e["chosen"] == file:
        e["chosen"], e["approved"] = rel, False
    return _save(episode_id, data)


def _key(episode_id: str, slot: str, section: str) -> str:
    model = store.read_episode(episode_id)["models"].get(slot)
    if not model:
        hard_stop(PHASE, f"model {slot.upper()}", None,
                  "wybierz model LLM" if slot == "llm" else "wybierz model wizyjny (VLM) w karcie 2 albo 8")
    cfg = load_config()
    runtime = copy.deepcopy(cfg[section])
    runtime["model"] = model
    name = f"_reklamy_{slot}_runtime"
    cfg[name] = runtime
    return name


def plan(episode_id: str, data: dict, ids: list[str], log) -> None:
    script = chosen_script(episode_id)
    refs = references(episode_id)
    by = {sc["id"]: sc for sc in frame_scenes(script)}
    chars = "\n".join(f"- {c['id']}: {c.get('name')} — {c.get('role')}. Look: {c.get('description')}"
                      for c in script["characters"]) or "(none)"
    lines = []
    for sid in ids:
        sc = by[sid]
        who = f" speaker {sc.get('speaker')}" if sc["kind"] == "s2v" else ""
        lines.append(f"- {sid} ({sc['kind']}{who}; characters: {', '.join(sc.get('characters') or []) or '-'}): "
                     f"SEEN: {sc.get('visual')} | ACTION: {sc.get('action')}")
    prompt = PLAN_PROMPT.format(settings=production_settings(episode_id), characters=chars,
                                references="\n".join(f"{k} — {v['label']}" for k, v in refs.items()) + "\nnone — no reference",
                                scenes="\n".join(lines))
    key = _key(episode_id, "llm", "reklamy_llm")
    log(f"LLM {load_config()[key]['model']}: prompty klatek dla {', '.join(ids)}")
    out = ask_json(PHASE, key, PLAN_SYSTEM, prompt, store.episode_dir(episode_id) / "frames", "plan",
                   episode_id=episode_id)
    got = {str(f.get("scene")): f for f in out.get("frames") or [] if isinstance(f, dict)}
    for sid in ids:
        f = got.get(sid)
        if not f or not str(f.get("prompt") or "").strip():
            hard_stop(PHASE, "plan klatki", sid, "model nie zwrócił promptu dla tej sceny")
        e = _entry(data, sid)
        ref = str(f.get("reference") or "none").strip()
        if ref != "none" and ref not in refs:
            log(f"  {sid}: model podał referencję spoza listy „{ref}” — ustawiam „bez”, zmień w karcie")
            ref = "none"
        try:
            count = max(1, int(f.get("candidates") or 1))
        except (TypeError, ValueError):
            count = 1
        e.update({"reference": ref, "why": str(f.get("why") or "").strip(), "prompt": str(f["prompt"]).strip(),
                  "count": count, "sig": _sig(by[sid])})
        log(f"  {sid}: ref {ref}, kandydatów {count} — {e['prompt'][:140]}")


def _store_candidate(episode_id: str, sid: str, res: dict, item: dict, log) -> None:
    d = store.episode_dir(episode_id) / "frames" / sid
    d.mkdir(parents=True, exist_ok=True)
    dest = d / f"{store.now().replace(':', '')}_{res.get('seed')}.png"
    shutil.copyfile(res["path"], dest)
    rel = str(dest.relative_to(store.episode_dir(episode_id))).replace("\\", "/")
    fresh = sync(episode_id, store.read_frames(episode_id))
    _entry(fresh, sid)["candidates"].append({**item, "file": rel, "seed": res.get("seed"), "seconds": res.get("seconds"),
                                            "created_at": store.now()})
    store.write_frames(episode_id, fresh)
    log(f"  -> {rel} ({res.get('seconds')} s)")


def with_product_rule(prompt: str, reference: str | None) -> str:
    rule = str((load_config().get("reklamy_cast") or {}).get("product_keep") or "").strip()
    if not rule or not str(reference or "").startswith("product:") or rule in prompt:
        return prompt
    return f"{prompt.rstrip().rstrip('.')}. {rule}"


def generate(episode_id: str, data: dict, ids: list[str], log) -> None:
    refs = references(episode_id)
    by = {sc["id"]: sc for sc in frame_scenes(chosen_script(episode_id))}
    w, h = size()
    neg = (load_config().get("reklamy_cast") or {}).get("negative_prompt") or None
    qwen = _qwen()
    zwolnij_ollame(load_config()["reklamy_llm"]["base_url"], tag=f"[{PHASE}]")
    for sid in ids:
        e = data["scenes"][sid]
        if not e["prompt"]:
            hard_stop(PHASE, "prompt klatki", sid, "brak promptu — „Zaplanuj klatki” albo wpisz go")
        ref = e["reference"] or "none"
        if ref != "none" and ref not in refs:
            hard_stop(PHASE, "referencja", sid, f"{ref} nie istnieje — wybierz inną")
        src = store.episode_dir(episode_id) / refs[ref]["file"] if ref != "none" else None
        prompt = with_product_rule(e["prompt"], ref)
        for n in range(int(e["count"])):
            seed = random.randint(0, 2**31 - 1)
            log(f"Qwen {sid} {n + 1}/{e['count']} ({'edycja ' + ref if src else 'generacja'}), seed {seed}")
            try:
                res = (qwen.edit(str(src), prompt, width=w, height=h, seed=seed, negative_prompt=neg) if src
                       else qwen.generate(prompt, width=w, height=h, seed=seed, negative_prompt=neg))
            except qwen.QwenError as exc:
                hard_stop(PHASE, "Qwen-Image 2.1", sid, str(exc))
            _store_candidate(episode_id, sid, res, {"source": "edit" if src else "generate", "reference": ref,
                                                    "prompt": prompt}, log)
        fresh = store.read_frames(episode_id)
        _entry(fresh, sid)["sig"] = _sig(by[sid])
        store.write_frames(episode_id, fresh)


def edit_frame(episode_id: str, data: dict, sid: str, file: str, instruction: str, log) -> None:
    e = data["scenes"].get(sid)
    if not e or file not in [c["file"] for c in e["candidates"]]:
        hard_stop(PHASE, "klatka do edycji", f"{sid}:{file}", "nie ma takiej klatki")
    if not instruction.strip():
        hard_stop(PHASE, "instrukcja edycji", sid, "pusta instrukcja")
    w, h = size()
    qwen = _qwen()
    zwolnij_ollame(load_config()["reklamy_llm"]["base_url"], tag=f"[{PHASE}]")
    seed = random.randint(0, 2**31 - 1)
    memory.log(episode_id, "k8", f"{sid}: wysłałeś klatkę do edycji Qwen — „{instruction.strip()}”", "request")
    instruction = with_product_rule(instruction, e.get("reference"))
    log(f"Qwen edycja {sid} ({file}), seed {seed}: {instruction[:140]}")
    try:
        res = qwen.edit(str(store.episode_dir(episode_id) / file), instruction, width=w, height=h, seed=seed,
                        negative_prompt=(load_config().get("reklamy_cast") or {}).get("negative_prompt") or None)
    except qwen.QwenError as exc:
        hard_stop(PHASE, "Qwen-Image 2.1", sid, str(exc))
    _store_candidate(episode_id, sid, res, {"source": "edit_of", "of": file, "prompt": instruction}, log)


def describe_motion(episode_id: str, data: dict, ids: list[str], log) -> None:
    script = chosen_script(episode_id)
    by = {sc["id"]: sc for sc in frame_scenes(script)}
    audio = store.read_audio(episode_id)["scenes"]
    key = _key(episode_id, "vlm", "reklamy_vlm")
    for sid in ids:
        e, sc = data["scenes"][sid], by[sid]
        if not e["chosen"] or not e["approved"]:
            hard_stop(PHASE, "klatka", sid, "najpierw zatwierdź klatkę")
        length = max(float(sc.get("duration_s") or 0), _audio_len(episode_id, sid))
        prompt = MOTION_PROMPT.format(id=sid, kind=sc["kind"], length=length, action=sc.get("action") or "-",
                                      visual=sc.get("visual") or "-", tone=(audio.get(sid) or {}).get("tone") or "-")
        system = MOTION_S2V if sc["kind"] == "s2v" else MOTION_I2V
        prompt = memory.block(episode_id, PHASE, log_fn=log, rag=False) + prompt
        log(f"VLM {load_config()[key]['model']}: opis ruchu {sid} ({sc['kind']}, {length:.1f} s)")
        motion = ""
        for attempt in (1, 2):
            try:
                raw = llm_client.generate_vision(prompt=prompt, image_paths=[str(store.episode_dir(episode_id) / e["chosen"])],
                                                 system=system, json_mode=False, config_key=key)
            except PipelineStopError as exc:
                if "image input is not supported" in str(exc) or "mmproj" in str(exc):
                    hard_stop(PHASE, "model VLM", load_config()[key]["model"], "ten model nie przyjmuje obrazów — wybierz model wizyjny")
                raise
            (store.episode_dir(episode_id) / "frames" / f"ruch_{sid}_{attempt}.txt").write_text(
                f"{system}\n\n=== PROMPT ===\n{prompt}\n\n=== ODPOWIEDZ ===\n{raw}", encoding="utf-8")
            try:
                motion = str(_parse(raw).get("motion") or "").strip()
            except (ValueError, json.JSONDecodeError):
                motion = ""
            if motion:
                break
            prompt += "\n\nYOUR PREVIOUS ANSWER WAS NOT VALID JSON WITH A 'motion' FIELD. Answer with the JSON object only."
        if not motion:
            hard_stop(PHASE, "opis ruchu", sid, "VLM dwa razy nie zwrócił opisu — zobacz frames/ruch_*.txt")
        e["motion"] = {"prompt": motion, "frame": e["chosen"], "model": load_config()[key]["model"], "at": store.now()}
        fresh = sync(episode_id, store.read_frames(episode_id))
        if fresh["scenes"][sid]["chosen"] == e["chosen"]:
            fresh["scenes"][sid]["motion"] = e["motion"]
            store.write_frames(episode_id, fresh)
        log(f"  {sid}: {motion[:160]}")


def run(episode_id: str) -> int:
    ep = store.read_episode(episode_id)
    if not ep["approvals"].get("k7"):
        hard_stop(PHASE, "karta 7", None, "najpierw zatwierdź kartę 7 (Audio)")
    data = sync(episode_id, store.read_frames(episode_id))
    req = data.get("request") or {}
    mode = req.get("mode")
    if mode not in ("plan", "frames", "edit", "motion"):
        hard_stop(PHASE, "zlecenie", mode, "brak zlecenia — uruchom z karty 8")
    data["request"] = None
    store.write_frames(episode_id, data)
    log = lambda msg: print(msg, flush=True)
    all_ids = list(data["scenes"])
    ids = [s for s in (req.get("scenes") or all_ids) if s in data["scenes"]]
    if mode == "plan":
        plan(episode_id, data, ids, log)
        store.write_frames(episode_id, data)
    elif mode == "frames":
        if req.get("only_missing"):
            ids = [s for s in ids if not data["scenes"][s]["candidates"]]
        no_prompt = [s for s in ids if not data["scenes"][s]["prompt"]]
        if no_prompt:
            plan(episode_id, data, no_prompt, log)
            store.write_frames(episode_id, data)
        if ids:
            generate(episode_id, data, ids, log)
        else:
            log("każda scena ma już kandydatów")
    elif mode == "edit":
        edit_frame(episode_id, data, req.get("scene"), req.get("file") or "", str(req.get("instruction") or ""), log)
    else:
        if req.get("only_missing"):
            ids = [s for s in ids if data["scenes"][s]["approved"]
                   and ((data["scenes"][s].get("motion") or {}).get("frame") != data["scenes"][s]["chosen"])]
        if ids:
            describe_motion(episode_id, data, ids, log)
        else:
            log("zatwierdzone klatki mają aktualne opisy ruchu")
    store.clear_approvals_from(episode_id, "k8")
    log(f"[{PHASE}] OK")
    return 0


def main() -> None:
    ap = argparse.ArgumentParser(description="Reklamy — karta 8: Klatki")
    ap.add_argument("episode_id")
    args = ap.parse_args()
    try:
        sys.exit(run(args.episode_id))
    except PipelineStopError as exc:
        print(str(exc), flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
