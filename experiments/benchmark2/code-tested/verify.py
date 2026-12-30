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

CONTEXT_CHARS = 400       # source text shown to the Skeptic on each side of a quote
_HEADING = re.compile(r"^(?:(?P<mark>={1,6}|#{1,6}) (?P<title>.+)|(?P<plain>.+)¶)$", re.MULTILINE)

# Digits that belong to a name, not a measurement: "SHA-256", "pbkdf2", "Git 3.0".
_CODE_NAME = re.compile(r"(?<![^\W_])(?P<stem>[^\W\d_]{2,})[-_]?(?P<num>\d+)(?![\d.,]*\d|\s*%)")
_VERSION_NAME = re.compile(r"\b(?P<stem>[A-Z][^\W\d_]*) (?P<num>\d+(?:\.\d+)+)(?!\s*(?:%|percent|per cent|thousand|"
                           r"lakh|million|crore|billion|trillion|points?|times)|\w)")
_NOT_NAMES = {"fy", "cy", "usd", "inr", "eur", "gbp", "rs", "us", "in", "at", "by", "to", "from", "about", "over",
              "under", "up", "down", "only", "nearly", "around", "some", "the", "a", "an", "is", "was", "of", "for"}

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


def _locate(quote: str, text: str) -> list[tuple[int, int]] | None:
    """Character span of each part of the quote in cleaned text, or None if it is not there.

    Case, whitespace and punctuation are ignored; words, digits, signs and
    currency/percent symbols are not. "..." may skip a short gap. Parts further
    apart are accepted only if each is long enough to be a quote by itself.
    """
    parts = [p for p in (tokens(s) for s in _ELLIPSIS.split(clean(quote))) if p]
    marks = list(_TOKEN.finditer(text))
    hay = [m[0].casefold() for m in marks]
    if not parts:
        return None

    def starts(part: list[str], lo: int, hi: int):
        n = len(part)
        return (i for i in range(lo, min(hi, len(hay) - n) + 1) if hay[i:i + n] == part)

    def match(index: int, lo: int, hi: int) -> list[int] | None:
        if index == len(parts):
            return []
        for i in starts(parts[index], lo, hi):
            end = i + len(parts[index])
            rest = match(index + 1, end, end + MAX_ELLIPSIS_GAP)
            if rest is not None:
                return [i, *rest]
        return None

    at = match(0, 0, len(hay))
    if at is None and all(len(p) >= MIN_QUOTE_TOKENS for p in parts):
        at = [next(starts(p, 0, len(hay)), None) for p in parts]
    if at is None or None in at:
        return None
    return [(marks[i].start(), marks[i + len(p) - 1].end()) for i, p in zip(at, parts)]


def quote_in_source(quote: str, source: str) -> bool:
    return _locate(quote, clean(source)) is not None


def passages(quote: str, source: str) -> list[dict[str, str]]:
    """Each quoted passage with its section headings and the text around it, for the Skeptic."""
    text = clean(source)
    found = []
    for start, end in _locate(quote, text) or []:
        trail: list[tuple[int, str]] = []
        for m in _HEADING.finditer(text, 0, start):
            level = len(m["mark"] or "") or 9
            trail = [h for h in trail if h[0] < level] + [(level, (m["title"] or m["plain"]).strip())]
        found.append({"text": text[start:end], "section": " > ".join(h for _, h in trail),
                      "context": text[max(0, start - CONTEXT_CHARS):end + CONTEXT_CHARS]})
    return found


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


def _names(text: str) -> dict[str, set[str]]:
    """{"sha": {"256"}, "git": {"3.0"}}"""
    found: dict[str, set[str]] = {}
    for pattern in (_CODE_NAME, _VERSION_NAME):
        for m in pattern.finditer(text):
            if m["stem"].casefold() not in _NOT_NAMES:
                found.setdefault(m["stem"].casefold(), set()).add(m["num"])
    return found


def without_known_names(claim: str, quote: str, source: str) -> str:
    """Blank out digits in names the source uses, unless the quote gives that name a different number."""
    claim, in_quote, in_source = clean(claim), _names(clean(quote)), _names(clean(source))

    def blank(m: re.Match) -> str:
        stem, num = m["stem"].casefold(), m["num"]
        known = num in in_source.get(stem, ()) and stem not in _NOT_NAMES
        return m["stem"] if known and num in in_quote.get(stem, {num}) else m[0]

    return _VERSION_NAME.sub(blank, _CODE_NAME.sub(blank, claim))


def check_claim(claim: str, quote: str, source: str) -> Verdict:
    count = len(tokens(quote))
    if count == 0:
        return Verdict(False, "no_quote", "The claim came with no quote.")
    if count < MIN_QUOTE_TOKENS:
        return Verdict(False, "quote_too_short", f"The quote has only {count} words.")
    if not quote_in_source(quote, source):
        return Verdict(False, "quote_not_found", "The quote does not appear in the source.")
    bad = missing_numbers(without_known_names(claim, quote, source), quote)
    if bad:
        return Verdict(False, "number_mismatch", "Not in the quote: " + ", ".join(bad))
    if _ABSENCE.search(clean(claim)) and not _ABSENCE.search(clean(quote)):
        return Verdict(False, "absence_claim", "It says something is missing, but the quote does not say so.")
    return Verdict(True, "verified")
