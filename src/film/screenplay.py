from __future__ import annotations

import re
import unicodedata

ROLES = ("prose", "screenplay", "shots", "sound", "design", "sound_design", "outline", "characters")

_INT_EXT = (r"(?:INT\.?\s*/\s*EXT|EXT\.?\s*/\s*INT|I\s*/\s*E|INT|EXT|WN\.?\s*/\s*ZEWN|ZEWN\.?\s*/\s*WN|WN|ZEWN|PL|PLENER|"
            r"WNĘTRZE|WNETRZE)")
SLUG = re.compile(rf"^(?:(?:SCENA|SCENE|SC\.?)\s*)?(?P<num>\d+[A-Z]?)?\s*[.):]?\s*(?P<head>{_INT_EXT}[.:]?\s+\S.*)$")
SCENE_WORD = re.compile(r"^(?:SCENA|SCENE)\s+(?P<num>\d+[A-Za-z]?)\b\s*[.:—–-]?\s*(?P<head>.*)$", re.I)
SECTION = re.compile(r"^(?:PROLOGUE|PROLOG|EPILOGUE|EPILOG|ENDING|ZAKOŃCZENIE|ACT|AKT|PART|CZĘŚĆ|CZESC)\b.{0,70}$", re.I)
NUMBERED = re.compile(r"^(?P<num>\d+[A-Z]?)[.)]\s+(?P<head>[^\W\d_].*)$")
BLOCK = re.compile(r"^(?:Scene|Scena)\s+(?P<num>\d+[A-Za-z]?)\b\s*[.:—–-]?\s*(?P<title>.*)$", re.I)
TRANSITION = re.compile(r"^(?:.*\bTO:|(?:FADE|CUT|SMASH|DISSOLVE|MATCH|WIPE|IRIS|TITLE|SUPER|INTERCUT|BACK TO|THE END|END OF|"
                        r"KONIEC|ŚCIEMNIENIE|ROZJAŚNIENIE|PRZENIKANIE|CIĘCIE|NAPIS|TYTUŁ)\b.*)$")
OFF_SCREEN = re.compile(r"\b(V\.?\s?O\.?|O\.?\s?S\.?|O\.?\s?C\.?|OFF|Z OFFU|VOICE ?OVER|PRE-?LAP)\b", re.I)
CUE_INLINE = re.compile(r"^(?P<name>[A-ZĄĆĘŁŃÓŚŹŻ0-9#][A-ZĄĆĘŁŃÓŚŹŻ0-9#.'’\- ]{0,38}?)(?P<ext>(?:\s*\([^)]*\))*)\s*:\s+(?P<text>\S.*)$")
SHOT_ID = re.compile(r"^\s{0,6}(\d{1,3}[A-Z]{1,2})\s{2,}\S", re.M)
PAGE_FOOTER = re.compile(r"^\s*(?:Page|Strona|Str\.)\s+\d+\s+(?:of|z)\s+\d+\s*$", re.I)
_ROMAN = {"i": 1, "v": 5, "x": 10, "l": 50}


def plain(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s.lower().replace("ł", "l")) if not unicodedata.combining(c))


def _upper_ratio(s: str) -> float:
    letters = [c for c in s if c.isalpha()]
    return sum(c.isupper() for c in letters) / len(letters) if letters else 0.0


def _unmark(line: str) -> tuple[int, str]:
    m = re.match(r"^(#{1,6})\s+(.*)$", line)
    return (len(m.group(1)), m.group(2).strip()) if m else (0, line.strip())


def scene_heading(line: str) -> dict | None:
    level, text = _unmark(line)
    m = SLUG.match(text)
    if m and _upper_ratio(m.group("head")) >= 0.7:
        return {"num": m.group("num") or "", "heading": m.group("head").strip()}
    m = SCENE_WORD.match(text)
    if m and len(text) <= 120 and (level or _upper_ratio(text.split()[0]) == 1.0):
        return {"num": m.group("num"), "heading": m.group("head").strip() or text}
    m = NUMBERED.match(text)
    if m and len(text) <= 120 and len(m.group("head").split()) >= 2 and _upper_ratio(m.group("head")) >= 0.9 \
            and text[-1] not in ".!?":
        return {"num": m.group("num"), "heading": m.group("head").strip()}
    return None


def section_key(title: str) -> str:
    t = plain(title)
    m = re.search(r"\b(?:act|akt|part|czesc)\s*[-–—:]?\s*(\d+|[ivxl]+)\b", t)
    if m:
        tok = m.group(1)
        if tok.isdigit():
            return f"act-{int(tok)}"
        total = 0
        for i, c in enumerate(tok):
            v = _ROMAN[c]
            total += -v if i + 1 < len(tok) and _ROMAN[tok[i + 1]] > v else v
        return f"act-{total}"
    if re.search(r"\b(prologue|prolog)\b", t):
        return "prologue"
    if re.search(r"\b(epilogue|epilog|ending|zakonczenie)\b", t):
        return "ending"
    return ""


def _cue(line: str) -> dict | None:
    text = line.strip()
    exts = re.findall(r"\(([^)]*)\)", text)
    name = re.sub(r"\s*\([^)]*\)", "", text).strip()
    if not name or len(name) > 40 or len(name.split()) > 5 or not any(c.isalpha() for c in name):
        return None
    if name != name.upper() or name[-1] in ".!?:,;" or TRANSITION.match(name):
        return None
    return {"speaker": name, "off": any(OFF_SCREEN.search(e) for e in exts)}


def _paragraphs(text: str) -> list[list[str]]:
    out, cur = [], []
    for raw in text.replace("\f", "\n\n").splitlines():
        line = raw.strip()
        if PAGE_FOOTER.match(line):
            continue
        if line:
            cur.append(line)
        elif cur:
            out.append(cur)
            cur = []
    if cur:
        out.append(cur)
    return out


def _inline(line: str) -> dict | None:
    m = CUE_INLINE.match(line)
    if not m or TRANSITION.match(m.group("name")):
        return None
    exts = re.findall(r"\(([^)]*)\)", m.group("ext"))
    return {"type": "dialog", "speaker": m.group("name").strip(), "off": any(OFF_SCREEN.search(e) for e in exts),
            "parenthetical": "; ".join(e for e in exts if not OFF_SCREEN.search(e) and not re.search(r"CONT|CD\.", e, re.I)),
            "text": m.group("text").strip()}


def _inline_style(paras: list[list[str]]) -> bool:
    block = sum(1 for p in paras if len(p) >= 2 and _cue(p[0]))
    inline = sum(1 for p in paras for l in p if _inline(l))
    return inline > block


def _elements(lines: list[str], inline: bool = False) -> list[dict]:
    if len(lines) >= 2 and _cue(lines[0]):
        out, cue, parens, spoken = [], None, [], []

        def flush():
            if cue and spoken:
                out.append({"type": "dialog", **cue, "parenthetical": "; ".join(parens), "text": " ".join(spoken)})

        for i, l in enumerate(lines):
            if _cue(l) and i + 1 < len(lines) and (cue is None or spoken):
                flush()
                cue, parens, spoken = _cue(l), [], []
            elif re.fullmatch(r"\(.*\)", l):
                parens.append(l.strip("() "))
            else:
                spoken.append(l)
        flush()
        if out:
            return out
    if inline and any(_inline(l) for l in lines):
        out = []
        for l in lines:
            d = _inline(l)
            if d:
                out.append(d)
            elif out and out[-1]["type"] == "action":
                out[-1]["text"] += " " + l
            else:
                out.append({"type": "action", "text": l})
        return out
    joined = " ".join(lines)
    if len(lines) == 1 and joined == joined.upper() and TRANSITION.match(joined):
        return [{"type": "transition", "text": joined}]
    return [{"type": "action", "text": joined}]


def parse(text: str) -> list[dict]:
    sections: list[dict] = []
    scene = None
    paras = _paragraphs(text)
    inline = _inline_style(paras)
    for i, lines in enumerate(paras):
        level, first = _unmark(lines[0])
        head = scene_heading(lines[0])
        if head:
            rest = lines[1:]
            if rest and _upper_ratio(rest[0]) >= 0.9 and len(rest[0]) <= 60 and (
                    not _cue(rest[0]) or len(rest) == 1 or re.search(r"\d|[—–-]|^(DAY|NIGHT|DAWN|DUSK|MORNING|EVENING|LATER|"
                                                                     r"CONTINUOUS|DZIEŃ|NOC|ŚWIT|ZMIERZCH|WIECZÓR|RANO)$", rest[0])):
                head["heading"] += " " + rest.pop(0)
            if not sections:
                sections.append({"title": "", "key": "", "scenes": []})
            scene = {**head, "elements": []}
            sections[-1]["scenes"].append(scene)
            if not rest:
                continue
            lines = rest
        nxt = paras[i + 1] if i + 1 < len(paras) else None
        if not head and len(lines) == 1 and nxt and scene_heading(nxt[0]) and (level or SECTION.match(first)) \
                and not (level == 1 and not sections):
            sections.append({"title": first, "key": section_key(first), "scenes": []})
            scene = None
            continue
        if scene is None:
            continue
        scene["elements"] += _elements(lines, inline)
    return [s for s in sections if s["scenes"]]


def scene_text(scene: dict) -> str:
    out = [(f"{scene['num']}. " if scene["num"] else "") + scene["heading"], ""]
    for e in scene["elements"]:
        if e["type"] == "dialog":
            out.append(e["speaker"] + (" (V.O.)" if e["off"] else ""))
            if e["parenthetical"]:
                out.append(f"({e['parenthetical']})")
            out.append(e["text"])
        else:
            out.append(e["text"])
        out.append("")
    return "\n".join(out).strip()


def split_line(text: str, max_words: int) -> list[str]:
    words = text.split()
    if len(words) <= max_words:
        return [" ".join(words)]

    def pack(units: list[list[str]]) -> list[list[str]]:
        out: list[list[str]] = []
        for u in units:
            if out and len(out[-1]) + len(u) <= max_words:
                out[-1] = out[-1] + u
            else:
                out.append(list(u))
        return out

    def cut(ws: list[str], ends: str) -> list[list[str]]:
        units, cur = [], []
        for w in ws:
            cur.append(w)
            if w.rstrip("\"'”’)»")[-1:] in ends:
                units.append(cur)
                cur = []
        if cur:
            units.append(cur)
        return units

    pieces: list[list[str]] = []
    for sentence in cut(words, ".!?…"):
        if len(sentence) <= max_words:
            pieces.append(sentence)
            continue
        for clause in pack(cut(sentence, ",;:—–")):
            pieces += [clause[i:i + max_words] for i in range(0, len(clause), max_words)]
    return [" ".join(p) for p in pack(pieces)]


def blocks(text: str, name: str = "") -> dict:
    lines = [l for l in text.replace("\f", "\n").splitlines() if not PAGE_FOOTER.match(l.strip())]
    top = [_unmark(l)[1] for l in lines if l.strip()][:3]
    key = section_key(top[0] if top else "") or section_key(name.replace("\\", "/").rsplit("/", 1)[-1]) or section_key(" ".join(top))
    intro, scenes, cur = [], {}, None
    for l in lines:
        m = BLOCK.match(_unmark(l)[1])
        if m and len(l.strip()) <= 140:
            cur = m.group("num").upper()
            scenes.setdefault(cur, [])
        (scenes[cur] if cur else intro).append(l.rstrip())
    tidy = lambda ls: re.sub(r"\n{3,}", "\n\n", "\n".join(ls)).strip()
    return {"key": key, "intro": tidy(intro), "scenes": {k: tidy(v) for k, v in scenes.items()}}


def shot_ids(block: str) -> list[str]:
    ids = list(dict.fromkeys(SHOT_ID.findall(block)))
    return ids if len(ids) >= 2 else []


def classify(name: str, text: str, kind: str = "story") -> str:
    if kind == "characters":
        return "characters"
    n = plain(name.replace("\\", "/").rsplit("/", 1)[-1])
    paras = _paragraphs(text)
    slugs = sum(1 for p in paras if scene_heading(p[0]))
    inline = _inline_style(paras)
    cues = sum(sum(1 for e in _elements(p, inline) if e["type"] == "dialog") for p in paras if not scene_heading(p[0]))
    scene_blocks = sum(1 for l in text.splitlines() if BLOCK.match(_unmark(l)[1]) and len(l.strip()) <= 140)
    sound_labels = len(re.findall(r"^\s*(?:Ambience|Ambient|Atmosphere|Foley|S?FX|Music|Score|Muzyka|Dźwięk|Atmosfera|Efekty|Tło)\s*:",
                                  text, re.M | re.I))
    shot_rows = len(SHOT_ID.findall(text))
    about_sound = bool(re.search(r"sound|music|audio|dzwiek|muzyk|udzwiekow", n))
    if scene_blocks and shot_rows >= 4:
        return "shots"
    if scene_blocks and sound_labels >= 3:
        return "sound"
    if (slugs >= 2 or (scene_blocks >= 2 and inline)) and cues >= 3 and cues >= slugs:
        return "screenplay"
    if scene_blocks and re.search(r"shot|ujec|storyboard|kadr", n):
        return "shots"
    if scene_blocks and about_sound:
        return "sound"
    if re.search(r"outline|beat|treatment|konspekt|drabink|streszczen|synopsis", n):
        return "outline"
    if re.search(r"overview|design|bible|scenograf", n) or about_sound:
        return "sound_design" if about_sound else "design"
    if re.search(r"postac|bohater|character|cast\b|obsad", plain(name)):
        return "characters"
    return "prose"
