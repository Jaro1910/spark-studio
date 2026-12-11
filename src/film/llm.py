from __future__ import annotations

import json
from pathlib import Path
from typing import Callable

from src.common import strata
from src.common.config import load_config
from src.common.errors import hard_stop

KEY = "film_llm"


def _parse(raw: str) -> dict:
    text = raw or ""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise ValueError("w odpowiedzi nie ma obiektu JSON" if text.strip() else "pusta odpowiedź")
    data = json.loads(text[start:end + 1])
    if not isinstance(data, dict):
        raise ValueError("odpowiedź nie jest obiektem JSON")
    return data


def ask_json(phase: str, system: str, prompt: str, log_dir: Path, name: str,
             check: Callable[[dict], str | None] | None = None, key: str = KEY) -> dict:
    log_dir.mkdir(parents=True, exist_ok=True)
    opts = load_config()[key]["options"]
    need = (len(system) + len(prompt)) // 3 + int(opts.get("num_predict") or 0)
    if need > int(opts["num_ctx"]):
        hard_stop(phase, f"{key}.options.num_ctx", opts["num_ctx"],
                  f"prompt nie mieści się w oknie modelu (~{need} tokenów z odpowiedzią) — zwiększ num_ctx "
                  f"albo zmniejsz film_analysis.max_source_chars")
    last_error, ask = "", prompt
    for attempt in (1, 2):
        raw, meta = strata.chat(ask, system, opts, float(load_config()[key]["request_timeout_s"]), phase=phase)
        thinking = meta.pop("thinking", "")
        path = log_dir / f"{name}_{attempt}.txt"
        path.write_text(f"{system}\n\n=== PROMPT ===\n{ask}\n\n=== MYSLENIE MODELU ===\n{thinking}\n\n"
                        f"=== ODPOWIEDZ ===\n{raw}\n\n=== METADANE ===\n"
                        f"{json.dumps(meta, ensure_ascii=False, indent=1)}", encoding="utf-8")
        print(f"  odpowiedź {attempt}: done_reason={meta.get('done_reason')}, tokenów wyjścia={meta.get('eval_count')} "
              f"(limit {meta.get('num_predict')}), tokenów promptu={meta.get('prompt_eval_count')} "
              f"(num_ctx {meta.get('num_ctx')}) — {path.name}", flush=True)
        if meta.get("done_reason") == "length":
            hard_stop(phase, f"{key}.options.num_predict", meta.get("num_predict"),
                      f"odpowiedź ucięta na limicie tokenów wyjścia ({meta.get('eval_count')}) — zwiększ num_predict "
                      f"(i num_ctx, jeśli trzeba); szczegóły w {path}")
        try:
            data = _parse(raw)
            problem = check(data) if check else None
            if not problem:
                return data
            last_error = problem
        except (ValueError, json.JSONDecodeError) as exc:
            last_error = f"not valid JSON ({exc})"
        ask = f"{prompt}\n\nYOUR PREVIOUS ANSWER WAS REJECTED: {last_error}. Answer again with the corrected JSON object only."
    hard_stop(phase, "odpowiedź modelu", str(log_dir),
              f"model dwa razy nie zwrócił poprawnej odpowiedzi (ostatni błąd: {last_error}) — szczegóły w plikach "
              f"{name}_1.txt / {name}_2.txt")
    return {}
