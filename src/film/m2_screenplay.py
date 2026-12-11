from __future__ import annotations

from src.film import screenplay, store

SYSTEM = """You are the first assistant director of a feature film. The screenplay is finished and approved, and for most
scenes the director has already written a shot list and the sound designer a sound sheet. Your job is to turn one scene
into the technical shot plan for an AI pipeline (one still image per shot, then image-to-video, then sound).
You execute the documents; you do not rewrite them. You never write, change, shorten or add spoken words: you only
point to the numbered dialogue items. You never add events, characters or shots that the documents do not contain.
Answer with one JSON object only."""


def items(rec: dict, max_words: int) -> list[dict]:
    out, a, d = [], 0, 0
    for e in rec["elements"]:
        if e["type"] == "dialog":
            for piece in screenplay.split_line(e["text"], max_words):
                d += 1
                out.append({"id": f"D{d}", "type": "dialog", "speaker": e["speaker"], "off": e["off"],
                            "parenthetical": e["parenthetical"], "text": piece})
        else:
            a += 1
            out.append({"id": f"A{a}", "type": e["type"], "text": e["text"]})
    return out


def scene_listing(its: list[dict]) -> str:
    lines = []
    for it in its:
        if it["type"] == "dialog":
            notes = "; ".join(x for x in (it["parenthetical"], "voice heard from off screen" if it["off"] else "") if x)
            lines.append(f'[{it["id"]}] {it["speaker"]}{f" ({notes})" if notes else ""}: "{it["text"]}"')
        else:
            lines.append(f'[{it["id"]}] {"TRANSITION: " if it["type"] == "transition" else ""}{it["text"]}')
    return "\n".join(lines)


def prompt(lang: str, ep: dict, world: dict, cast: list[dict], scene: dict, rec: dict, its: list[dict], prev: dict | None,
           cfg: dict, words_per_s: float) -> str:
    present = [c for c in cast if c["id"] in scene["characters"]]
    cast_lines = "\n".join(f"- {c['name']}" + (f" (in the screenplay also: {', '.join(c['aliases'])})" if c.get("aliases") else "")
                           + f": {c['description']}" for c in present) or "(no named characters)"
    block = lambda title, text, none: f"{title}:\n<<<\n{text}\n>>>" if text else f"{title}: {none}"
    shot_ids = screenplay.shot_ids(rec["shots_doc"])
    dialog_ids = [it["id"] for it in its if it["type"] == "dialog"]
    return f"""FILM: "{ep['title']}"
WORLD: {world.get('setting', '')}
LOOK (for image prompts): {world.get('look', '')}
{block("PRODUCTION DESIGN NOTES", world.get('design', ''), "(none)")}
{block("SOUND AND MUSIC NOTES", world.get('sound', ''), "(none)")}

{block("DIRECTOR'S NOTE FOR THIS PART OF THE FILM (shot list)", rec['shots_intro'], "(none)")}
{block("SOUND DESIGNER'S NOTE FOR THIS PART OF THE FILM", rec['sound_intro'], "(none)")}

PREVIOUS SCENE: {prev['title'] if prev else '(none — this is the first scene)'}

SCENE — screenplay, authoritative. Heading: {rec['heading']}
Numbered items, in story order (A = action / transition, D = one piece of spoken dialogue):
<<<
{scene_listing(its)}
>>>

{block("SHOT LIST OF THIS SCENE — follow it shot by shot", rec['shots_doc'], "(the director wrote no shot list for this scene: design the shots yourself, strictly from the numbered items above)")}

{block("SOUND SHEET OF THIS SCENE — follow it", rec['sound_doc'], "(no sound sheet for this scene: take the sounds from the action items and the sound notes above)")}

CHARACTERS OF THIS SCENE (use exactly these names in "characters"):
{cast_lines}

Return JSON:
{{
  "mood": "the emotional tone of the scene, a few words in {lang}",
  "music_prompt": "ENGLISH prompt for an instrumental music generator for this scene, built only from what the sound sheet and the sound notes say about its music (which theme, instruments, tempo, mood); one or two sentences, no vocals. EMPTY STRING when the sound sheet says the scene has no music",
  "shots": [
    {{
      "source_shot": "the shot number from the shot list that this shot executes (e.g. 2C); empty string when there is no shot list",
      "dialog": "the id of the ONE dialogue item spoken in this shot (e.g. D3), or null when nobody speaks",
      "covers": ["ids of the action items shown in this shot, e.g. A2"],
      "characters": ["names of the listed characters visible in the frame"],
      "face_visible": true,
      "emotion": "ENGLISH, how the dialogue item is delivered (use the screenplay's parenthetical and the situation), e.g. 'tired, quiet, slow'; empty when nobody speaks",
      "duration_s": 5,
      "visual": "what the viewer sees in this shot, 1-2 sentences in {lang}, taken from the shot list and the action items",
      "frame_prompt": "ENGLISH prompt for the single still image that opens this shot: shot size and lens feel from the shot list, who is in frame (listed characters BY NAME only, without describing face or clothes; unnamed extras described fully), pose and action, expression, the set with concrete details from the screenplay and the design notes, time of day, light and palette. 40-90 words.",
      "camera": "ENGLISH camera movement taken from the shot list ('Locked' = static): static | slow push-in | slow pull-back | pan left | pan right | tilt up | tilt down | tracking | handheld | crane down | drone glide",
      "fx": [{{"prompt": "ENGLISH description of one sound effect or ambience heard in this shot, from the sound sheet (ambience, foley, FX — never music, never speech)", "start_s": 0, "duration_s": 5}}]
    }}
  ]
}}
Rules:
- Dialogue: use every dialogue item ({', '.join(dialog_ids) if dialog_ids else 'this scene has none'}) EXACTLY ONCE, in ascending order, one item per shot. Never put spoken words in any field; only the id.
- {"Shot list: every listed shot (" + ", ".join(shot_ids) + ") must appear as source_shot at least once, in the order of the list. When a listed shot carries several dialogue items (for example a shot / reverse-shot exchange), make one shot per item and repeat the same source_shot, alternating the framing the list describes. Dialogue items the list does not mention stay where they happen in the story: give them to the listed shot that is running at that moment, or to the framing of the speaker used by the nearest listed shot. Do not invent framings the list does not suggest." if shot_ids else "Shots: one continuous take each — one framing, one main action; start with an establishing shot of the place; vary shot sizes; show every action item."}
- A speaker heard from off screen (V.O., radio, phone) is NOT in "characters" and "face_visible" is false. Otherwise prefer a framing where the speaker's face is visible ("face_visible": true), unless the shot list frames someone else.
- Every shot lasts between {cfg['min_shot_s']} and {cfg['max_shot_s']} seconds, never longer than {cfg['max_shot_s']} seconds. A listed shot that needs more time (a "long hold", a slow move) is split into two consecutive shots with the same source_shot. For a shot with dialogue the program sets the length from the recording; give (words / {words_per_s}) + 1.
- Every shot has at least one "fx" entry, taken from the sound sheet when there is one (ambience counts); fx times lie inside the shot. Where the sound sheet asks for silence, use only what it allows (e.g. breathing).
- Transitions and title cards (TRANSITION items) are part of the film: a title card is a shot of its own with the title text named in "visual" and "frame_prompt"."""


def checker(its: list[dict], shot_ids: list[str], cfg: dict):
    dialog_ids = [it["id"] for it in its if it["type"] == "dialog"]

    def check(d: dict) -> str | None:
        shots = d.get("shots")
        if not isinstance(shots, list) or not shots:
            return '"shots" must be a non-empty list'
        if not isinstance(d.get("music_prompt"), str):
            return '"music_prompt" must be a string (empty when the scene has no music)'
        used = []
        for n, s in enumerate(shots, 1):
            if not isinstance(s, dict):
                return f"shot {n} is not an object"
            for k in ("visual", "frame_prompt"):
                if not str(s.get(k) or "").strip():
                    return f'shot {n}: "{k}" is empty'
            try:
                dur = float(s.get("duration_s"))
            except (TypeError, ValueError):
                return f'shot {n}: "duration_s" must be a number'
            if dur > float(cfg["max_shot_s"]) + 0.01:
                return (f'shot {n} lasts {dur} s — no shot may be longer than {cfg["max_shot_s"]} s; split it into two shots '
                        f'with the same source_shot')
            ref = s.get("dialog")
            if ref not in (None, "", "null"):
                if ref not in dialog_ids:
                    return f'shot {n}: "dialog" is {ref!r} — it must be one of the dialogue ids or null'
                used.append(ref)
        if used != dialog_ids:
            missing = [x for x in dialog_ids if x not in used]
            twice = sorted({x for x in used if used.count(x) > 1})
            return ("the dialogue items must each be used exactly once and in ascending order"
                    + (f"; missing: {', '.join(missing)}" if missing else "")
                    + (f"; used more than once: {', '.join(twice)}" if twice else "")
                    + ("; the order is wrong" if not missing and not twice else ""))
        if shot_ids:
            got = [str(s.get("source_shot") or "").strip().upper() for s in shots]
            missing = [x for x in shot_ids if x not in got]
            if missing:
                return f"these shots of the shot list are missing (as source_shot): {', '.join(missing)}"
            unknown = sorted({x for x in got if x and x not in shot_ids})
            if unknown:
                return f'unknown source_shot values: {", ".join(unknown)} — allowed: {", ".join(shot_ids)}'
        return None
    return check


def raw_shots(result: dict, its: list[dict]) -> list[dict]:
    by_id = {it["id"]: it for it in its}
    out = []
    for s in result["shots"]:
        it = by_id.get(s.get("dialog")) if s.get("dialog") not in (None, "", "null") else None
        chars = [str(n) for n in s.get("characters") or []]
        if it and it["off"]:
            chars = [n for n in chars if store._plain(n) != store._plain(it["speaker"])]
        out.append({**s, "characters": chars, "speaker": it["speaker"] if it else None, "line": it["text"] if it else "",
                    "face_visible": bool(s.get("face_visible")) and bool(it) and not it["off"], "narration": "",
                    "source_shot": str(s.get("source_shot") or "").strip().upper(), "source_line": it["id"] if it else "",
                    "covers": [str(x) for x in s.get("covers") or [] if str(x) in by_id]})
    return out
