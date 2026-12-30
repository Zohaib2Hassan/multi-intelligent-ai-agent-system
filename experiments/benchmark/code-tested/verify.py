"""Deterministic evidence checks. No model calls: the same input always gives the same verdict.

These checks prove that a quote exists in its source and that a claim's numbers
appear in that quote. They do NOT prove the quote means what the claim says;
the Skeptic agent judges that.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

MIN_QUOTE_TOKENS = 4      # shorter quotes match by accident
MAX_ELLIPSIS_GAP = 60     # tokens a "..." may skip, so distant phrases can't be stitched together

_PUNCT = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"',
                        "–": "-", "—": "-", "−": "-"})
_TOKEN = re.compile(r"(?<![\w)])-(?=[$€£₹]?\d)|[$€£₹%]|\d+(?:[.,]\d+)*|[^\W\d_]+(?:'[^\W\d_]+)?")
_MD_LINK = re.compile(r"!?\[([^\[\]]+)\]\([^()\s]+\)")   # [text](url) reads as "text"
_ELLIPSIS = re.compile(r"\[?(?:\.\s?\.\s?\.|…)\]?")

_SCALES = {"thousand": 10**3, "k": 10**3, "lakh": 10**5, "lakhs": 10**5,
           "million": 10**6, "mn": 10**6, "m": 10**6, "crore": 10**7, "crores": 10**7,
           "billion": 10**9, "bn": 10**9, "b": 10**9, "trillion": 10**12}
_NUMBER = re.compile(
    r"(?P<num>\d+(?:,\d+)*(?:\.\d+)?)"
    r"(?:(?P<short>k|m|b|mn|bn)\b|\s+(?P<long>thousand|lakhs?|million|crores?|billion|trillion|bn|mn)\b)?"
    r"(?P<pct>\s*(?:%|percent\b|per cent\b))?", re.IGNORECASE)
_WORDS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve".split())}

# "The company does not provide any figures": a reader sees only part of a source, so it can't know this.
_ABSENCE = re.compile(
    r"\b(?:(?:do|does|did|is|are|was|were|has|have)(?: not|n't)|never|fails? to|failed to)\s+(?:\w+\s+){0,2}?"
    r"(?:provided?|give|given|offer|offered|included?|mention|mentioned|disclosed?|report|reported|"
    r"specify|specified|present|presented|contain|contained|address|addressed|stated?)\b"
    r"|\b(?:provides?|gives?|offers?|includes?|mentions?|discloses?|reports?|specif(?:y|ies)|presents?|contains?)"
    r"\s+(?:no|neither)\b|\black(?:s|ed|ing)?\b|\bthere (?:is|are|was|were) no\b", re.IGNORECASE)


@dataclass(frozen=True)
class Verdict:
    ok: bool
    code: str           # verified | no_quote | quote_too_short | quote_not_found | number_mismatch | absence_claim
    detail: str = ""


def clean(text: str) -> str:
    return _MD_LINK.sub(r"\1", unicodedata.normalize("NFKC", text or "").translate(_PUNCT))


def tokens(text: str) -> list[str]:
    return [t.casefold() for t in _TOKEN.findall(clean(text))]


def quote_in_source(quote: str, source: str) -> bool:
    """True if the quote's words occur in order in the source.

    Case, whitespace and punctuation are ignored; words, digits, signs and
    currency/percent symbols are not. "..." may skip a short gap.
    """
    parts = [p for p in (tokens(s) for s in _ELLIPSIS.split(clean(quote))) if p]
    hay = tokens(source)
    if not parts:
        return False

    def starts(part: list[str], lo: int, hi: int):
        n = len(part)
        return (i for i in range(lo, min(hi, len(hay) - n) + 1) if hay[i:i + n] == part)

    def match(index: int, lo: int, hi: int) -> bool:
        if index == len(parts):
            return True
        return any(match(index + 1, i + len(parts[index]), i + len(parts[index]) + MAX_ELLIPSIS_GAP)
                   for i in starts(parts[index], lo, hi))

    return match(0, 0, len(hay))


def numbers(text: str, include_words: bool = False) -> set[tuple[Decimal, bool]]:
    """Numeric values in text as (value, is_percent). '$1.5 million' == '1,500,000'."""
    text = clean(text)
    found: set[tuple[Decimal, bool]] = set()
    for m in _NUMBER.finditer(text):
        try:
            value = Decimal(m["num"].replace(",", ""))
        except InvalidOperation:
            continue
        scale = (m["short"] or m["long"] or "").lower()
        found.add((value * _SCALES.get(scale, 1), bool(m["pct"])))
    if include_words:
        found |= {(Decimal(_WORDS[w]), False) for w in tokens(text) if w in _WORDS}
    return found


def missing_numbers(claim: str, evidence: str, context: str = "") -> list[str]:
    """Numbers the claim asserts that its evidence (or context, e.g. a section label) lacks."""
    have = numbers(evidence, include_words=True) | numbers(context)
    values = {v for v, _ in have}
    percents = {v for v, pct in have if pct}
    bad = [(v, pct) for v, pct in numbers(claim) if v not in (percents if pct else values)]
    return sorted(f"{v.normalize():f}{'%' if pct else ''}" for v, pct in bad)


def check_claim(claim: str, quote: str, source: str) -> Verdict:
    count = len(tokens(quote))
    if count == 0:
        return Verdict(False, "no_quote", "The claim came with no quote.")
    if count < MIN_QUOTE_TOKENS:
        return Verdict(False, "quote_too_short", f"The quote has only {count} words.")
    if not quote_in_source(quote, source):
        return Verdict(False, "quote_not_found", "The quote does not appear in the source.")
    bad = missing_numbers(claim, quote)
    if bad:
        return Verdict(False, "number_mismatch", "Not in the quote: " + ", ".join(bad))
    if _ABSENCE.search(clean(claim)) and not _ABSENCE.search(clean(quote)):
        return Verdict(False, "absence_claim", "It says something is missing, but the quote does not say so.")
    return Verdict(True, "verified")
