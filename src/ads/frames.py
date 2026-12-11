from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from pathlib import Path

from src.ads import ai, gpu, library, media, store
from src.ads.concepts import understanding_text
from src.common.config import load_config
from src.common.errors import PipelineStopError, hard_stop

PHASE = "AD8"
REF_KINDS = ("product", "person", "material", "none")

SYSTEM = (
    "You are the director of photography of an ad. For every scene you write the image prompt of its first "
    "frame for an image model (Qwen-Image), in English: subject, place, set design, light, composition, lens "
    "feel, style — consistent with the concept's visual world across all scenes. Invent freely; the product "
    "itself must come from its reference photo, never be described differently. Respond with a JSON object only."
)

RATIO_PROMPT = """HOW WE READ THE CLIENT'S TASK:
{task_reading}
CLIENT'S TASK: {task}

Available aspect ratios: {ratios}
Pick the aspect ratio(s) this ad must be produced in (one per platform need; the first one is the main).
Return JSON: {{"ratios": ["9:16"], "why": ""}}"""

PLAN_PROMPT = """WHAT WE KNOW:
{understanding}

THE CLIENT'S MATERIALS (ids in brackets):
{materials}

PEOPLE (portraits chosen in casting, person ids):
{people}

WHAT THE IMAGE MODEL CAN DO:
{capabilities}

THE CONCEPT (visual world):
{concept}

THE SCRIPT — scenes that need a generated first frame:
{scenes}
{problems}
For every scene listed, return its frame plan:
- reference: ONE real image kept faithfully in the frame — "product" (material_id of a product photo),
  "person" (person_id), "material" (another client image, e.g. a logo; material_id) or "none".
  Scenes of type product_in_scene must use their product photo; talking_person scenes must use the
  speaking person.
- prompt: the full image prompt. If the scene's on-screen text must be generated inside the image
  (text_in_image true), write {{TEXT}} exactly where that text appears — it is replaced by the exact text
  of each language.
- negative: what must not appear in this frame.
Return JSON:
{{"scenes": [{{"scene_id": "s01", "reference": {{"kind": "product|person|material|none", "material_id": "",
  "person_id": ""}}, "text_in_image": false, "prompt": "", "negative": ""}}]}}"""

CHECK_SYSTEM = ("You check a generated first frame of an ad scene. Be strict and concrete. Write in {lang}. "
                "Respond with a JSON object only.")
CHECK_PROMPT = """THE FRAME SHOULD SHOW:
{picture}
{reference}
Image 1 is the generated frame.{ref_note}
Return JSON:
{{"matches_scene": true, "scene_notes": "<what differs from the description, or empty>",
  "reference_faithful": {ref_default}, "reference_notes": "<how the reference changed, or empty>",
  "text_read": "<every text visible in the frame, exactly as written, or empty>",
  "defects": "<deformations, artefacts, extra limbs — or empty>"}}"""


def _lang() -> str:
    return ai.working_language()


def _cfg() -> dict:
    return load_config().get("ads_frames") or {}


def _norm_text(t: str) -> str:
    return re.sub(r"\s+", " ", str(t or "").replace("\u201e", "\"").replace("\u201d", "\"")).strip().strip("\"'")


def frame_scenes(script: dict) -> list[dict]:
    return [sc for sc in script["scenes"] if (sc.get("source") or {}).get("type") != "footage"]


def _people_by_role(casting: dict) -> dict:
    return {(p["concept_id"], p["role"].strip().lower()): p for p in casting.get("people") or []}


def portrait_path(episode_id: str, task: dict, person: dict) -> str | None:
    chosen = person.get("chosen") or {}
    if chosen.get("material_id"):
        return str(store.material_path(episode_id, store.material(task, chosen["material_id"])))
    if chosen.get("file"):
        return str(store.episode_dir(episode_id) / chosen["file"])
    return None


def check_plan(task: dict, casting: dict, script: dict, plans: dict) -> list[str]:
    materials = {m["id"]: m for m in task["materials"]}
    people = {p["id"]: p for p in casting.get("people") or []}
    by_role = _people_by_role(casting)
    problems = []
    for sc in frame_scenes(script):
        fp = plans.get(sc["id"])
        if not fp:
            problems.append(f"{sc['id']}: no frame plan")
            continue
        ref = fp.get("reference") or {}
        kind = ref.get("kind")
        src = sc.get("source") or {}
        if kind not in REF_KINDS:
            problems.append(f"{sc['id']}: reference.kind must be one of {', '.join(REF_KINDS)}")
        if kind in ("product", "material") and (materials.get(ref.get("material_id")) or {}).get("kind") != "image":
            problems.append(f"{sc['id']}: reference material {ref.get('material_id')!r} is not a client's image")
        if kind == "person" and ref.get("person_id") not in people:
            problems.append(f"{sc['id']}: person {ref.get('person_id')!r} does not exist")
        if src.get("type") == "product_in_scene" and not (kind == "product" and ref.get("material_id") == src.get("material_id")):
            problems.append(f"{sc['id']}: product_in_scene must use its product photo {src.get('material_id')} as reference")
        if src.get("type") == "talking_person":
            want = by_role.get((script["concept_id"], str(src.get("cast_role") or "").strip().lower()))
            if src.get("material_id"):
                ok = kind == "material" and ref.get("material_id") == src["material_id"]
            else:
                ok = kind == "person" and want is not None and ref.get("person_id") == want["id"]
            if not ok:
                problems.append(f"{sc['id']}: talking_person must use the speaking person's portrait as reference")
        if not str(fp.get("prompt") or "").strip():
            problems.append(f"{sc['id']}: empty prompt")
        if fp.get("text_in_image"):
            if "{TEXT}" not in (fp.get("prompt") or ""):
                problems.append(f"{sc['id']}: text_in_image is true but the prompt has no {{TEXT}}")
            empty = [lang for lang in script["languages"] if not str(((sc.get("text") or {}).get(lang) or {}).get("on_screen") or "").strip()]
            if empty:
                problems.append(f"{sc['id']}: text_in_image is true but there is no on-screen text in {', '.join(empty)}")
    return problems


def _scene_list(script: dict) -> str:
    rows = []
    for sc in frame_scenes(script):
        src = sc.get("source") or {}
        texts = "; ".join(f"{lang}: \"{((sc.get('text') or {}).get(lang) or {}).get('on_screen', '')}\"" for lang in script["languages"])
        rows.append(f"- {sc['id']} [{src.get('type')}{' material ' + src['material_id'] if src.get('material_id') else ''}"
                    f"{' role ' + src['cast_role'] if src.get('cast_role') else ''}]{' CTA' if sc.get('is_cta') else ''}\n"
                    f"  picture: {sc.get('picture', '')}\n  action: {sc.get('action', '')}\n  camera: {sc.get('camera', '')}\n"
                    f"  brand elements: {json.dumps(sc.get('brand_elements') or [], ensure_ascii=False)}\n  on-screen text: {texts}")
    return "\n".join(rows) or "(none)"


def choose_ratios(episode_id: str, task: dict, u: dict) -> list[str]:
    sizes = _cfg().get("sizes") or {}
    data = ai.ask_json("llm", RATIO_PROMPT.format(task_reading=json.dumps(u.get("task_reading") or {}, ensure_ascii=False),
                                                  task=task["task"] or "-", ratios=", ".join(sizes)),
                       SYSTEM, episode_id=episode_id, tag="ratios", phase=PHASE)
    ratios = [r for r in data.get("ratios") or [] if r in sizes]
    if not ratios:
        hard_stop(PHASE, "proporcje", data.get("ratios"), f"model nie wybrał proporcji z dostępnych: {', '.join(sizes)}")
    print(f"[{PHASE}] proporcje: {', '.join(ratios)} — {data.get('why', '')}", flush=True)
    return ratios


def plan_script(episode_id: str, task: dict, u: dict, casting: dict, script: dict, concept: dict) -> tuple[dict, list[str]]:
    from src.ads.understand import digest
    people = "\n".join(f"- {p['id']} ({p['concept_id']}, {p['role']}): {p['description']}" for p in casting.get("people") or []) or "(none)"
    concept_text = json.dumps({k: concept.get(k) for k in ("title", "idea", "visual_world", "cast")}, ensure_ascii=False, indent=1)
    problems: list[str] = []
    plans: dict = {}
    for attempt in (1, 2, 3):
        data = ai.ask_json("llm", PLAN_PROMPT.format(
            understanding=understanding_text(u), materials=digest(episode_id, task), people=people,
            capabilities=library.capabilities_text(), concept=concept_text, scenes=_scene_list(script),
            problems=("\nPROBLEMS TO FIX:\n" + "\n".join(f"- {p}" for p in problems) + "\n") if problems else ""),
            SYSTEM, episode_id=episode_id, tag=f"frames_plan_{script['id']}_{attempt}", phase=PHASE)
        plans = {str(x.get("scene_id")): x for x in data.get("scenes") or [] if isinstance(x, dict)}
        problems = check_plan(task, casting, script, plans)
        if not problems:
            break
        print(f"[{PHASE}] {script['id']}: problemy w planie klatek ({len(problems)}) — model poprawia", flush=True)
    return plans, problems


def variant_keys(script: dict, fp: dict, ratios: list[str]) -> list[str]:
    if fp.get("text_in_image"):
        return [f"{r}|{lang}" for r in ratios for lang in script["languages"]]
    return [f"{r}|*" for r in ratios]


def build_plan(episode_id: str, task: dict, previous: dict | None) -> dict:
    u = store.read_artifact(episode_id, "understanding")
    casting = store.read_artifact(episode_id, "casting")
    scripts = store.read_artifact(episode_id, "scripts")["scripts"]
    concepts = {c["id"]: c for c in store.read_artifact(episode_id, "concepts")["concepts"]}
    ratios = choose_ratios(episode_id, task, u)
    out = {"generated_at": store.now(), "model": ai.model_name("llm", episode_id), "ratios": ratios,
           "scripts": {}, "problems": []}
    for s in scripts:
        plans, problems = plan_script(episode_id, task, u, casting, s, concepts.get(s["concept_id"], {}))
        out["problems"] += [f"{s['id']} {p}" for p in problems]
        old_scenes = ((previous or {}).get("scripts") or {}).get(s["id"], {}).get("scenes") or {}
        scenes = {}
        for sc in frame_scenes(s):
            fp = plans.get(sc["id"]) or {}
            old = old_scenes.get(sc["id"]) or {}
            variants = {}
            for key in variant_keys(s, fp, ratios):
                variants[key] = (old.get("variants") or {}).get(key) or {"candidates": [], "chosen": None}
            scenes[sc["id"]] = {"reference": fp.get("reference") or {"kind": "none"}, "prompt": fp.get("prompt", ""),
                                "negative": fp.get("negative", ""), "text_in_image": bool(fp.get("text_in_image")),
                                "variants": variants}
        out["scripts"][s["id"]] = {"scenes": scenes}
    return out


def revalidate(episode_id: str, data: dict) -> dict:
    task = store.read_task(episode_id)
    casting = store.read_artifact(episode_id, "casting") or {}
    scripts = {s["id"]: s for s in (store.read_artifact(episode_id, "scripts") or {}).get("scripts") or []}
    data["problems"] = []
    for sid, sc in (data.get("scripts") or {}).items():
        script = scripts.get(sid)
        if not script:
            continue
        plans = {scid: {**fp, "scene_id": scid} for scid, fp in sc["scenes"].items()}
        data["problems"] += [f"{sid} {p}" for p in check_plan(task, casting, script, plans)]
        for scid, fp in sc["scenes"].items():
            old = fp.get("variants") or {}
            fp["variants"] = {k: old.get(k) or {"candidates": [], "chosen": None}
                              for k in variant_keys(script, fp, data.get("ratios") or [])}
    return data


def reference_image(episode_id: str, task: dict, casting: dict, ref: dict) -> str | None:
    kind = ref.get("kind")
    if kind in ("product", "material"):
        return str(store.material_path(episode_id, store.material(task, ref["material_id"])))
    if kind == "person":
        person = next(p for p in casting["people"] if p["id"] == ref["person_id"])
        path = portrait_path(episode_id, task, person)
        if not path:
            hard_stop(PHASE, "portret", person["id"], "osoba nie ma wybranego portretu (karta 6)")
        return path
    return None


def planned_text(script: dict, scene: dict, key: str) -> str:
    lang = key.split("|", 1)[1]
    if lang == "*":
        return ""
    return str(((scene.get("text") or {}).get(lang) or {}).get("on_screen") or "").strip()


def generate(episode_id: str, task: dict, casting: dict, frames: dict, targets: list[tuple], count: int) -> list:
    cfg = _cfg()
    q = gpu.qwen()
    scripts = {s["id"]: s for s in store.read_artifact(episode_id, "scripts")["scripts"]}
    new = []
    for sid, scid, key in targets:
        script = scripts[sid]
        scene = next(x for x in script["scenes"] if x["id"] == scid)
        fp = frames["scripts"][sid]["scenes"][scid]
        ratio = key.split("|", 1)[0]
        w, h = cfg["sizes"][ratio]
        text = planned_text(script, scene, key)
        prompt = fp["prompt"].replace("{TEXT}", f"\"{text}\"") if text else fp["prompt"]
        negative = ", ".join(x for x in (fp.get("negative"), cfg.get("technical_negative"),
                                          None if fp.get("text_in_image") else cfg.get("no_text_negative")) if x)
        ref = reference_image(episode_id, task, casting, fp.get("reference") or {})
        d = store.episode_dir(episode_id) / "frames" / sid / scid
        d.mkdir(parents=True, exist_ok=True)
        for _ in range(count):
            kw = dict(width=int(w), height=int(h), steps=int(cfg.get("steps", 25)), negative_prompt=negative,
                      true_cfg_scale=float(cfg.get("true_cfg_scale", 4.0)))
            res = q.edit(ref, prompt, **kw) if ref else q.generate(prompt, **kw)
            dest = d / f"{key.replace('|', '_').replace(':', 'x').replace('*', 'all')}_{res['seed']}.png"
            shutil.copyfile(res["path"], dest)
            cand = {"file": f"frames/{sid}/{scid}/{dest.name}", "seed": res["seed"], "prompt": prompt,
                    "reference": ref, "planned_text": text, "created_at": store.now(), "check": None}
            fp["variants"][key]["candidates"].append(cand)
            new.append((sid, scid, key, cand))
            print(f"[{PHASE}] {sid} {scid} [{key}] kandydat {dest.name}", flush=True)
    return new


def check(episode_id: str, frames: dict, new: list) -> None:
    scripts = {s["id"]: s for s in store.read_artifact(episode_id, "scripts")["scripts"]}
    for sid, scid, key, cand in new:
        scene = next(x for x in scripts[sid]["scenes"] if x["id"] == scid)
        d = store.episode_dir(episode_id)
        small = (d / cand["file"]).with_suffix(".check.jpg")
        media.image_for_model(d / cand["file"], small, 1024)
        images = [str(small)]
        ref_text, ref_note, ref_default = "", "", "null"
        if cand.get("reference"):
            ref_small = small.with_name(small.stem + "_ref.jpg")
            media.image_for_model(Path(cand["reference"]), ref_small, 1024)
            images.append(str(ref_small))
            ref_text = "\nThe frame must keep the reference (image 2) faithful: same product / same person / same logo."
            ref_note = " Image 2 is the reference."
            ref_default = "true"
        if cand.get("planned_text"):
            ref_text += f"\nThe frame must contain exactly this text: \"{cand['planned_text']}\""
        r = ai.ask_json("vlm", CHECK_PROMPT.format(picture=f"{scene.get('picture', '')} {scene.get('action', '')}",
                                                   reference=ref_text, ref_note=ref_note, ref_default=ref_default),
                        CHECK_SYSTEM.format(lang=_lang()), episode_id=episode_id, images=images,
                        tag=f"frame_check_{sid}_{scid}", phase=PHASE)
        if cand.get("planned_text"):
            r["text_ok"] = _norm_text(cand["planned_text"]) in _norm_text(r.get("text_read"))
        else:
            r["text_ok"] = None
        r["pass"] = bool(r.get("matches_scene")) and r.get("reference_faithful") is not False \
            and r["text_ok"] is not False and not str(r.get("defects") or "").strip()
        cand["check"] = r
        print(f"[{PHASE}] kontrola {sid} {scid} [{key}]: {'OK' if r['pass'] else 'uwagi'}"
              + (f" | napis: {'zgodny' if r['text_ok'] else 'NIEZGODNY: ' + str(r.get('text_read'))}" if cand.get('planned_text') else ""),
              flush=True)


def run(episode_id: str, replan: bool = False, scene: str | None = None, more: bool = False) -> dict:
    task = store.read_task(episode_id)
    if not store.approved_stage(task, "casting"):
        hard_stop(PHASE, "karta 6", None, "najpierw zatwierdź obsadę i głosy (karta 6)")
    casting = store.read_artifact(episode_id, "casting")
    frames = store.read_artifact(episode_id, "frames")
    if frames is None or replan:
        print(f"[{PHASE}] plan klatek (model {ai.model_name('llm', episode_id)})", flush=True)
        frames = build_plan(episode_id, task, frames)
        store.write_artifact(episode_id, "frames", frames)
    if frames.get("problems"):
        print(f"[{PHASE}] plan ma problemy — popraw w UI albo „Plan od nowa”:\n  " + "\n  ".join(frames["problems"]),
              flush=True)

    targets = []
    count = int(_cfg().get("candidates", 2))
    for sid, sc in frames["scripts"].items():
        for scid, fp in sc["scenes"].items():
            if scene and scene != f"{sid}:{scid}":
                continue
            for key, var in fp["variants"].items():
                if scene and (more or not var["candidates"]):
                    targets.append((sid, scid, key))
                elif not scene and not var["candidates"]:
                    targets.append((sid, scid, key))
    if scene and not targets:
        hard_stop(PHASE, "--scene", scene, "nie ma takiej sceny do wygenerowania (sceny z nagrań nie mają klatek)")
    if targets:
        print(f"[{PHASE}] do wygenerowania: {len(targets)} wariantów × {count} kandydatów", flush=True)
        gpu.free_ollama(f"[{PHASE}]")
        try:
            new = generate(episode_id, task, casting, frames, targets, count)
            store.write_artifact(episode_id, "frames", frames)
        finally:
            gpu.stop_qwen(f"[{PHASE}]")
        check(episode_id, frames, new)
    store.write_artifact(episode_id, "frames", frames)
    store.clear_from(episode_id, "frames")
    print(f"[{PHASE}] OK — wybierz klatki w UI.", flush=True)
    return frames


def main() -> None:
    parser = argparse.ArgumentParser(description="Reklamy — karta 8: klatki")
    parser.add_argument("episode_id")
    parser.add_argument("--replan", action="store_true", help="plan klatek od nowa (kandydaci tych samych wariantów zostają)")
    parser.add_argument("--scene", help="sc_k01:s03 — tylko ta scena")
    parser.add_argument("--more", action="store_true", help="z --scene: kolejni kandydaci także gdy już są")
    args = parser.parse_args()
    try:
        run(args.episode_id, args.replan, args.scene, args.more)
    except PipelineStopError as exc:
        print(str(exc), flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
