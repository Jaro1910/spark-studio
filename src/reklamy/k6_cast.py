from __future__ import annotations

import argparse
import copy
import importlib
import random
import shutil
import sys
from pathlib import Path

from src.common import backends
from src.common.config import load_config
from src.common.errors import PipelineStopError, hard_stop
from src.reels.r5_motion import zwolnij_ollame
from src.reklamy import memory, own_image, store
from src.reklamy.k3_understand import PIPELINE, production_settings
from src.reklamy.llm_json import ask_json

PHASE = "K6"

QWEN_PROMPT_RULE = (
    "- Write every image prompt in the AFFIRMATIVE style only: describe exactly what IS in the picture. "
    "Negations are forbidden (no, not, without, never, avoid, don't, free of, -less, 'yet', 'just'): the image "
    "model reads every word it sees, so 'no text' tends to add text. Express absence as a positive description: "
    "'plain unmarked surfaces', 'a clean empty background', 'the tube rests alone on the snow', 'soft even "
    "overcast light'. Unwanted things are handled separately by the negative prompt, never inside this prompt.\n"
    "- The picture carries the scene only; all captions and slogans are added later in the montage, so describe "
    "plain surfaces and the product's own printed label exactly as in the reference photo.\n"
)

SYSTEM = PIPELINE + (
    "\n\nYour stage: cast. Write one image prompt per character for Qwen-Image. The picture is the "
    "character's REFERENCE PORTRAIT: every later frame with this character is generated from it, so it must "
    "show the face clearly and the look described in the script (age, build, hair, clothing, manner), "
    "waist-up, vertical frame, natural light, a simple background that fits the ad's style and world. "
    "Photographic unless the client's style says otherwise.\n"
    + QWEN_PROMPT_RULE +
    "For a character marked REFERENCE ACTOR the client's photo of a real person is the input image: write an "
    "EDIT instruction that keeps this person's face and identity unchanged and changes only clothing, pose, "
    "light and background to fit the character.\n"
    "Prompts in English. Respond with a JSON object only."
)

PROMPT = """PRODUCTION SETTINGS:
{settings}

SCRIPT: {title}
{characters}

Return JSON: {{"characters": [{{"id": "<character id>", "prompt": "<image prompt or edit instruction>"}}]}}"""


def chosen_script(episode_id: str) -> dict:
    data = store.read_scripts(episode_id)
    s = next((x for x in data["scripts"] if x["id"] == data["chosen"]), None)
    if s is None:
        raise ValueError("brak wybranego scenariusza (karta 5)")
    return s


def needed_characters(script: dict) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for sc in script["scenes"]:
        if sc["kind"] not in ("i2v", "s2v"):
            continue
        ids = list(sc.get("characters") or []) + ([sc["speaker"]] if sc["kind"] == "s2v" and sc.get("speaker") else [])
        for cid in dict.fromkeys(ids):
            out.setdefault(cid, []).append(sc["id"])
    known = {c["id"] for c in script["characters"]}
    return {k: v for k, v in out.items() if k in known}


def size() -> tuple[int, int]:
    v = load_config().get("wan_audio_video") or {}
    return int(v.get("width", 704)), int(v.get("height", 1024))


def actor_photo(episode_id: str) -> Path | None:
    a = store.read_form(episode_id)["actor_photo"]
    return store.episode_dir(episode_id) / a["file"] if a and a.get("use") else None


def view(episode_id: str) -> dict:
    data = store.read_cast(episode_id)
    script = chosen_script(episode_id)
    need = needed_characters(script)
    photo = actor_photo(episode_id)
    chars = []
    for c in script["characters"]:
        entry = data["characters"].get(c["id"]) or {}
        chars.append({**c, "needed": c["id"] in need, "scenes": need.get(c["id"], []),
                      "uses_photo": bool(c.get("is_reference_actor") and photo),
                      "prompt": entry.get("prompt", ""), "portraits": entry.get("portraits", []),
                      "chosen": entry.get("chosen")})
    w, h = size()
    return {"script": {"id": script["id"], "title": script["title"], "version": script.get("version")},
            "characters": chars, "count": data["count"] or int((load_config().get("reklamy_cast") or {}).get("portraits_per_run", 4)),
            "k5_rev": data["k5_rev"], "actor_photo": str(photo.relative_to(store.episode_dir(episode_id))).replace("\\", "/") if photo else None,
            "size": [w, h]}


def check_ready(episode_id: str) -> None:
    chars = view(episode_id)["characters"]
    if not any(c["needed"] for c in chars):
        return
    data = store.read_cast(episode_id)
    if data.get("k5_rev") is not None and data["k5_rev"] != store.read_episode(episode_id)["revisions"].get("k5"):
        raise ValueError("scenariusz (karta 5) zmienił się — sprawdź obsadę i wygeneruj brakujące portrety")
    missing = [c["name"] or c["id"] for c in chars if c["needed"] and not c["chosen"]]
    if missing or data.get("k5_rev") is None:
        raise ValueError("wybierz portret dla: " + ", ".join(missing or [c["name"] or c["id"] for c in chars if c["needed"]]))


def _entry(data: dict, cid: str) -> dict:
    return data["characters"].setdefault(cid, {"prompt": "", "portraits": [], "chosen": None})


def _sync_rev(episode_id: str, data: dict) -> None:
    rev = store.read_episode(episode_id)["revisions"].get("k5")
    if data.get("k5_rev") != rev:
        ids = {c["id"] for c in chosen_script(episode_id)["characters"]}
        data["characters"] = {k: v for k, v in data["characters"].items() if k in ids}
        data["k5_rev"] = rev


def set_prompt(episode_id: str, cid: str, prompt: str) -> dict:
    data = store.read_cast(episode_id)
    _sync_rev(episode_id, data)
    _entry(data, cid)["prompt"] = str(prompt or "").strip()
    return store.write_cast(episode_id, data)


def choose(episode_id: str, cid: str, file: str | None) -> dict:
    data = store.read_cast(episode_id)
    _sync_rev(episode_id, data)
    e = _entry(data, cid)
    if file and file not in [p["file"] for p in e["portraits"]]:
        raise FileNotFoundError(file)
    e["chosen"] = file or None
    store.write_cast(episode_id, data)
    store.clear_approvals_from(episode_id, "k6")
    if file:
        p = next(p for p in e["portraits"] if p["file"] == file)
        memory.log(episode_id, "k6", f"{cid}: wybrałeś portret — " + (f"Twoje zdjęcie „{p.get('name')}”"
                   if p.get("source") == "own" else f"Qwen (prompt: {p.get('prompt', '')[:200]})"), "choice")
    return data


def delete_portrait(episode_id: str, cid: str, file: str) -> dict:
    data = store.read_cast(episode_id)
    e = _entry(data, cid)
    if file not in [p["file"] for p in e["portraits"]]:
        raise FileNotFoundError(file)
    gone = next(p for p in e["portraits"] if p["file"] == file)
    e["portraits"] = [p for p in e["portraits"] if p["file"] != file]
    (store.episode_dir(episode_id) / file).unlink(missing_ok=True)
    if gone.get("original_owned"):
        (store.episode_dir(episode_id) / gone["original"]).unlink(missing_ok=True)
    if e["chosen"] == file:
        e["chosen"] = None
        store.clear_approvals_from(episode_id, "k6")
    return store.write_cast(episode_id, data)


def _check_char(episode_id: str, cid: str) -> None:
    if cid not in {c["id"] for c in chosen_script(episode_id)["characters"]}:
        raise ValueError(f"postaci {cid} nie ma w wybranym scenariuszu")


def _add_own(episode_id: str, cid: str, original: str, name: str, owned: bool) -> None:
    rel = own_image.crop(episode_id, original, f"cast/{cid}", 0.0, 0.0, size())
    data = store.read_cast(episode_id)
    _sync_rev(episode_id, data)
    _entry(data, cid)["portraits"].append({"file": rel, "source": "own", "name": name, "original": original,
                                           "original_owned": owned, "x": 0.0, "y": 0.0, "seed": None,
                                           "created_at": store.now()})
    store.write_cast(episode_id, data)


def add_own_portraits(episode_id: str, cid: str, files: list[tuple[str, object]]) -> dict:
    _check_char(episode_id, cid)
    if not files:
        raise ValueError("brak plików")
    names = []
    for name, fileobj in files:
        original = own_image.save_upload(episode_id, f"cast/{cid}", name, fileobj)
        _add_own(episode_id, cid, original, Path(name).name, True)
        names.append(Path(name).name)
    memory.log(episode_id, "k6", f"{cid}: dodałeś własne zdjęcia jako portrety — {', '.join(names)}", "edit")
    return store.read_cast(episode_id)


def use_actor_photo(episode_id: str, cid: str) -> dict:
    _check_char(episode_id, cid)
    photo = actor_photo(episode_id)
    if photo is None:
        raise ValueError("brak zdjęcia aktora w karcie 1 (albo odznaczone)")
    original = str(photo.relative_to(store.episode_dir(episode_id))).replace("\\", "/")
    _add_own(episode_id, cid, original, "zdjęcie aktora (karta 1)", False)
    memory.log(episode_id, "k6", f"{cid}: zdjęcie aktora z karty 1 dodane jako portret", "edit")
    return store.read_cast(episode_id)


def recrop_portrait(episode_id: str, cid: str, file: str, x: float, y: float) -> dict:
    data = store.read_cast(episode_id)
    e = _entry(data, cid)
    p = next((p for p in e["portraits"] if p["file"] == file), None)
    if not p or p.get("source") != "own":
        raise FileNotFoundError(file)
    rel = own_image.crop(episode_id, p["original"], f"cast/{cid}", x, y, size())
    (store.episode_dir(episode_id) / file).unlink(missing_ok=True)
    p.update({"file": rel, "x": float(x), "y": float(y)})
    if e["chosen"] == file:
        e["chosen"] = rel
        store.clear_approvals_from(episode_id, "k6")
    return store.write_cast(episode_id, data)


def set_count(episode_id: str, count: int) -> dict:
    if not 1 <= int(count) <= 32:
        raise ValueError("liczba portretów: 1–32")
    data = store.read_cast(episode_id)
    data["count"] = int(count)
    return store.write_cast(episode_id, data)


def _qwen():
    if backends.is_api("image"):
        from src.common import api_image
        return api_image
    cfg = load_config().get("reklamy_cast") or {}
    d = str(cfg.get("qwen_client_dir") or "")
    module = str(cfg.get("qwen_client_module") or "qwen_client")
    if not d or not (Path(d) / f"{module}.py").is_file():
        hard_stop(PHASE, "reklamy_cast.qwen_client_dir", d, f"nie ma tu {module}.py (usługa Qwen-Image 2.1)")
    if d not in sys.path:
        sys.path.insert(0, d)
    return importlib.import_module(module)


def _llm_key(episode_id: str) -> str:
    model = store.read_episode(episode_id)["models"].get("llm")
    if not model:
        hard_stop(PHASE, "model LLM", None, "wybierz model LLM (lista z ollama list)")
    cfg = load_config()
    runtime = copy.deepcopy(cfg["reklamy_llm"])
    runtime["model"] = model
    cfg["_reklamy_llm_runtime"] = runtime
    return "_reklamy_llm_runtime"


def write_prompts(episode_id: str, data: dict, ids: list[str], log) -> None:
    script = chosen_script(episode_id)
    photo = actor_photo(episode_id)
    chars = [c for c in script["characters"] if c["id"] in ids]
    lines = []
    for c in chars:
        ref = " [REFERENCE ACTOR — edit of the client's photo]" if c.get("is_reference_actor") and photo else ""
        scenes = [f"{sc['id']}: {sc['visual']}" for sc in script["scenes"]
                  if c["id"] in (sc.get("characters") or []) or sc.get("speaker") == c["id"]]
        lines.append(f"- {c['id']}{ref}: {c['name']} — {c['role']}. Look: {c['description']}\n  appears in: "
                     + ("; ".join(scenes) or "-"))
    prompt = PROMPT.format(settings=production_settings(episode_id), title=script["title"],
                           characters="CHARACTERS:\n" + "\n".join(lines))
    key = _llm_key(episode_id)
    log(f"LLM {load_config()[key]['model']}: prompty portretów dla {', '.join(ids)}")
    out = ask_json(PHASE, key, SYSTEM, prompt, store.episode_dir(episode_id) / "cast", "prompty",
                   episode_id=episode_id)
    got = {str(x.get("id")): str(x.get("prompt") or "").strip() for x in out.get("characters") or [] if isinstance(x, dict)}
    for cid in ids:
        if not got.get(cid):
            hard_stop(PHASE, "prompt portretu", cid, "model nie zwrócił promptu dla tej postaci")
        _entry(data, cid)["prompt"] = got[cid]
        log(f"  {cid}: {got[cid][:160]}")


def make_portraits(episode_id: str, data: dict, ids: list[str], count: int, log) -> None:
    script = chosen_script(episode_id)
    by_id = {c["id"]: c for c in script["characters"]}
    photo = actor_photo(episode_id)
    w, h = size()
    neg = (load_config().get("reklamy_cast") or {}).get("negative_prompt") or None
    qwen = _qwen()
    zwolnij_ollame(load_config()["reklamy_llm"]["base_url"], tag=f"[{PHASE}]")
    for cid in ids:
        e = _entry(data, cid)
        if not e["prompt"]:
            hard_stop(PHASE, "prompt portretu", cid, "brak promptu — napisz go albo użyj „Napisz prompty”")
        use_photo = bool(by_id[cid].get("is_reference_actor") and photo)
        out_dir = store.episode_dir(episode_id) / "cast" / cid
        out_dir.mkdir(parents=True, exist_ok=True)
        for n in range(count):
            seed = random.randint(0, 2**31 - 1)
            log(f"Qwen {'edycja zdjęcia aktora' if use_photo else 'generacja'}: {cid} {n + 1}/{count}, seed {seed}")
            try:
                res = (qwen.edit(str(photo), e["prompt"], width=w, height=h, seed=seed, negative_prompt=neg)
                       if use_photo else qwen.generate(e["prompt"], width=w, height=h, seed=seed, negative_prompt=neg))
            except qwen.QwenError as exc:
                hard_stop(PHASE, "Qwen-Image 2.1", cid, str(exc))
            src = Path(res["path"])
            dest = out_dir / f"{store.now().replace(':', '')}_{res.get('seed', seed)}.png"
            shutil.copyfile(src, dest)
            rel = str(dest.relative_to(store.episode_dir(episode_id))).replace("\\", "/")
            item = {"file": rel, "seed": res.get("seed", seed), "source": "edit" if use_photo else "generate",
                    "prompt": e["prompt"], "seconds": res.get("seconds"), "created_at": store.now()}
            fresh = store.read_cast(episode_id)
            _entry(fresh, cid)["portraits"].append(item)
            store.write_cast(episode_id, fresh)
            data.clear()
            data.update(fresh)
            e = _entry(data, cid)
            log(f"  -> {rel} ({res.get('seconds')} s)")


def run(episode_id: str) -> int:
    ep = store.read_episode(episode_id)
    if not ep["approvals"].get("k5"):
        hard_stop(PHASE, "karta 5", None, "najpierw zatwierdź kartę 5 (Scenariusz)")
    data = store.read_cast(episode_id)
    _sync_rev(episode_id, data)
    req = data.get("request") or {}
    mode = req.get("mode")
    if mode not in ("prompts", "portraits"):
        hard_stop(PHASE, "zlecenie", mode, "brak zlecenia — uruchom z karty 6")
    need = needed_characters(chosen_script(episode_id))
    ids = [c for c in (req.get("characters") or list(need)) if c in need]
    if not ids:
        hard_stop(PHASE, "postacie", req.get("characters"), "żadna z tych postaci nie występuje w scenach generowanych")
    log = lambda msg: print(msg, flush=True)
    data["request"] = None
    if mode == "prompts":
        write_prompts(episode_id, data, ids, log)
        store.write_cast(episode_id, data)
    else:
        if req.get("only_missing"):
            ids = [c for c in ids if not _entry(data, c)["portraits"]]
            if not ids:
                log("każda potrzebna postać ma już portrety")
        no_prompt = [c for c in ids if not _entry(data, c)["prompt"]]
        if no_prompt:
            write_prompts(episode_id, data, no_prompt, log)
            store.write_cast(episode_id, data)
        count = int(data["count"] or (load_config().get("reklamy_cast") or {}).get("portraits_per_run", 4))
        store.write_cast(episode_id, data)
        if ids:
            make_portraits(episode_id, data, ids, count, log)
    log(f"[{PHASE}] OK")
    return 0


def main() -> None:
    ap = argparse.ArgumentParser(description="Reklamy — karta 6: Obsada")
    ap.add_argument("episode_id")
    args = ap.parse_args()
    try:
        sys.exit(run(args.episode_id))
    except PipelineStopError as exc:
        print(str(exc), flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
