from __future__ import annotations

import argparse
import json
import re
import sys

from src.ads import ai, research, store
from src.common.errors import PipelineStopError, hard_stop

PHASE = "AD3"

SYSTEM = (
    "You are the strategist of an ad production team. You build an exact understanding of the "
    "product, the brand and the client's task from the client's materials. Facts about the product "
    "come ONLY from the materials — never from general knowledge, never from web research, never "
    "guessed. When something important is unknown, ask the client instead of assuming. Write in {lang}; "
    "evidence quoted from a material stays exactly as in the material. Respond with a JSON object only."
)

RESEARCH_PROMPT = """CLIENT'S TASK:
{task}

WHAT THE MATERIALS CONTAIN:
{digest}

Decide whether web research would help you understand the audience, how people talk about the
problem this product solves, or the market. Research can never provide facts about this product.
If it is not needed, say so. Return JSON:
{{"research_needed": true, "purpose": "<what you want to learn>", "queries": ["<search query>"]}}"""

UNDERSTAND_PROMPT = """CLIENT'S TASK:
{task}

BRAND COLOURS GIVEN BY THE CLIENT: {colors}

WHAT THE MATERIALS CONTAIN (material ids in brackets):
{digest}

CLIENT'S ANSWERS TO EARLIER QUESTIONS:
{answers}

WEB RESEARCH (context only — never a source of product facts):
{research}
{problems}
Build the understanding. Every claim about the product must list its sources: the material id and
the evidence — for text sources copy the exact fragment; for images and video describe what is seen
(with the time for video). Brand colours: use the client's colours if given, otherwise read them from
the materials and say from which one. Return JSON:
{{"product": {{"what_it_is": "", "brand": "", "names": [""], "how_it_works": "", "offer_and_price": ""}},
  "audience": "<who it is for>",
  "problem_it_solves": "",
  "claims": [{{"claim": "", "sources": [{{"material_id": "m01", "evidence": ""}}]}}],
  "visual_inventory": [{{"material_id": "m01", "what_it_gives_the_ad": ""}}],
  "not_shown": "<what the materials do not show or say that an ad might need>",
  "task_reading": {{"goal": "", "platforms": "", "formats": "", "languages": [""], "length": "",
                    "must_include": "", "must_avoid": "", "other": ""}},
  "brand": {{"tone": "", "colors": [{{"hex": "#RRGGBB", "source": ""}}], "website": "", "contact": ""}},
  "questions": [{{"question": "", "why": "", "blocking": false}}]}}"""


def _system() -> str:
    return SYSTEM.format(lang=ai.working_language())


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").lower()).strip()


def _fmt_t(s) -> str:
    try:
        return f"{float(s):.1f}"
    except (TypeError, ValueError):
        return "?"


def digest(episode_id: str, task: dict) -> str:
    out = []
    for m in task["materials"]:
        rec = store.read_recognition(episode_id, m["id"]) or {}
        res, facts = rec.get("result") or {}, rec.get("facts") or {}
        name = m.get("original_name") or m.get("url")
        head = f"[{m['id']}] {m['kind']} \"{name}\"" + (f" — client's note: {m['note']}" if m.get("note") else "")
        lines = [head]
        if m["kind"] == "image":
            for key in ("what_it_shows", "product", "visible_text", "people", "setting", "quality", "role_for_ad",
                        "reference_notes"):
                if res.get(key):
                    lines.append(f"  {key}: {res[key]}")
            lines.append(f"  usable_as_product_reference: {res.get('usable_as_product_reference')}")
            if facts.get("colors"):
                lines.append("  dominant colours: " + ", ".join(f"{c['hex']} ({c['share']:.0%})" for c in facts["colors"]))
        elif m["kind"] == "video":
            lines.append(f"  duration: {facts.get('duration')} s; summary: {res.get('summary', '')}")
            for e in res.get("events") or []:
                lines.append(f"  {_fmt_t(e.get('start'))}-{_fmt_t(e.get('end'))} s: {e.get('what_happens', '')}"
                             f" | product visible: {e.get('product_visible')} | demonstrates: "
                             f"{e.get('what_it_demonstrates') or '-'} | usable: {e.get('usable_for_ad')}"
                             + (f" | {e['notes']}" if e.get("notes") else ""))
            for s in ((facts.get("transcript") or {}).get("segments") or []):
                lines.append(f"  speech {_fmt_t(s['start'])}-{_fmt_t(s['end'])} s: {s['text']}")
            for key in ("quality", "role_for_ad"):
                if res.get(key):
                    lines.append(f"  {key}: {res[key]}")
        elif m["kind"] == "audio":
            lines.append(f"  duration: {facts.get('duration')} s; language: {facts.get('language')}")
            lines.append(f"  transcript: {res.get('transcript') or '(no speech)'}")
        else:
            lines.append(f"  title: {facts.get('title') or '-'}; summary: {res.get('summary', '')}")
            if res.get("names"):
                lines.append("  names: " + ", ".join(res["names"]))
            for c in res.get("claims") or []:
                lines.append(f"  claim: {c.get('claim')} — quote: \"{c.get('quote')}\"")
            if res.get("other_useful"):
                lines.append(f"  other: {res['other_useful']}")
        out.append("\n".join(lines))
    return "\n\n".join(out)


def _source_text(episode_id: str, m: dict) -> tuple[str, str]:
    rec = store.read_recognition(episode_id, m["id"]) or {}
    if m["kind"] in ("document", "url"):
        path = store.recognition_dir(episode_id, m["id"]) / "text.txt"
        return (path.read_text(encoding="utf-8") if path.is_file() else ""), "text"
    if m["kind"] == "audio":
        return (rec.get("result") or {}).get("transcript", ""), "text"
    if m["kind"] == "video":
        return ((rec.get("facts") or {}).get("transcript") or {}).get("text", ""), "visual"
    return (rec.get("result") or {}).get("visible_text", ""), "visual"


def verify_claims(episode_id: str, task: dict, claims: list) -> tuple[list[dict], list[str]]:
    by_id = {m["id"]: m for m in task["materials"]}
    texts = {mid: _source_text(episode_id, m) for mid, m in by_id.items()}
    out, problems = [], []
    for i, c in enumerate(claims or [], start=1):
        claim = str(c.get("claim") or "").strip()
        if not claim:
            continue
        sources = []
        for s in c.get("sources") or []:
            mid, ev = str(s.get("material_id") or "").strip(), str(s.get("evidence") or "").strip()
            if mid not in by_id:
                problems.append(f"claim \"{claim}\" cites material \"{mid}\" which does not exist")
                continue
            text, kind = texts[mid]
            if ev and _norm(ev) in _norm(text):
                check = "text_ok"
            elif kind == "text":
                check = "text_missing"
                problems.append(f"claim \"{claim}\": the evidence is not found word for word in {mid}")
            else:
                check = "visual"
            sources.append({"material_id": mid, "evidence": ev, "check": check})
        if not sources:
            problems.append(f"claim \"{claim}\" has no valid source")
        out.append({"id": f"c{i:02d}", "claim": claim, "sources": sources})
    return out, problems


def _research(episode_id: str, task: dict, dig: str, fresh: bool, previous: dict | None) -> dict:
    if previous and previous.get("research") and not fresh:
        print(f"[{PHASE}] research: używam wyników poprzedniego researchu", flush=True)
        return previous["research"]
    decision = ai.ask_json("llm", RESEARCH_PROMPT.format(task=task["task"] or "-", digest=dig), _system(),
                           episode_id=episode_id, tag="research_decision", phase=PHASE)
    if not decision.get("research_needed") or not decision.get("queries"):
        print(f"[{PHASE}] research: model uznał, że nie jest potrzebny", flush=True)
        return {"needed": False, "purpose": decision.get("purpose", ""), "queries": [], "findings": [],
                "errors": [], "done_at": store.now()}
    purpose = str(decision.get("purpose") or "")
    print(f"[{PHASE}] research: {purpose} | zapytań: {len(decision['queries'])}", flush=True)
    result = research.run(episode_id, purpose, decision["queries"], _system())
    result["needed"] = True
    d = store.episode_dir(episode_id) / "research"
    d.mkdir(parents=True, exist_ok=True)
    (d / "results.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def run(episode_id: str, fresh_research: bool = False) -> dict:
    task = store.read_task(episode_id)
    if not store.approved_stage(task, "recognition"):
        hard_stop(PHASE, "karta 2", None, "najpierw zatwierdź rozpoznanie materiałów (karta 2)")
    previous = store.read_artifact(episode_id, "understanding")
    answered = list((previous or {}).get("answered") or [])
    for q in (previous or {}).get("questions") or []:
        if str(q.get("answer") or "").strip():
            answered.append({"question": q["question"], "answer": q["answer"].strip()})

    dig = digest(episode_id, task)
    print(f"[{PHASE}] model: {ai.model_name('llm', episode_id)} | materiałów: {len(task['materials'])} | "
          f"odpowiedzi na pytania: {len(answered)}", flush=True)
    res = _research(episode_id, task, dig, fresh_research, previous)
    research_text = "\n".join(f"- {f['finding']} (source: {f['url']})" for f in res.get("findings") or []) or "(none)"
    answers_text = "\n".join(f"- Q: {a['question']}\n  A: {a['answer']}" for a in answered) or "(none)"

    problems_text = ""
    for attempt in (1, 2):
        data = ai.ask_json("llm", UNDERSTAND_PROMPT.format(
            task=task["task"] or "-", colors=", ".join(task["colors"]) or "(none given)", digest=dig,
            answers=answers_text, research=research_text, problems=problems_text),
            _system(), episode_id=episode_id, tag=f"understanding{attempt}", phase=PHASE)
        claims, problems = verify_claims(episode_id, task, data.get("claims"))
        if not problems:
            break
        print(f"[{PHASE}] problemy ze źródłami twierdzeń ({len(problems)}) — model poprawia", flush=True)
        problems_text = ("\nPROBLEMS IN YOUR PREVIOUS ANSWER — fix them (correct the source, copy the evidence "
                         "exactly, or drop the claim):\n" + "\n".join(f"- {p}" for p in problems) + "\n")

    material_ids = {m["id"] for m in task["materials"]}
    understanding = {
        "generated_at": store.now(), "model": ai.model_name("llm", episode_id),
        "product": data.get("product") or {}, "audience": data.get("audience", ""),
        "problem_it_solves": data.get("problem_it_solves", ""), "claims": claims,
        "visual_inventory": [v for v in data.get("visual_inventory") or [] if v.get("material_id") in material_ids],
        "not_shown": data.get("not_shown", ""), "task_reading": data.get("task_reading") or {},
        "brand": data.get("brand") or {},
        "questions": [{"question": str(q.get("question") or "").strip(), "why": q.get("why", ""),
                       "blocking": bool(q.get("blocking")), "answer": ""}
                      for q in data.get("questions") or [] if str(q.get("question") or "").strip()],
        "answered": answered, "research": res, "open_problems": problems,
    }
    store.write_artifact(episode_id, "understanding", understanding)
    store.clear_from(episode_id, "understanding")
    unverified = sum(1 for c in claims for s in c["sources"] if s["check"] != "text_ok")
    print(f"[{PHASE}] OK — twierdzeń: {len(claims)} (dowód do sprawdzenia przez Ciebie: {unverified}), "
          f"pytań: {len(understanding['questions'])}, nierozwiązanych problemów: {len(problems)}", flush=True)
    return understanding


def main() -> None:
    parser = argparse.ArgumentParser(description="Reklamy — karta 3: zrozumienie")
    parser.add_argument("episode_id")
    parser.add_argument("--research", action="store_true", help="nowy research zamiast poprzedniego")
    args = parser.parse_args()
    try:
        run(args.episode_id, args.research)
    except PipelineStopError as exc:
        print(str(exc), flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
