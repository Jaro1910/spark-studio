from __future__ import annotations

import hashlib
import re
from pathlib import Path

import yaml

HOOKS_PATH = Path(__file__).resolve().parent.parent.parent / "config" / "ads_hooks.yaml"
CATEGORIES = ("curiosity", "challenge", "mistake", "pov", "proof", "demo",
              "callout", "problem", "contrarian", "urgency")
NEEDS = ("", "number", "proof", "usage")

HEADER = """# config/ads_hooks.yaml — biblioteka formuł hooków (tryb "Reklamy", faza K4).
# Plik zapisany z UI (zakładka K4 · Biblioteka hooków). Opis pól:
#   id, name, category (curiosity|challenge|mistake|pov|proof|demo|callout|
#   problem|contrarian|urgency), pattern (opis mechanizmu dla modelu),
#   needs ("" | number | proof | usage), examples {język: [...]}, enabled.
# generic_openers {język: [...]} — otwarcia, których hook nie może używać.
"""


def load_library() -> dict:
    if not HOOKS_PATH.exists():
        return {"formulas": [], "generic_openers": {}}
    data = yaml.safe_load(HOOKS_PATH.read_text(encoding="utf-8")) or {}
    data.setdefault("formulas", [])
    data.setdefault("generic_openers", {})
    return data


def validate_library(data: dict) -> dict:
    formulas, seen = [], set()
    for f in data.get("formulas") or []:
        fid = re.sub(r"[^a-z0-9_]+", "_", str(f.get("id") or "").strip().lower()).strip("_")
        if not fid:
            raise ValueError("Formuła bez id.")
        if fid in seen:
            raise ValueError(f"Powtórzone id formuły: {fid}")
        seen.add(fid)
        if f.get("category") not in CATEGORIES:
            raise ValueError(f"{fid}: kategoria musi być jedną z {CATEGORIES}")
        if (f.get("needs") or "") not in NEEDS:
            raise ValueError(f"{fid}: needs musi być jednym z {NEEDS}")
        if not str(f.get("pattern") or "").strip():
            raise ValueError(f"{fid}: pusty opis mechanizmu (pattern)")
        examples = {str(lang): [str(x).strip() for x in (items or []) if str(x).strip()]
                    for lang, items in (f.get("examples") or {}).items()}
        formulas.append({"id": fid, "name": str(f.get("name") or fid).strip(),
                         "category": f["category"], "pattern": str(f["pattern"]).strip(),
                         "needs": f.get("needs") or "", "enabled": bool(f.get("enabled", True)),
                         "examples": {k: v for k, v in examples.items() if v}})
    openers = {str(lang): [str(x).strip().lower() for x in (items or []) if str(x).strip()]
               for lang, items in (data.get("generic_openers") or {}).items()}
    return {"formulas": formulas, "generic_openers": openers}


def save_library(data: dict) -> dict:
    clean = validate_library(data)
    body = yaml.safe_dump(clean, allow_unicode=True, sort_keys=False, width=110)
    tmp = HOOKS_PATH.with_suffix(".yaml.tmp")
    tmp.write_text(HEADER + "\n" + body, encoding="utf-8")
    tmp.replace(HOOKS_PATH)
    return clean


def available_needs(facts: list[dict]) -> set[str]:
    have = {""}
    if any(re.search(r"\d", f.get("text", "")) for f in facts):
        have.add("number")
    kinds = {f.get("kind") for f in facts}
    if kinds & {"proof", "review"}:
        have.add("proof")
    if kinds & {"usage", "benefit", "feature"}:
        have.add("usage")
    return have


def select_formulas(facts: list[dict], count: int, seed: str) -> list[dict]:
    lib = load_library()
    have = available_needs(facts)
    pool = [f for f in lib["formulas"] if f.get("enabled", True) and (f.get("needs") or "") in have]
    if not pool:
        return []
    digest = int(hashlib.sha256(seed.encode("utf-8")).hexdigest(), 16)
    offset = digest % len(pool)
    pool = pool[offset:] + pool[:offset]
    chosen, used_cats = [], set()
    for f in pool:
        if f["category"] not in used_cats:
            chosen.append(f)
            used_cats.add(f["category"])
        if len(chosen) == count:
            return chosen
    for f in pool:
        if f not in chosen:
            chosen.append(f)
        if len(chosen) == count:
            break
    return chosen


def render_for_prompt(formulas: list[dict], lang: str) -> str:
    lines = []
    for i, f in enumerate(formulas, start=1):
        examples = f.get("examples", {}).get(lang) or f.get("examples", {}).get("en") or []
        note = "" if f.get("examples", {}).get(lang) else " (English examples — transcreate, do not translate)"
        lines.append(f"- hook {i} = formula '{f['id']}' ({f['category']}): {f['pattern']}\n"
                     f"  examples{note}: " + " | ".join(f'"{e}"' for e in examples[:3]))
    return "\n".join(lines)


def generic_openers(lang: str) -> list[str]:
    lib = load_library()
    return [o.lower() for o in (lib.get("generic_openers") or {}).get(lang, [])]
