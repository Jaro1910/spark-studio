from __future__ import annotations

import copy
import json

from src.common import llm_client
from src.common.config import load_config
from src.common.errors import hard_stop

_RUNTIME_KEYS = {"ads_llm": "_ads_llm_runtime", "ads_vlm": "_ads_vlm_runtime"}


def _runtime_key(section: str, model: str | None) -> str:
    cfg = load_config()
    if section not in cfg:
        hard_stop("ADS", section, None,
                  f"brak sekcji {section} w config/pipeline_config.yaml")
    runtime = copy.deepcopy(cfg[section])
    if model:
        runtime["model"] = model
    key = _RUNTIME_KEYS[section]
    cfg[key] = runtime
    return key


def model_name(section: str, model: str | None) -> str:
    return model or load_config()[section]["model"]


def _use_json_grammar(section: str, model: str | None) -> bool:
    name = model_name(section, model)
    prefixes = load_config()[section].get("no_json_grammar_prefixes", ["gpt-oss"])
    return not any(name.startswith(p) for p in prefixes)


def extract_json(raw: str) -> dict:
    text = raw or ""
    while "<think>" in text and "</think>" in text:
        start = text.index("<think>")
        end = text.index("</think>", start) + len("</think>")
        text = text[:start] + text[end:]
    start = text.find("{")
    if start < 0:
        raise ValueError("brak obiektu JSON w odpowiedzi")
    depth, in_str, esc = 0, False, False
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return json.loads(text[start:i + 1])
    raise ValueError("niedomknięty obiekt JSON w odpowiedzi")


def generate_json(prompt: str, system: str, model: str | None = None) -> tuple[dict, str]:
    key = _runtime_key("ads_llm", model)
    raw = ""
    for _ in (1, 2):
        raw = llm_client.generate(prompt=prompt, system=system,
                                  json_mode=_use_json_grammar("ads_llm", model),
                                  config_key=key)
        if raw.strip():
            break
    return extract_json(raw), raw


def vision_json(prompt: str, image_paths: list[str], system: str,
                model: str | None = None) -> tuple[dict, str]:
    key = _runtime_key("ads_vlm", model)
    raw = ""
    for _ in (1, 2):
        raw = llm_client.generate_vision(prompt=prompt, image_paths=image_paths,
                                         system=system,
                                         json_mode=_use_json_grammar("ads_vlm", model),
                                         config_key=key)
        if raw.strip():
            break
    return extract_json(raw), raw
