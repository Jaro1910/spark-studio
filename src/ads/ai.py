from __future__ import annotations

import copy
import json
from datetime import datetime

from src.ads import store
from src.common import llm_client
from src.common.config import load_config
from src.common.errors import hard_stop

SECTIONS = {"llm": "ads_llm", "critic": "ads_critic", "vlm": "ads_vlm"}


def _runtime_key(slot: str, episode_id: str | None) -> str:
    cfg = load_config()
    section = SECTIONS[slot]
    if section not in cfg:
        hard_stop("ADS", section, None, f"brak sekcji {section} w config/pipeline_config.yaml")
    runtime = copy.deepcopy(cfg[section])
    if episode_id:
        chosen = (store.read_task(episode_id).get("models") or {}).get(slot)
        if chosen:
            runtime["model"] = chosen
    key = f"_{section}_runtime"
    cfg[key] = runtime
    return key


def model_name(slot: str, episode_id: str | None = None) -> str:
    return load_config()[_runtime_key(slot, episode_id)]["model"]


def working_language() -> str:
    return load_config()["ads_llm"].get("working_language") or "Polish"


def _log(episode_id: str | None, tag: str, prompt: str, raw: str) -> str | None:
    if not episode_id:
        return None
    d = store.episode_dir(episode_id) / "logs" / "ai"
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"{datetime.now():%Y%m%d_%H%M%S_%f}_{tag}.txt"
    path.write_text(f"=== PROMPT ===\n{prompt}\n\n=== ODPOWIEDZ ===\n{raw}", encoding="utf-8")
    return str(path)


def _parse(raw: str) -> dict:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = text.strip("`")
        text = text[text.find("{"):] if "{" in text else text
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise ValueError("w odpowiedzi nie ma obiektu JSON")
    data = json.loads(text[start:end + 1])
    if not isinstance(data, dict):
        raise ValueError("odpowiedź nie jest obiektem JSON")
    return data


def ask_json(slot: str, prompt: str, system: str, *, episode_id: str | None = None,
             images: list[str] | None = None, tag: str = "ai", phase: str = "ADS") -> dict:
    key = _runtime_key(slot, episode_id)

    def call(p: str) -> str:
        if images:
            return llm_client.generate_vision(prompt=p, image_paths=images, system=system,
                                              json_mode=True, config_key=key)
        return llm_client.generate(prompt=p, system=system, json_mode=True, config_key=key)

    raw = call(prompt)
    _log(episode_id, tag, prompt, raw)
    try:
        return _parse(raw)
    except (ValueError, json.JSONDecodeError) as exc:
        retry = (f"{prompt}\n\nYOUR PREVIOUS ANSWER WAS NOT VALID JSON ({exc}). "
                 "Answer again with the JSON object only.")
        raw = call(retry)
        path = _log(episode_id, f"{tag}_retry", retry, raw)
        try:
            return _parse(raw)
        except (ValueError, json.JSONDecodeError) as exc2:
            hard_stop(phase, "odpowiedź modelu", path,
                      f"model {load_config()[key]['model']} dwa razy nie zwrócił poprawnego JSON: {exc2}")
            raise AssertionError("unreachable")
