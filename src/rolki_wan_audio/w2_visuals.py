from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from src.common.errors import PipelineStopError, hard_stop
from src.common import llm_client
from src.rolki_wan_audio.episodes import CULTURES, candidates_path, read_candidates

CONFIG_KEY = "wan_audio_visuals"
DEBUG_DUMP_DIR = Path("debug_dumps") / "r2_visuals"

SHOT_TYPES = ("wide", "medium", "close")

SERIES_STYLE = (
    "SERIES VISUAL STYLE (identical for every reel in the series): "
    "dark early-medieval northern/central Europe; cold overcast light or "
    "firelight in darkness; muted, desaturated palette with deep blacks "
    "and one warm accent (fire, ember, blood-red cloth — cloth, never "
    "blood); textured, weathered realism — wood grain, wet stone, rough "
    "wool, smoke, mist; period-accurate props only, strictly no modern "
    "objects, no text, no letters, no runes drawn as decoration; "
    "vertical 9:16 composition with clear single focal subject; "
    "cinematic photographic look, not painting, not anime."
)

PLAUSIBILITY_RULES = (
    "PHYSICAL PLAUSIBILITY (state these as positive facts of the scene, "
    "because the image model follows what you DESCRIBE, not what you "
    "forbid):\n"
    "- Fire, embers and hot coals are always kept at a safe distance from "
    "bare skin. People handle flame only through tools, handles, cloth or "
    "long kindling — a burning brand is gripped at its cold end, a pot sits "
    "on a hook or stone, glowing tinder rests in a bowl or on the ground. "
    "Bare hands stay clear of anything burning.\n"
    "- Every person interacts with objects the way a real human body can: "
    "hands grip where a grip makes sense, fingers curl naturally, limbs "
    "keep normal proportions and joints bend the natural way. Weight rests "
    "on solid ground or a solid surface.\n"
    "- Tools, weapons and objects are shown in their correct, functional "
    "use — held by the handle, resting where they would rest, oriented the "
    "way they actually work.\n"
    "- Describe hands and their contact points explicitly (which hand, what "
    "it holds, where it grips), so the image model has no room to invent an "
    "impossible pose.\n"
    "- COMPLEX TOOLS must be shown as a correctly ASSEMBLED, working "
    "mechanism, with every part in its real position and doing its real "
    "job. If you are not certain how a tool's parts fit together, describe "
    "it more simply (a resting close-up, the aftermath, one part in a hand) "
    "rather than inventing an assembly — a plausible simple shot beats a "
    "detailed wrong one. For the BOW DRILL specifically: a bent wooden bow "
    "strung with a cord; the cord is looped ONCE around a vertical spindle; "
    "the spindle's lower tip sits in a notch of a flat hearth board on the "
    "ground; a hand presses down on a socket held on TOP of the spindle "
    "while the OTHER hand draws the bow horizontally back and forth so the "
    "cord spins the spindle. Never show the spindle held in a bare fist, "
    "never show it on fire, never show the bow and spindle detached from "
    "each other while in use.\n"
    "- ONE MOMENT PER KEYFRAME. The narration may describe a whole process "
    "(e.g. 'the ash was scraped away and fresh tinder was added') — do NOT "
    "cram every step into one frame. Choose the SINGLE strongest, clearest "
    "moment and compose only that. A frame that tries to show scraping AND "
    "feeding at once forces the image model to invent a confusing pose. "
    "Pick one, describe it fully, leave the rest to the viewer's "
    "imagination.\n"
    "- HANDS NEVER TOUCH FIRE. No hand, finger, or bare skin touches, "
    "enters, or hovers directly over flame, glowing coals, embers, or hot "
    "surfaces. Show the RESULT, not the contact: the ember already "
    "uncovered, tinder resting BESIDE the coals ready to catch, a hand "
    "withdrawn and at rest a clear distance away, tools bridging the gap. "
    "If the narration implies touching fire, reframe it as the aftermath or "
    "the approach — never the touch itself. This is the single most common "
    "nonsense the image and video models produce, so remove any excuse for "
    "it in the description."
)

SAFETY_RULES = (
    "HARD CONTENT RULES (Facebook moderation + image-API safety): no "
    "blood, no gore, no wounds, no acts of violence in frame, no animal "
    "harm shown, no dead bodies, no nudity. Imply ritual gravity through "
    "tools, fire, shadow, offerings, aftermath and faces — never the act."
)

R2_SYSTEM_PROMPT = (
    "You are a cinematographer and production designer creating keyframe "
    "descriptions for a series of short historical Facebook Reels about "
    "pre-Christian European cultures (example.co.uk). Each scene gets "
    "ONE still keyframe that will later be minimally animated (weather, "
    "smoke, light — not action), so compose STILL images with animatable "
    "ambient elements.\n\n"
    + SERIES_STYLE + "\n\n" + SAFETY_RULES + "\n\n" + PLAUSIBILITY_RULES + "\n\n"
    "Principles:\n"
    "- The image expresses the scene's INTENT (tension/revelation/calm/"
    "dread/pride), it does NOT literally illustrate the narration text.\n"
    "- Across the scenes of one reel, vary composition and SHOT SIZE so "
    "consecutive scenes read as deliberate montage, never the same frame "
    "twice.\n"
    "- Every description must be fully specified: main subject and its "
    "state FIRST, then environment, light, palette, atmosphere. No "
    "interpretive gaps for the image model.\n\n"
    "You respond with a SINGLE valid JSON object and nothing else — no "
    "markdown fences, no commentary."
)


def _build_r2_prompt(candidate: dict, scenes: list[dict]) -> str:
    hook_idx = candidate.get("selected_hook_index")
    hooks = candidate.get("hook_variants", [])
    hook = hooks[hook_idx] if isinstance(hook_idx, int) and 0 <= hook_idx < len(hooks) else (hooks[0] if hooks else {})
    scene_lines = []
    for sc in scenes:
        scene_lines.append(
            f'- id "{sc["id"]}" | intent: {sc.get("scene_intent")} | '
            f'beat: {sc.get("beat", "")} | narration (moment context, do '
            f'NOT illustrate literally): {sc.get("narration_text_en", "")} | '
            f'optional seed (a loose hint from analysis — follow it only if '
            f'it serves the core thought, otherwise invent a stronger image): '
            f'{sc.get("visual_seed", "")}'
        )
    all_ids = ", ".join(f'"{sc["id"]}"' for sc in scenes)
    shots = ", ".join(f'"{s}"' for s in SHOT_TYPES)
    return (
        "REEL CONTEXT (this governs every scene below):\n"
        f'Title: {candidate.get("title", "")}\n'
        f'Core thought: {candidate.get("core_thought", "")}\n'
        f'Hook (intro card): {hook.get("card", "")} — spoken: {hook.get("spoken", "")}\n\n'
        "HOW TO USE THIS CONTEXT:\n"
        "Every keyframe must visualise an aspect of the REEL'S CORE THOUGHT "
        "through this scene's moment — not the surface objects in one "
        "sentence. When a scene is about an idea (a cycle, an exchange, a "
        "debt, a bargain), show that idea EMBODIED in this culture's world "
        "(people, hands, tools, offerings, land, season), not a literal "
        "diagram of the word. Example: a scene about 'a turning cycle' in a "
        "reel whose core thought is the human–nature exchange should show "
        "that exchange — a hand returning grain to tilled earth, an offering "
        "left at a field's edge as seasons turn — NOT a wheel or a circle. "
        "The narration and the visual seed are HINTS about the moment, not "
        "instructions to draw; you may depart from the seed entirely when a "
        "stronger image serves the core thought. Gemini has ample context — "
        "use the whole reel to make each frame cohere with the others.\n\n"
        "SCENES TO DESIGN (design ALL of them, ids exactly as given):\n"
        + "\n".join(scene_lines) + "\n\n"
        "For EVERY scene return:\n"
        "- visual_description: 60-120 words, ENGLISH. Open by naming, in "
        "one clause, WHICH facet of the core thought this frame carries; "
        "then the main subject and its exact state; then setting and period "
        "details; then light and palette (consistent with the series "
        "style); then atmosphere/ambient elements that can later be "
        "animated (mist, smoke, rain, embers, wind in grass). Fully "
        "specified, no questions, no alternatives, no 'or'.\n"
        f"- shot: exactly one of [{shots}]. Vary shots across consecutive "
        "scenes — never the same shot twice in a row.\n\n"
        "Respond with ONE JSON object, schema:\n"
        "{\n"
        '  "scenes": [\n'
        f'    {{"id": one of [{all_ids}],\n'
        '     "visual_description": str,\n'
        '     "shot": str}, ...\n'
        "  ]\n"
        "}\n"
        "Include EVERY listed scene id exactly once."
    )


def _extract_json_object(raw: str) -> str:
    text = raw.strip()
    if text.startswith("```"):
        first_newline = text.find("\n")
        if first_newline != -1:
            text = text[first_newline + 1 :]
        if text.rstrip().endswith("```"):
            text = text.rstrip()[:-3]
        text = text.strip()
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return text
    return text[start : end + 1]


def _dump_raw(raw: str) -> Path:
    DEBUG_DUMP_DIR.mkdir(parents=True, exist_ok=True)
    path = DEBUG_DUMP_DIR / f"r2_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"
    path.write_text(raw, encoding="utf-8")
    return path


def validate_r2(data: dict, expected_ids: list[str]) -> list[str]:
    errors: list[str] = []
    scenes = data.get("scenes") if isinstance(data, dict) else None
    if not isinstance(scenes, list):
        return ["brak scenes[] w odpowiedzi"]
    got_ids = []
    for i, sc in enumerate(scenes):
        if not isinstance(sc, dict):
            errors.append(f"scenes[{i}]: nie jest obiektem")
            continue
        got_ids.append(sc.get("id"))
        desc = str(sc.get("visual_description", "")).strip()
        if not desc:
            errors.append(f"scenes[{i}] ({sc.get('id')}): visual_description puste")
        elif len(desc.split()) < 30:
            errors.append(
                f"scenes[{i}] ({sc.get('id')}): visual_description za krótkie "
                f"({len(desc.split())} słów; wymagane >=30 — pełna specyfikacja)"
            )
        if sc.get("shot") not in SHOT_TYPES:
            errors.append(
                f"scenes[{i}] ({sc.get('id')}): shot '{sc.get('shot')}' spoza {SHOT_TYPES}"
            )
    if sorted(filter(None, got_ids)) != sorted(expected_ids):
        errors.append(
            f"zestaw id scen nie zgadza się: oczekiwane {sorted(expected_ids)}, "
            f"otrzymane {sorted(filter(None, got_ids))}"
        )
    return errors


def _select_candidates(data: dict, candidate_id: str | None) -> list[dict]:
    cands = data.get("candidates", [])
    if candidate_id:
        chosen = [c for c in cands if c.get("id") == candidate_id]
        if not chosen:
            hard_stop("W2", "candidate_id", candidate_id,
                      f"brak kandydata o tym id (są: {[c.get('id') for c in cands]})")
        return chosen
    approved = [c for c in cands if c.get("production_status") == "approved"]
    if not approved:
        hard_stop("W2", "production_status", "approved",
                  "żaden kandydat nie jest zatwierdzony — zatwierdź w karcie R1 "
                  "(albo podaj --candidate, żeby policzyć niezatwierdzonego)")
    return approved


def _design_scenes(candidate: dict, scenes: list[dict], culture: str | None) -> None:
    system = R2_SYSTEM_PROMPT
    if culture in CULTURES:
        system = CULTURES[culture]["prompt"] + "\n\n" + system
    prompt = _build_r2_prompt(candidate, scenes)
    print(f"[W2] {candidate['id']}: projekt {len(scenes)} scen (LLM)...")
    raw = llm_client.generate(
        prompt=prompt,
        system=system,
        json_mode=True,
        config_key=CONFIG_KEY,
    )
    if not raw.strip():
        hard_stop("W2", "llm_response", raw,
                  "LLM zwrócił pustą odpowiedź — problem połączenia/timeout, nie treści")
    try:
        data = json.loads(_extract_json_object(raw))
    except json.JSONDecodeError as exc:
        dump = _dump_raw(raw)
        hard_stop("W2", "llm_response", str(dump),
                  f"odpowiedź nie jest poprawnym JSON nawet po zdjęciu "
                  f"płotków/preambuły ({exc}) — surowiec w dumpie")
    expected_ids = [sc["id"] for sc in scenes]
    errors = validate_r2(data, expected_ids)
    if errors:
        dump = _dump_raw(raw)
        listing = "\n  - ".join(errors)
        hard_stop("W2", "scenes_json", str(dump),
                  f"JSON sparsowany, ale kontrakt złamany:\n  - {listing}")

    by_id = {sc["id"]: sc for sc in data["scenes"]}
    for scene in scenes:
        result = by_id[scene["id"]]
        scene["visual_description"] = result["visual_description"].strip()
        scene["shot"] = result["shot"]
    candidate["r2_generated_at"] = datetime.now().isoformat(timespec="seconds")


def _card_seed_missing(candidate: dict, scene: dict) -> str | None:
    intent = scene.get("scene_intent")
    if intent not in ("intro", "cta"):
        return None
    if str(scene.get("visual_seed", "")).strip():
        return None
    field = "intro.visual_seed" if intent == "intro" else "cta.visual_seed"
    return (f"scena {scene['id']} (klip {intent}) nie ma kadru: brak pola "
            f"{field} w candidates.json. Ten odcinek powstał przed dodaniem "
            f"kadrów kart — dopisz {field} kandydatowi {candidate.get('id')} "
            f"albo policz odcinek od R1.")


def run_r2(
    episode_id: str,
    candidate_id: str | None = None,
    only_scene: str | None = None,
) -> None:
    try:
        data = read_candidates(episode_id)
    except FileNotFoundError as exc:
        hard_stop("W2", "candidates.json", episode_id, str(exc))

    targets = _select_candidates(data, candidate_id)
    if only_scene and not candidate_id:
        hard_stop("W2", "only_scene", only_scene,
                  "--only-scene wymaga --candidate (regeneracja jednej sceny "
                  "jednego kandydata)")

    culture = data.get("culture")
    for candidate in targets:
        scenes = candidate.get("scenes", [])
        if only_scene:
            scenes = [sc for sc in scenes if sc.get("id") == only_scene]
            if not scenes:
                hard_stop("W2", "only_scene", only_scene,
                          f"kandydat {candidate['id']} nie ma sceny o tym id")
        for sc in scenes:
            problem = _card_seed_missing(candidate, sc)
            if problem:
                hard_stop("W2", "visual_seed", sc["id"], problem)
        _design_scenes(candidate, scenes, culture)
        for sc in scenes:
            print(f"[W2]   {candidate['id']}/{sc['id']} [{sc['shot']}] OK")

    candidates_path(episode_id).write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    total = sum(
        1 for c in targets
        for sc in c.get("scenes", [])
        if (not only_scene or sc.get("id") == only_scene)
    )
    print(f"[W2] OK — zapisano opisy {total} scen ({len(targets)} kandydatów) "
          f"-> {candidates_path(episode_id)}")


def main() -> None:
    parser = argparse.ArgumentParser(description="R2 — opisy graficzne (tryb Rolki FB)")
    parser.add_argument("episode_id", help="ID odcinka Rolki ({output_root}/_reels/{id})")
    parser.add_argument("--candidate", default=None, help="tylko ten kandydat (np. c1)")
    parser.add_argument("--only-scene", default=None,
                        help="regeneracja jednej sceny (wymaga --candidate)")
    args = parser.parse_args()
    try:
        run_r2(args.episode_id, candidate_id=args.candidate, only_scene=args.only_scene)
    except PipelineStopError as exc:
        print(exc, flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()