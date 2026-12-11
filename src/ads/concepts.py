from __future__ import annotations

import argparse
import json
import sys

from src.ads import ai, library, store
from src.common.config import load_config
from src.common.errors import PipelineStopError, hard_stop

PHASE = "AD4"

SYSTEM = (
    "You are the creative director of an ad production team. You invent the ad: the story, the "
    "environment, the people, the tone, the ending and the call to action — freely and specifically for "
    "this product and this audience. The only thing you may not invent is facts about the product: "
    "anything the ad says or shows about what the product is or does must come from the listed claims. "
    "Write concepts in {lang}; write hooks in the language(s) the ad will be made in. "
    "Respond with a JSON object only."
)

CONCEPT_SCHEMA = """{{"title": "", "idea": "<the concept in one sentence>", "why_it_works": "<for this audience>",
  "story": "<how the ad unfolds from the first second to the end, in words>",
  "visual_world": {{"places": "", "set_design": "", "time_of_day": "", "light": "", "palette": "", "image_style": ""}},
  "cast": [{{"role": "", "description": "<concrete look: age, appearance, clothes, manner>"}}],
  "voice": "<who speaks, how, in which language — or no voice>",
  "music_and_sound": "",
  "cta": {{"idea": "<how the ad ends and what the viewer is asked to do>",
          "brand_elements": "<which logo, product, website, offer appear — only from the materials>"}},
  "claims_used": ["c01"],
  "uses_materials": ["m01"],
  "length_and_formats": "<length and formats right for the task, and why>",
  "hooks": [{{"language": "", "spoken": "", "on_screen": "", "visual": "<what is seen in the first seconds>",
             "why": ""}}]}}"""

CONTEXT = """CLIENT'S TASK:
{task}

WHAT WE KNOW (card 3, approved by the client):
{understanding}

WHAT THE PRODUCTION TOOLS CAN DO (plan only what they can make):
{capabilities}

EXAMPLES OF GOOD HOOKS — from other, invented products. They show the QUALITY expected: concrete,
instantly understandable, something is seen or happens. Never reuse their topic or wording:
{hooks}
"""

NEW_PROMPT = CONTEXT + """{existing}{direction}{problems}
Propose ad concepts for this product. Make as many as you consider genuinely different and worth
making — each must differ in idea, not just in wording. Return JSON:
{{"concepts": [""" + CONCEPT_SCHEMA + """]}}"""

REDO_PROMPT = CONTEXT + """CONCEPT TO REWRITE:
{concept}
{review}{direction}{problems}
Rewrite this concept. Keep what works; fix what the notes point out. Return JSON:
{{"concept": """ + CONCEPT_SCHEMA + """}}"""

CRITIC_SYSTEM = (
    "You are a demanding ad critic. You read ad concepts as a viewer scrolling a feed and as an editor. "
    "You judge honestly and concretely; you do not rewrite the concepts. Write in {lang}. "
    "Respond with a JSON object only."
)

CRITIC_PROMPT = """CLIENT'S TASK:
{task}

CLAIMS ABOUT THE PRODUCT THAT THE AD MAY USE (nothing else about the product is known to be true):
{claims}

WHAT THE PRODUCTION TOOLS CAN DO:
{capabilities}

EXAMPLES OF GOOD HOOKS (quality reference only):
{hooks}

CONCEPTS:
{concepts}

Review every concept:
- hooks: for each hook — would a viewer who knows nothing about the product understand within the
  first seconds what this is about and have a reason to keep watching? Vague, abstract, puzzling or
  meaningless lines fail.
- facts: does the concept say or show anything about the product beyond the claims above?
- feasibility: can the tools make it as described?
- distinct: is it genuinely different from the other concepts?
Verdict "revise" if anything needs fixing. Return JSON:
{{"reviews": [{{"concept_id": "k01", "verdict": "ok|revise", "hooks": [{{"index": 1, "pass": true, "reason": ""}}],
  "facts": "", "feasibility": "", "distinct": "", "notes": [""]}}]}}"""


def _lang() -> str:
    return ai.working_language()


def understanding_text(u: dict) -> str:
    p = u.get("product") or {}
    lines = [f"Product: {p.get('what_it_is', '')}", f"Brand: {p.get('brand', '')}",
             f"Names: {', '.join(p.get('names') or [])}", f"How it works: {p.get('how_it_works', '')}",
             f"Offer and price: {p.get('offer_and_price', '')}", f"Audience: {u.get('audience', '')}",
             f"Problem it solves: {u.get('problem_it_solves', '')}", "Claims about the product (ids):"]
    lines += [f"  {c['id']}: {c['claim']}" for c in u.get("claims") or []]
    lines.append("What the materials give the ad visually:")
    lines += [f"  {v.get('material_id')}: {v.get('what_it_gives_the_ad', '')}" for v in u.get("visual_inventory") or []]
    lines.append(f"Not shown in the materials: {u.get('not_shown', '')}")
    lines.append("Task reading: " + json.dumps(u.get("task_reading") or {}, ensure_ascii=False))
    lines.append("Brand: " + json.dumps(u.get("brand") or {}, ensure_ascii=False))
    answered = list(u.get("answered") or [])
    answered += [{"question": q["question"], "answer": q["answer"]} for q in u.get("questions") or [] if q.get("answer")]
    if answered:
        lines.append("Client's answers:")
        lines += [f"  Q: {a['question']} A: {a['answer']}" for a in answered]
    findings = (u.get("research") or {}).get("findings") or []
    if findings:
        lines.append("Web research (context about the audience and market, not product facts):")
        lines += [f"  - {f['finding']}" for f in findings]
    return "\n".join(lines)


def _context(task: dict, u: dict) -> dict:
    return {"task": task["task"] or "-", "understanding": understanding_text(u),
            "capabilities": library.capabilities_text(), "hooks": library.hook_examples_text()}


def _check(concept: dict, claim_ids: set, material_ids: set) -> list[str]:
    title = concept.get("title") or "?"
    problems = [f"concept \"{title}\" uses claim \"{c}\" which does not exist"
                for c in concept.get("claims_used") or [] if c not in claim_ids]
    problems += [f"concept \"{title}\" uses material \"{m}\" which does not exist"
                 for m in concept.get("uses_materials") or [] if m not in material_ids]
    if not [h for h in concept.get("hooks") or [] if str(h.get("spoken") or h.get("on_screen") or "").strip()]:
        problems.append(f"concept \"{title}\" has no hook")
    return problems


def _problems_text(problems: list[str]) -> str:
    if not problems:
        return ""
    return ("\nPROBLEMS IN YOUR PREVIOUS ANSWER — fix them:\n" + "\n".join(f"- {p}" for p in problems) + "\n")


def _next_ids(existing: list[dict], n: int) -> list[str]:
    nums = [int(c["id"][1:]) for c in existing if str(c.get("id", "")).startswith("k") and c["id"][1:].isdigit()]
    start = (max(nums) + 1) if nums else 1
    return [f"k{i:02d}" for i in range(start, start + n)]


def generate(episode_id: str, task: dict, u: dict, existing: list[dict], direction: str) -> list[dict]:
    claim_ids = {c["id"] for c in u.get("claims") or []}
    material_ids = {m["id"] for m in task["materials"]}
    existing_text = ""
    if existing:
        existing_text = ("\nCONCEPTS THAT ALREADY EXIST — yours must be different from all of them:\n"
                         + "\n".join(f"- {c.get('title')}: {c.get('idea')}" for c in existing) + "\n")
    direction_text = f"\nCLIENT'S DIRECTION: {direction}\n" if direction else ""
    problems: list[str] = []
    concepts: list[dict] = []
    for attempt in (1, 2):
        data = ai.ask_json("llm", NEW_PROMPT.format(**_context(task, u), existing=existing_text,
                                                    direction=direction_text, problems=_problems_text(problems)),
                           SYSTEM.format(lang=_lang()), episode_id=episode_id, tag=f"concepts{attempt}", phase=PHASE)
        concepts = [c for c in data.get("concepts") or [] if isinstance(c, dict) and c.get("idea")]
        problems = [p for c in concepts for p in _check(c, claim_ids, material_ids)]
        if concepts and not problems:
            break
        if not concepts:
            problems = ["no concept was returned"]
        print(f"[{PHASE}] problemy w koncepcjach ({len(problems)}) — model poprawia", flush=True)
    if not concepts:
        hard_stop(PHASE, "koncepcje", None, "model nie zwrócił żadnej koncepcji")
    for cid, c in zip(_next_ids(existing, len(concepts)), concepts):
        c["id"] = cid
        c["selected"] = False
        c["problems"] = _check(c, claim_ids, material_ids)
    return concepts


def rewrite(episode_id: str, task: dict, u: dict, concept: dict, review: dict | None, direction: str) -> dict:
    claim_ids = {c["id"] for c in u.get("claims") or []}
    material_ids = {m["id"] for m in task["materials"]}
    body = {k: v for k, v in concept.items() if k not in ("id", "selected", "review", "problems", "history")}
    review_text = f"\nCRITIC'S REVIEW:\n{json.dumps(review, ensure_ascii=False)}\n" if review else ""
    direction_text = f"\nCLIENT'S DIRECTION: {direction}\n" if direction else ""
    problems: list[str] = []
    new = body
    for attempt in (1, 2):
        data = ai.ask_json("llm", REDO_PROMPT.format(**_context(task, u), concept=json.dumps(body, ensure_ascii=False),
                                                     review=review_text, direction=direction_text,
                                                     problems=_problems_text(problems)),
                           SYSTEM.format(lang=_lang()), episode_id=episode_id, tag=f"redo_{concept['id']}", phase=PHASE)
        new = data.get("concept") if isinstance(data.get("concept"), dict) else data
        problems = _check(new, claim_ids, material_ids)
        if not problems:
            break
    history = list(concept.get("history") or [])
    history.append({"at": store.now(), "previous": body, "review": review, "direction": direction or None})
    return {**new, "id": concept["id"], "selected": concept.get("selected", False),
            "problems": problems, "history": history[-5:]}


def critique(episode_id: str, task: dict, u: dict, concepts: list[dict]) -> dict[str, dict]:
    claims = "\n".join(f"  {c['id']}: {c['claim']}" for c in u.get("claims") or []) or "  (none)"
    listing = json.dumps([{k: v for k, v in c.items() if k not in ("selected", "review", "problems", "history")}
                          for c in concepts], ensure_ascii=False, indent=1)
    data = ai.ask_json("critic", CRITIC_PROMPT.format(task=task["task"] or "-", claims=claims,
                                                      capabilities=library.capabilities_text(),
                                                      hooks=library.hook_examples_text(), concepts=listing),
                       CRITIC_SYSTEM.format(lang=_lang()), episode_id=episode_id, tag="critic", phase=PHASE)
    reviews = {}
    for r in data.get("reviews") or []:
        if isinstance(r, dict) and r.get("concept_id"):
            r["at"] = store.now()
            reviews[str(r["concept_id"])] = r
    return reviews


def _needs_revision(review: dict | None) -> bool:
    if not review:
        return False
    return review.get("verdict") == "revise" or any(h.get("pass") is False for h in review.get("hooks") or [])


def review_loop(episode_id: str, task: dict, u: dict, all_concepts: list[dict], target_ids: list[str]) -> None:
    rounds = int(load_config()["ads_llm"].get("critic_rounds", 1))
    by_id = {c["id"]: c for c in all_concepts}
    for rnd in range(rounds + 1):
        targets = [by_id[i] for i in target_ids]
        reviews = critique(episode_id, task, u, targets)
        for c in targets:
            c["review"] = reviews.get(c["id"])
            verdict = (c["review"] or {}).get("verdict", "brak recenzji")
            failed = sum(1 for h in (c["review"] or {}).get("hooks") or [] if h.get("pass") is False)
            print(f"[{PHASE}] krytyk {c['id']} „{c.get('title')}”: {verdict}, odrzucone hooki: {failed}", flush=True)
        if rnd == rounds:
            break
        to_fix = [c for c in targets if _needs_revision(c["review"])]
        if not to_fix:
            break
        for c in to_fix:
            print(f"[{PHASE}] autor poprawia {c['id']}", flush=True)
            fixed = rewrite(episode_id, task, u, c, c["review"], "")
            c.clear()
            c.update(fixed)


def run(episode_id: str, more: bool = False, redo: str | None = None, direction: str = "") -> dict:
    task = store.read_task(episode_id)
    if not store.approved_stage(task, "understanding"):
        hard_stop(PHASE, "karta 3", None, "najpierw zatwierdź kartę Zrozumienie")
    u = store.read_artifact(episode_id, "understanding")
    current = store.read_artifact(episode_id, "concepts") or {"concepts": []}
    concepts = list(current.get("concepts") or [])
    print(f"[{PHASE}] twórca: {ai.model_name('llm', episode_id)} | krytyk: {ai.model_name('critic', episode_id)}",
          flush=True)

    if redo:
        match = [c for c in concepts if c["id"] == redo]
        if not match:
            hard_stop(PHASE, "--redo", redo, "nie ma takiej koncepcji")
        print(f"[{PHASE}] przepisuję {redo}" + (f" — kierunek: {direction}" if direction else ""), flush=True)
        fixed = rewrite(episode_id, task, u, match[0], match[0].get("review"), direction)
        match[0].clear()
        match[0].update(fixed)
        targets = [redo]
    elif more:
        new = generate(episode_id, task, u, concepts, direction)
        concepts += new
        targets = [c["id"] for c in new]
    else:
        concepts = generate(episode_id, task, u, [], direction)
        targets = [c["id"] for c in concepts]
    print(f"[{PHASE}] koncepcji do recenzji: {len(targets)}", flush=True)
    review_loop(episode_id, task, u, concepts, targets)

    result = {"generated_at": store.now(), "model": ai.model_name("llm", episode_id),
              "critic_model": ai.model_name("critic", episode_id), "concepts": concepts}
    store.write_artifact(episode_id, "concepts", result)
    store.clear_from(episode_id, "concepts")
    for c in concepts:
        print(f"[{PHASE}] {c['id']} „{c.get('title')}” — {c.get('idea')}", flush=True)
    print(f"[{PHASE}] OK — koncepcji: {len(concepts)}. Wybierz w UI, które realizujemy.", flush=True)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Reklamy — karta 4: koncepcje")
    parser.add_argument("episode_id")
    parser.add_argument("--more", action="store_true", help="dodatkowe koncepcje, inne niż obecne")
    parser.add_argument("--redo", help="id koncepcji do przepisania")
    parser.add_argument("--direction", default="", help="kierunek od klienta")
    args = parser.parse_args()
    try:
        run(args.episode_id, args.more, args.redo, args.direction)
    except PipelineStopError as exc:
        print(str(exc), flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
