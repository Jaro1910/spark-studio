from __future__ import annotations

from datetime import datetime

from src.common.errors import hard_stop
from src.reklamy import common
from src.reklamy.episodes import read_artifact, read_form, write_artifact

PHASE = "K3"
AD_TYPES = ("broll", "presenter", "hybrid")

SYSTEM = (
    "You are a senior performance-ad strategist for short vertical video ads. "
    "Each candidate has exactly ONE promise and ONE reason to believe, and every "
    "part of the ad must serve that promise. The reason to believe MUST be built "
    "only from the CONFIRMED FACTS listed (reference their ids). Web research "
    "findings are context about the market and customers' language — never claims "
    "about the product. Respect forbidden words and legal notes. Candidates must "
    "differ in angle (audience, situation or benefit), not just wording. "
    "Write all fields in English. Respond with JSON only."
)

PROMPT = """PRODUCT: {name} ({category})
PRODUCT PROFILE (recognised from the episode data — context, not claims):
{profile}
USP (client): {usp}
OFFER: {offer}
FORBIDDEN WORDS: {forbidden}
REQUIRED CLAIMS: {claims}

CONFIRMED FACTS (the only allowed basis for claims):
{facts}

RESEARCH FINDINGS (context only):
{findings}

FORMAT: {duration} s vertical video for {platforms}
ALLOWED AD TYPES: {ad_types}
{style_note}
Propose {count} distinct candidates. Return JSON:
{{"candidates": [{{
  "angle": "<short name of the angle>",
  "audience": "<who exactly, in which situation>",
  "promise": "<the single promise, one sentence>",
  "reason_to_believe": "<why believe it, one sentence>",
  "rtb_fact_ids": ["f1"],
  "proof_fact_ids": ["f2"],
  "tone": "<tone of voice>",
  "ad_type": "broll|presenter|hybrid",
  "research_refs": ["w1"],
  "why": "<one sentence: why this angle should work>"
}}]}}"""


def allowed_ad_types(form: dict) -> list[str]:
    if form["ad_type"] != "auto":
        return [form["ad_type"]]
    if form["presenter"]["mode"] == "none":
        return ["broll"]
    return list(AD_TYPES)


def validate(cand: dict, fact_ids: set[str], finding_ids: set[str], ad_types: list[str]) -> list[str]:
    problems = []
    for key in ("angle", "audience", "promise", "reason_to_believe", "tone"):
        if not str(cand.get(key) or "").strip():
            problems.append(f"puste pole {key}")
    rtb = [x for x in cand.get("rtb_fact_ids") or [] if x in fact_ids]
    if not rtb:
        problems.append("reason_to_believe nie wskazuje żadnego potwierdzonego faktu")
    if cand.get("ad_type") not in ad_types:
        problems.append(f"ad_type {cand.get('ad_type')!r} niedozwolony (dozwolone: {ad_types})")
    cand["rtb_fact_ids"] = rtb
    cand["proof_fact_ids"] = [x for x in cand.get("proof_fact_ids") or [] if x in fact_ids]
    cand["research_refs"] = [x for x in cand.get("research_refs") or [] if x in finding_ids]
    return problems


def run(episode_id: str) -> dict:
    brief = common.require_ready(episode_id, PHASE)
    form = read_form(episode_id)
    facts = common.facts_with_ids(brief, confirmed_only=True)
    if not facts:
        hard_stop(PHASE, "brief.facts", None,
                  "brak potwierdzonych faktów — potwierdź fakty w K1 (tylko one mogą być podstawą twierdzeń)")

    try:
        dossier = read_artifact(episode_id, "dossier")
        findings = dossier.get("web_findings") or []
    except FileNotFoundError:
        findings = []
        print(f"[{PHASE}] brak dossier (K2 nie uruchomione) — strategia bez researchu", flush=True)

    p = form["product"]
    ad_types = allowed_ad_types(form)
    count = min(6, max(2, int(form["variants"]["angles"]) * 2))
    style_note = ""
    if form["sources"].get("examples") and brief.get("examples"):
        style_note = ("STYLE REFERENCES: the client provided example ads "
                      f"({', '.join(brief['examples'])}); their analysis arrives in a later phase.\n")
    prompt = PROMPT.format(
        name=p["name"], category=common.category(form, brief), profile=common.render_profile(brief),
        usp=p["usp"] or "-",
        offer=" / ".join(x for x in (p["price"], p["offer"]) if x) or "-",
        forbidden=", ".join(p["forbidden_words"]) or "-",
        claims="; ".join(p["claims_required"]) or "-",
        facts=common.render_facts(facts),
        findings="\n".join(f"- [{f['id']}] ({f['topic']}) {f['text']}" for f in findings[:40]) or "- (none)",
        duration=form["market"]["duration_s"], platforms=", ".join(form["market"]["platforms"]),
        ad_types=", ".join(ad_types), style_note=style_note, count=count,
    )
    print(f"[{PHASE}] strategia: {count} kandydatów, faktów potwierdzonych: {len(facts)}, "
          f"ustaleń z researchu: {len(findings)}, typy: {ad_types}", flush=True)
    data, raw = common.llm_or_dump(PHASE, episode_id, prompt, SYSTEM, "K3")

    fact_ids = {f["id"] for f in facts}
    finding_ids = {f["id"] for f in findings}
    candidates, dropped = [], []
    for cand in data.get("candidates") or []:
        problems = validate(cand, fact_ids, finding_ids, ad_types)
        if problems:
            dropped.append({"candidate": cand, "problems": problems})
            continue
        cand["id"] = f"c{len(candidates) + 1}"
        cand["production_status"] = "proposed"
        candidates.append(cand)
    if dropped:
        path = common.dump(episode_id, PHASE, raw)
        for d in dropped:
            print(f"[{PHASE}] odrzucony kandydat '{d['candidate'].get('angle', '?')}': "
                  f"{'; '.join(d['problems'])}", flush=True)
        print(f"[{PHASE}] surowa odpowiedź: {path}", flush=True)
    if not candidates:
        hard_stop(PHASE, "candidates", None, "żaden kandydat nie przeszedł walidacji — zobacz log wyżej")

    result = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "model": common.llm.model_name("ads_llm", common.model_for(episode_id, "K3")),
        "facts": facts,
        "candidates": candidates,
        "dropped": dropped,
    }
    write_artifact(episode_id, "candidates", result)
    print(f"[{PHASE}] OK — kandydatów: {len(candidates)} (odrzuconych: {len(dropped)}). "
          f"Zatwierdź wybranych w UI, zanim ruszy K4.", flush=True)
    for c in candidates:
        print(f"[{PHASE}]   {c['id']} [{c['ad_type']}] {c['angle']}: {c['promise']}", flush=True)
    return result


def main() -> None:
    common.phase_main(PHASE, run, "K3 — strategia (tryb Reklamy)")


if __name__ == "__main__":
    main()
