from __future__ import annotations

from datetime import datetime

from src.common.errors import hard_stop
from src.reklamy import common
from src.reklamy.episodes import read_artifact, read_form, write_artifact

PHASE = "K5"
PURPOSES = ("hook", "promise", "proof", "demo", "benefit", "cta")
TYPES = ("i2v", "s2v", "card", "footage")

SYSTEM = (
    "You are a director of short vertical video ads made with AI video (one "
    "image-to-video clip of up to 5 seconds per shot). The shots are already cut; "
    "you design the picture of each given shot. Each shot has ONE simple motion and "
    "a slow camera — no complex hand-product interactions, no readable text on "
    "objects. The first shot MUST show the product (use a product photo alias). "
    "Show, don't tell: at least one shot demonstrates the product or its proof. "
    "presenter_speaks is true ONLY if a presenter says this shot's line to the "
    "camera (otherwise the voice is off-screen; people may appear but do not talk). "
    "A presenter shot NEVER contains the product: set product to none there — the "
    "product is shown in other shots (photo alias or real footage). One generated "
    "frame can faithfully keep only ONE reference: either the presenter's face or "
    "the product. "
    "Describe start frames concretely: setting, light, composition, where the "
    "product sits. REAL FOOTAGE (aliases F1, F2…) is the client's own video of the "
    "product in use: prefer it for demonstration and proof shots (hands using the "
    "product, the visible result) and pick a segment at least as long as the shot. "
    "Scenes, settings and people must fit the PRODUCT PROFILE — this product's own "
    "world, not a generic one. Write in English. "
    "Respond with JSON only."
)

PROMPT = """AD: {duration} s, format {fmt}, platforms: {platforms}
AD TYPE: {ad_type}   PRESENTER AVAILABLE: {presenter}
PROMISE: {promise}

PRODUCT: {name}
PRODUCT PROFILE (recognised from the episode data):
{profile}

PRODUCT PHOTOS (use the alias in "product", or "none"):
{photos}

REAL FOOTAGE SEGMENTS (use the alias in "footage", or "none"):
{footage}

SHOTS (already cut — design the picture for EACH of them, keep the ids):
{shots}
{feedback}
Return JSON:
{{"shots": [{{
  "shot": "S1",
  "purpose": "hook|promise|proof|demo|benefit",
  "presenter_speaks": false,
  "start_frame": "<concrete description of the first frame>",
  "product": "P1|none",
  "footage": "F1|none",
  "camera": "<one slow camera move or static>",
  "action": "<one simple motion>"
}}]}}"""


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def line_seconds(script: dict, audio: dict | None = None) -> dict[str, float]:
    wps = common.words_per_second(script["lang"])
    pause = float(common.rules().get("line_pause_s", 0.3))
    measured = (((audio or {}).get("scripts") or {}).get(script.get("id"), {}) or {}).get("lines") or {}

    def sec(line_id: str, text: str) -> float:
        m = measured.get(line_id)
        if m and m.get("text") == text:
            return float(m["duration_s"]) + pause
        return common.words(text) / wps + pause

    est = {}
    hooks = script.get("hooks") or []
    est["hook"] = max((sec(h["id"], h["spoken"]) for h in hooks), default=0.0)
    for b in script.get("body") or []:
        est[b["id"]] = sec(b["id"], b["spoken"])
    cta = (script.get("cta") or {}).get("spoken", "")
    est["cta"] = sec("cta", cta)
    return est


def load_audio(episode_id: str) -> dict | None:
    from src.reklamy.episodes import read_artifact
    try:
        return read_artifact(episode_id, "audio")
    except FileNotFoundError:
        return None


def assign_durations(shots: list[dict], script: dict, audio: dict | None = None) -> None:
    r = common.rules()
    est = line_seconds(script, audio)
    for shot in shots:
        seconds = sum(est.get(lid, 0.0) for lid in shot.get("lines") or [])
        if shot["type"] == "card":
            seconds = max(seconds, float(r.get("card_min_s", 2.5)))
        shot["duration_s"] = round(max(seconds, float(r.get("shot_min_s", 1.5))), 2)


def footage_segments(episode_id: str) -> dict[str, dict]:
    from src.reklamy.episodes import read_artifact
    try:
        videos = read_artifact(episode_id, "footage").get("videos") or []
    except FileNotFoundError:
        return {}
    out = {}
    for v in videos:
        for s in v.get("segments") or []:
            if s.get("usable"):
                out[s["id"]] = {**s, "video": v["file"]}
    return out


def check_storyboard(board: dict, script: dict, form: dict,
                     segments: dict[str, dict] | None = None) -> list[dict]:
    segments = segments or {}
    r = common.rules()
    shots = board.get("shots") or []
    issues: list[dict] = []

    def add(level: str, shot_id: str, message: str) -> None:
        issues.append({"level": level, "shot_id": shot_id, "message": message, "by": "rules"})

    if not shots:
        add("error", "", "Brak ujęć.")
        return issues
    hook_max = float(r.get("hook_max_s", 3))
    if "hook" not in (shots[0].get("lines") or []):
        add("error", shots[0]["id"], "Pierwsze ujęcie musi zawierać hook.")
    elif shots[0]["duration_s"] > hook_max + 0.01:
        add("error", shots[0]["id"], f"Ujęcie hooka trwa {shots[0]['duration_s']} s (limit {hook_max} s).")

    t, product_at = 0.0, None
    photos = {p["file"] for p in form.get("photos") or []}
    for shot in shots:
        if shot["type"] == "footage":
            seg = segments.get((shot.get("footage") or {}).get("segment", ""))
            if not seg:
                add("error", shot["id"], "Ujęcie z nagrania bez istniejącego fragmentu (KV).")
            else:
                if seg["duration"] + 0.05 < shot["duration_s"]:
                    add("error", shot["id"], f"Fragment nagrania ma {seg['duration']} s, a ujęcie "
                                             f"{shot['duration_s']} s — wybierz dłuższy fragment.")
                if seg.get("product_visible") and product_at is None:
                    product_at = t
        elif shot.get("product_photo"):
            if shot["product_photo"] not in photos:
                add("error", shot["id"], f"Nieznane zdjęcie produktu: {shot['product_photo']}.")
            elif product_at is None:
                product_at = t
        t += shot["duration_s"]
    by_s = float(r.get("product_visible_by_s", 3))
    if product_at is None:
        add("error", "", "Produkt nie pojawia się w żadnym ujęciu (brak zdjęcia produktu ani nagrania z produktem).")
    elif product_at > by_s:
        add("error", "", f"Produkt pojawia się dopiero w {product_at:.1f} s (limit {by_s} s).")

    last = shots[-1]
    if last["type"] != "card" or "cta" not in (last.get("lines") or []):
        add("error", last["id"], "Ostatnie ujęcie musi być planszą CTA (type card, linia cta).")

    expected = ["hook"] + [b["id"] for b in script.get("body") or []] + ["cta"]
    used = [lid for s in shots for lid in s.get("lines") or []]
    for lid in expected:
        n = used.count(lid)
        if n == 0:
            add("error", "", f"Linia {lid} nie jest przypisana do żadnego ujęcia.")
        elif n > 1:
            add("error", "", f"Linia {lid} przypisana {n} razy.")
    for lid in set(used) - set(expected):
        add("error", "", f"Nieznana linia {lid}.")

    presenter_ok = form["presenter"]["mode"] != "none"
    shot_max = float(r.get("shot_max_s", 5))
    for shot in shots:
        if shot["type"] not in TYPES:
            add("error", shot["id"], f"Nieznany typ {shot['type']!r}.")
        if shot["type"] == "s2v":
            if shot.get("product_photo"):
                add("error", shot["id"], "Ujęcie s2v z produktem — jedna klatka utrzyma wiernie tylko twarz "
                                         "ALBO produkt. Usuń produkt z tego ujęcia i pokaż go w osobnym "
                                         "(zdjęcie produktu albo nagranie z KV).")
            if not presenter_ok:
                add("error", shot["id"], "Ujęcie s2v wymaga prezentera (w K0 prezenter = brak).")
            if not shot.get("lines"):
                add("error", shot["id"], "Ujęcie s2v bez kwestii — zmień na i2v.")
        if shot["type"] in ("i2v", "s2v") and shot["duration_s"] > shot_max + 0.01:
            add("error", shot["id"], f"Ujęcie trwa {shot['duration_s']} s — maks. {shot_max} s "
                                     "(jeden klip WAN); podziel linie na dwa ujęcia.")

    duration = float(form["market"]["duration_s"])
    board["total_s"] = round(t, 2)
    if t > duration + 0.01:
        add("error", "", f"Reklama trwa {t:.1f} s — przekracza limit {duration:.0f} s z K0; "
                         "skróć skrypt w K4 albo podnieś limit.")
    return issues


def segment_shots(script: dict) -> list[dict]:
    est = line_seconds(script)
    cut_max = float(common.rules().get("cut_max_s", 4))
    shots = [{"lines": ["hook"], "purpose": "hook", "type": "i2v"}]
    group, group_s = [], 0.0
    for b in script.get("body") or []:
        sec = est.get(b["id"], 0.0)
        if group and group_s + sec > cut_max:
            shots.append({"lines": group, "purpose": "benefit", "type": "i2v"})
            group, group_s = [], 0.0
        group.append(b["id"])
        group_s += sec
    if group:
        shots.append({"lines": group, "purpose": "benefit", "type": "i2v"})
    shots.append({"lines": ["cta"], "purpose": "cta", "type": "card"})
    for i, shot in enumerate(shots, start=1):
        shot.update({"id": f"s{i}", "start_frame": "", "product_photo": "", "camera": "", "action": ""})
    return shots


def _line_text(script: dict, line_id: str) -> str:
    if line_id == "hook":
        return (script.get("hooks") or [{}])[0].get("spoken", "")
    if line_id == "cta":
        return (script.get("cta") or {}).get("spoken", "")
    return next((b["spoken"] for b in script.get("body") or [] if b["id"] == line_id), "")


def apply_visuals(shots: list[dict], raw: dict, aliases: dict[str, str], presenter_ok: bool,
                  footage_aliases: dict[str, dict] | None = None) -> list[str]:
    by_id = {}
    for v in raw.get("shots") or []:
        by_id[str(v.get("shot") or "").strip().lower()] = v
    missing = []
    for shot in shots:
        if shot["type"] == "card":
            continue
        v = by_id.get(shot["id"])
        if not v:
            missing.append(shot["id"])
            continue
        if v.get("purpose") in PURPOSES and v["purpose"] != "cta":
            shot["purpose"] = "hook" if shot["id"] == "s1" else v["purpose"]
        shot["start_frame"] = str(v.get("start_frame") or "").strip()
        shot["camera"] = str(v.get("camera") or "").strip()
        shot["action"] = str(v.get("action") or "").strip()
        shot["product_photo"] = aliases.get(str(v.get("product") or "").strip().upper(), "")
        shot["type"] = "s2v" if (presenter_ok and v.get("presenter_speaks") is True) else "i2v"
        if shot["type"] == "s2v":
            shot["product_photo"] = ""
        seg = (footage_aliases or {}).get(str(v.get("footage") or "").strip().upper())
        if seg:
            shot["type"] = "footage"
            shot["product_photo"] = ""
            shot["footage"] = {"video": seg["video"], "segment": seg["id"], "start": seg["start"]}
    return missing


def plan_one(episode_id: str, script: dict, cand: dict, form: dict, photos: list[dict],
             brief: dict) -> dict:
    aliases = {f"P{i}": p["file"] for i, p in enumerate(photos, start=1)}
    segments = footage_segments(episode_id) if form["sources"].get("footage") else {}
    footage_aliases = {f"F{i}": s for i, s in enumerate(segments.values(), start=1)}
    footage_list = "\n".join(
        f"- {a}: {s['duration']} s, product {'visible' if s.get('product_visible') else 'not visible'} — "
        f"{s.get('demonstrates') or s.get('description', '')}" for a, s in footage_aliases.items()) or "- (none)"
    photo_list = "\n".join(f"- P{i}: [{p.get('tag') or 'untagged'}] {p.get('description') or ''}".rstrip()
                           for i, p in enumerate(photos, start=1)) or "- (none)"
    presenter_ok = form["presenter"]["mode"] != "none" and cand["ad_type"] in ("presenter", "hybrid")
    rounds = int(common.rules().get("critic_rounds", 2))
    feedback, board = "", {}
    for rnd in range(rounds + 1):
        shots = segment_shots(script)
        assign_durations(shots, script, load_audio(episode_id))
        listing = "\n".join(
            f"- {s['id'].upper()} ({s['duration_s']} s): \"{' '.join(_line_text(script, l) for l in s['lines'])}\""
            for s in shots if s["type"] != "card")
        prompt = PROMPT.format(
            duration=form["market"]["duration_s"], fmt=form["market"]["format"],
            platforms=", ".join(form["market"]["platforms"]), ad_type=cand["ad_type"],
            presenter="yes" if presenter_ok else "no",
            promise=cand["promise"], name=form["product"]["name"],
            profile=common.render_profile(brief), photos=photo_list, shots=listing, feedback=feedback,
            footage=footage_list,
        )
        data = common.call_json(PHASE, episode_id, prompt, SYSTEM, "K5")
        missing = apply_visuals(shots, data, aliases, presenter_ok, footage_aliases)
        board = {"script_id": script["id"], "candidate_id": script["candidate_id"],
                 "lang": script["lang"], "locked": False, "shots": shots}
        issues = check_storyboard(board, script, form, segments)
        for sid in missing:
            issues.append({"level": "error", "shot_id": sid, "by": "rules",
                           "message": "Model nie opisał tego ujęcia — uzupełnij albo uruchom K5 ponownie."})
        errors = [i for i in issues if i["level"] == "error"]
        print(f"[{PHASE}] {script['id']} runda {rnd + 1}: ujęć {len(shots)}, "
              f"{board.get('total_s')} s, błędów: {len(errors)}", flush=True)
        for i in errors:
            print(f"[{PHASE}]   [{i['shot_id'] or 'całość'}] {i['message']}", flush=True)
        board["issues"] = issues
        fixable = [i for i in errors if not any(x in i["message"] for x in
                                                ("podziel", "hooka trwa", "przekracza limit"))]
        if not fixable or rnd == rounds:
            break
        feedback = ("\nREVISION REQUIRED — fix these problems:\n"
                    + "\n".join(f"- [{(i['shot_id'] or 'board').upper()}] {i['message']}" for i in fixable))
    board["generated_at"] = _now()
    return board


def run(episode_id: str) -> dict:
    brief = common.require_ready(episode_id, PHASE)
    form = read_form(episode_id)
    scripts = read_artifact(episode_id, "scripts").get("scripts") or []
    approved = [s for s in scripts if s.get("status") == "approved"]
    if not approved:
        hard_stop(PHASE, "scripts.json", None, "brak zatwierdzonych skryptów — zatwierdź w K4")
    cands = {c["id"]: c for c in read_artifact(episode_id, "candidates").get("candidates") or []}
    photos = brief.get("photos") or []

    try:
        existing = read_artifact(episode_id, "storyboard").get("storyboards") or []
    except FileNotFoundError:
        existing = []
    locked = {b["script_id"]: b for b in existing if b.get("locked")}

    boards = []
    for script in approved:
        if script["id"] in locked:
            print(f"[{PHASE}] {script['id']} zablokowany — pomijam", flush=True)
            boards.append(locked[script["id"]])
            continue
        cand = cands.get(script["candidate_id"])
        if not cand:
            hard_stop(PHASE, "candidate_id", script["candidate_id"], "skrypt wskazuje nieistniejącego kandydata")
        boards.append(plan_one(episode_id, script, cand, form, photos, brief))

    result = {"generated_at": _now(),
              "model": common.llm.model_name("ads_llm", common.model_for(episode_id, "K5")),
              "storyboards": boards}
    write_artifact(episode_id, "storyboard", result)
    left = sum(1 for b in boards for i in b.get("issues") or [] if i["level"] == "error")
    print(f"[{PHASE}] OK — storyboardów: {len(boards)}; błędów do poprawy: {left}", flush=True)
    return result


def main() -> None:
    common.phase_main(PHASE, run, "K5 — storyboard (tryb Reklamy)")


if __name__ == "__main__":
    main()
