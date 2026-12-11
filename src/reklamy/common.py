from __future__ import annotations

import argparse
import re
import sys
from typing import Callable

from src.common.config import load_config
from src.common.errors import PipelineStopError, hard_stop
from src.reklamy import llm
from src.reklamy.episodes import dump_debug, read_brief, read_episode, read_form

PHASES = ("K1", "K2", "K3", "K4", "K5", "K6", "K7", "K8", "K9")


def rules() -> dict:
    return load_config().get("ads_rules") or {}


def model_for(episode_id: str, slot: str) -> str | None:
    return (read_episode(episode_id).get("models") or {}).get(slot)


def require_ready(episode_id: str, phase: str) -> dict:
    from src.reklamy.k1_brief import deterministic_gaps

    try:
        brief = read_brief(episode_id)
    except FileNotFoundError:
        hard_stop(phase, "brief.json", None, "brak briefu — uruchom najpierw K1")
        raise AssertionError("unreachable")
    form = read_form(episode_id)
    upto = PHASES.index(phase)
    blocking = [g for g in deterministic_gaps(form, form.get("photos") or [])
                if g["severity"] == "blocker" and g.get("blocks") in PHASES
                and PHASES.index(g["blocks"]) <= upto]
    if blocking:
        listing = "; ".join(f"{g['field']}: {g['message']}" for g in blocking)
        hard_stop(phase, "form.json", None, f"braki blokujące tę fazę (popraw w K0): {listing}")
    return brief


def facts_with_ids(brief: dict, confirmed_only: bool) -> list[dict]:
    out = []
    for i, fact in enumerate(brief.get("facts") or [], start=1):
        if confirmed_only and not fact.get("confirmed"):
            continue
        out.append({"id": f"f{i}", **fact})
    return out


def render_facts(facts: list[dict]) -> str:
    return "\n".join(f"- [{f['id']}] ({f.get('kind', '?')}) {f['text']}" for f in facts) or "- (none)"


PROFILE_FIELDS = ("product_type", "category", "physical_form", "use_context", "audience",
                  "demonstration", "visual_setting", "presenter_persona")


def profile(brief: dict) -> dict:
    raw = brief.get("profile") or {}
    return {k: str(raw.get(k) or "").strip() for k in PROFILE_FIELDS}


def category(form: dict, brief: dict) -> str:
    return (form.get("product") or {}).get("category") or profile(brief)["category"]


def render_profile(brief: dict) -> str:
    prof = profile(brief)
    lines = [f"  {k.replace('_', ' ')}: {v}" for k, v in prof.items() if v]
    return "\n".join(lines) or "  (none)"


def call_json(phase: str, episode_id: str, prompt: str, system: str, slot: str,
              vision_images: list[str] | None = None) -> dict:
    model = model_for(episode_id, slot)
    try:
        if vision_images:
            data, _raw = llm.vision_json(prompt, vision_images, system, model)
        else:
            data, _raw = llm.generate_json(prompt, system, model)
    except ValueError as exc:
        hard_stop(phase, "llm_response", None, f"odpowiedź modelu nie jest poprawnym JSON: {exc}")
        raise AssertionError("unreachable")
    return data


def llm_or_dump(phase: str, episode_id: str, prompt: str, system: str, slot: str) -> tuple[dict, str]:
    model = model_for(episode_id, slot)
    try:
        return llm.generate_json(prompt, system, model)
    except ValueError as exc:
        hard_stop(phase, "llm_response", None, f"odpowiedź modelu nie jest poprawnym JSON: {exc}")
        raise AssertionError("unreachable")


def dump(episode_id: str, phase: str, raw: str) -> str:
    return str(dump_debug(episode_id, phase, raw))


def words(text: str) -> int:
    return len(re.findall(r"\w+(?:[-']\w+)*", text or "", flags=re.UNICODE))


def words_per_second(lang: str) -> float:
    table = rules().get("words_per_second") or {}
    return float(table.get(lang, table.get("default", 2.3)))


def phase_main(phase: str, run: Callable[[str], object], description: str) -> None:
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("episode_id")
    args = parser.parse_args()
    try:
        run(args.episode_id)
    except PipelineStopError as exc:
        print(exc, flush=True)
        sys.exit(1)
    except FileNotFoundError as exc:
        print(f"[HARD-STOP @ {phase}] {exc}", flush=True)
        sys.exit(1)
