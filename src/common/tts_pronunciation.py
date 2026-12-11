from __future__ import annotations

import re

DEFAULT_SEPARATOR = "-"

_FREEZE_PREFIXES = (
    "prze|przy|roz|pod|nad|ob|od|na|wy|za|w|z|u|do"
)
_MARZ_PATTERN = re.compile(
    rf"\b(nie)?({_FREEZE_PREFIXES})?(mar)(?=z[nłla])",
    re.IGNORECASE,
)
_MARZANNA_EXCEPTION = re.compile(r"\bmarzan", re.IGNORECASE)

_ROZMARZA_AMBIGUOUS = re.compile(r"\b(nie)?rozmarza", re.IGNORECASE)
_SIE_WINDOW_WORDS = 3

_MIERZ_PATTERN = re.compile(
    r"\b(z|ob)?(mier)(?=z[inł])",
    re.IGNORECASE,
)

_LOANWORDS: dict[str, int] = {}
for _forms, _z_idx in (
    (("erzac", "erzacu", "erzacem", "erzace", "erzacie", "erzacy",
      "erzaców", "erzacom", "erzacami", "erzacach"), 2),
    (("mirza", "mirzy", "mirzę", "mirzą", "mirzo", "mirzowie",
      "mirzów", "mirzom", "mirzami", "mirzach"), 3),
    (("murza", "murzy", "murzę", "murzą", "murzo", "murzowie",
      "murzów", "murzom", "murzami", "murzach"), 3),
):
    for _f in _forms:
        _LOANWORDS[_f] = _z_idx

_LOANWORD_PATTERN = re.compile(
    r"\b(" + "|".join(sorted(_LOANWORDS, key=len, reverse=True)) + r")\b",
    re.IGNORECASE,
)

_WORD_RE = re.compile(r"[0-9a-ząćęłńóśźż]+", re.IGNORECASE)


def _has_sie_nearby(text: str, match_start: int, match_end: int) -> bool:
    before = _WORD_RE.findall(text[:match_start])[-_SIE_WINDOW_WORDS:]
    after = _WORD_RE.findall(text[match_end:])[:_SIE_WINDOW_WORDS]
    return any(w.lower() == "się" for w in before + after)


def apply_pronunciation_fixes(text: str, separator: str = DEFAULT_SEPARATOR) -> str:
    if not text:
        return text

    def _marz_repl(m: re.Match) -> str:
        if _MARZANNA_EXCEPTION.match(text, m.start()):
            return m.group(0)
        amb = _ROZMARZA_AMBIGUOUS.match(text, m.start())
        if amb and _has_sie_nearby(text, m.start(), m.end()):
            return m.group(0)
        return m.group(0) + separator

    result = _MARZ_PATTERN.sub(_marz_repl, text)

    result = _MIERZ_PATTERN.sub(lambda m: m.group(0) + separator, result)

    def _loan_repl(m: re.Match) -> str:
        word = m.group(0)
        z_idx = _LOANWORDS[word.lower()]
        return word[:z_idx] + separator + word[z_idx:]

    result = _LOANWORD_PATTERN.sub(_loan_repl, result)
    return result
