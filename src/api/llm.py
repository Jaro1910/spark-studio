from __future__ import annotations

from src.common import backends
from src.common.config import load_config
from src.common.llm_client import list_models as _list_ollama_models

STAGE_KEYS: list[str] = [
    "casting",
    "f1a_segmentation",
    "f1b_planning",
    "f1c_dialog",
    "f4_motion",
]


def get_ollama_models(base_url: str | None = None) -> list[str]:
    if backends.is_api("text"):
        return backends.text_models()
    if base_url is None:
        cfg = load_config()
        base_url = cfg["llm"]["base_url"]
    return _list_ollama_models(base_url=base_url)


def get_llm_settings() -> dict:
    cfg = load_config()
    llm_cfg = cfg["llm"]
    options = llm_cfg.get("options", {})
    configured_stage_temps = llm_cfg.get("stage_temperature", {})
    global_temp = options.get("temperature", 0.7)

    stage_temperature = {
        key: configured_stage_temps.get(key, global_temp) for key in STAGE_KEYS
    }

    return {
        "model": llm_cfg["model"],
        "base_url": llm_cfg["base_url"],
        "options": options,
        "stage_temperature": stage_temperature,
    }