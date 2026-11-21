"""Deterministic colour reading for photo descriptions and listing titles. No model call, no network.

`words()` maps the colour words a text carries onto a small set of canonical families and `verdict()` says
whether two such readings agree. Only whole words count, so "Blackwell", "Redmond" or "Brown's" never read
as a colour. Text from photos and listings is data here and nothing else.
"""
from __future__ import annotations

import re

# canonical family -> the words that name it; the first entry is the family's own name
LEXICON: dict[str, tuple[str, ...]] = {
    "beige": ("beige", "taupe", "tan", "sand", "khaki"),
    "cream": ("cream", "ivory", "off-white"),
    "blue": ("blue", "navy"),
    "grey": ("grey", "gray", "charcoal"),
    "black": ("black",),
    "white": ("white",),
    "brown": ("brown",),
    "red": ("red", "burgundy", "maroon", "crimson"),
    "pink": ("pink",),
    "orange": ("orange",),
    "yellow": ("yellow",),
    "green": ("green", "olive"),
    "purple": ("purple", "violet", "lavender", "lilac"),
    "silver": ("silver",),
    "gold": ("gold",),
}
FAMILIES: tuple[str, ...] = tuple(LEXICON)
_PLAIN = frozenset(FAMILIES) | {"gray"}      # a family's own name (either spelling), not a shade of it

_JOIN = r"[\s\-\u2010-\u2015]?"              # "off-white", "off white" and "offwhite" are one term
_ALNUM = r"[^\W_]"                           # a letter or digit on either side: part of a longer word

_FAMILY_OF: dict[str, str] = {term: family for family, terms in LEXICON.items() for term in terms}
_TERMS: tuple[str, ...] = tuple(sorted(_FAMILY_OF, key=len, reverse=True))


def _alternative(term: str) -> str:
    body = _JOIN.join(re.escape(part) for part in term.split("-"))
    return "(" + (r"(?<!%\s)" if "-" in term else "") + body + ")"     # "20% off white tees" is white, not off-white


# One capture group per term, matched against lower-cased text: the group that matched names the term, so no
# character of the text is ever used as a lookup key. A possessive ("Brown's") is a name, not a colour.
_PATTERN = re.compile(
    rf"(?<!{_ALNUM})(?:" + "|".join(_alternative(term) for term in _TERMS) + rf")(?!{_ALNUM})(?!['\u2019]s(?!{_ALNUM}))"
)


def _texts(text_or_list) -> list[str]:
    if isinstance(text_or_list, str):
        return [text_or_list]
    if isinstance(text_or_list, (list, tuple)):
        return [t for t in text_or_list if isinstance(t, str)]
    return []


def terms(text_or_list) -> list[str]:
    """Every colour word found, in the lexicon's lower-case spelling, in order of first appearance."""
    out: list[str] = []
    for text in _texts(text_or_list):
        for m in _PATTERN.finditer(text.lower()):
            term = _TERMS[m.lastindex - 1]
            if term not in out:
                out.append(term)
    return out


def words(text_or_list) -> list[str]:
    """Canonical colour families named in a string or a list of strings, in order of first appearance."""
    out: list[str] = []
    for term in terms(text_or_list):
        if _FAMILY_OF[term] not in out:
            out.append(_FAMILY_OF[term])
    return out


def specific(text_or_list) -> list[str]:
    """One word per family found, the most specific one given: a shade name such as "taupe" or "navy" when
    the text has one, otherwise the family's plain name. Families in order of first appearance."""
    best: dict[str, str] = {}
    for term in terms(text_or_list):
        family = _FAMILY_OF[term]
        if family not in best or (best[family] in _PLAIN and term not in _PLAIN):
            best[family] = term
    return list(best.values())


def verdict(photo, listing) -> str:
    """Compare two colour readings: "match" when they share a family, "conflict" when both name a colour and
    none is shared, "unknown" when either side names no colour."""
    a, b = words(photo), words(listing)
    if not a or not b:
        return "unknown"
    return "match" if set(a) & set(b) else "conflict"
