from __future__ import annotations

import json
from pathlib import Path

from src.common import llm_client
from src.common.config import load_config
from src.common.errors import hard_stop


def _parse(raw: str) -> dict:
    text = raw or ""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise ValueError("w odpowiedzi nie ma obiektu JSON" if text.strip() else "pusta odpowiedź")
    return json.loads(text[start:end + 1])


def ask_json(phase: str, key: str, system: str, prompt: str, log_dir: Path, name: str,
             episode_id: str | None = None) -> dict:
    log_dir.mkdir(parents=True, exist_ok=True)
    if episode_id:
        from src.reklamy import memory
        prompt = memory.block(episode_id, phase) + prompt
        opts = load_config()[key]["options"]
        need = (len(system) + len(prompt)) // 3 + int(opts.get("num_predict") or 0)
        if need > int(opts["num_ctx"]):
            hard_stop(phase, "reklamy_llm.options.num_ctx", opts["num_ctx"],
                      f"prompt z pamięcią odcinka nie mieści się w oknie modelu (~{need} tokenów z odpowiedzią) — "
                      f"zwiększ num_ctx albo zmniejsz reklamy_memory.max_chars")
    last_error = ""
    for attempt in (1, 2):
        raw = llm_client.generate(prompt=prompt, system=system, json_mode=False, config_key=key)
        meta = dict(llm_client.LAST_META)
        thinking = meta.pop("thinking", "")
        path = log_dir / f"{name}_{attempt}.txt"
        path.write_text(f"{system}\n\n=== PROMPT ===\n{prompt}\n\n=== MYSLENIE MODELU ===\n{thinking}\n\n"
                        f"=== ODPOWIEDZ ===\n{raw}\n\n=== METADANE OLLAMY ===\n"
                        f"{json.dumps(meta, ensure_ascii=False, indent=1)}", encoding="utf-8")
        print(f"  odpowiedź {attempt}: done_reason={meta.get('done_reason')}, tokenów wyjścia={meta.get('eval_count')} "
              f"(limit num_predict {meta.get('num_predict')}), tokenów promptu={meta.get('prompt_eval_count')} "
              f"(num_ctx {meta.get('num_ctx')}), myślenie {meta.get('thinking_chars')} zn., "
              f"odpowiedź {meta.get('response_chars')} zn. — {path.name}", flush=True)
        if meta.get("done_reason") == "length":
            hard_stop(phase, "reklamy_llm.options.num_predict", meta.get("num_predict"),
                      f"odpowiedź ucięta na limicie tokenów wyjścia ({meta.get('eval_count')}; myślenie modelu "
                      f"{meta.get('thinking_chars')} zn.) — zwiększ num_predict (i num_ctx, jeśli trzeba); "
                      f"szczegóły w {path}")
        try:
            return _parse(raw)
        except (ValueError, json.JSONDecodeError) as exc:
            last_error = str(exc)
            prompt = f"{prompt}\n\nYOUR PREVIOUS ANSWER WAS NOT VALID JSON ({exc}). Answer with the JSON object only."
    hard_stop(phase, "odpowiedź modelu", str(log_dir),
              f"model dwa razy nie zwrócił poprawnego JSON (ostatni błąd: {last_error}) — odpowiedź i myślenie "
              f"modelu w plikach {name}_1.txt / {name}_2.txt")
    return {}
