"""Audit a finished Irys blackboard without its source files and without a model.

Flags are leads for a person to check, not proof of an error.
"""
from __future__ import annotations

import json
import re
from collections import defaultdict
from difflib import SequenceMatcher
from pathlib import Path

from .verify import clean, missing_numbers

_SUFFIX = r"(?:LLC|L\.L\.C\.|Inc|Incorporated|Ltd|Limited|LLP|LP|L\.P\.|Corp|Corporation|PLC|AG|SA|NV|BV|GmbH)"
_WORD = r"[A-Z][A-Za-z0-9&'-]*"
_FULL_NAME = re.compile(rf"\b({_WORD}(?: {_WORD}){{1,5}}),? ({_SUFFIX})\b")
_ROMAN = re.compile(r"[IVX]+|\d+")


def load_entries(path: Path) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    entries = data.get("entries") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        raise ValueError(f"{path} is not an Irys blackboard: it has no list of entries.")
    return entries


def _similar(a: str, b: str) -> bool:
    """Same name except one word that looks like a spelling variant."""
    left, right = a.split(), b.split()
    if len(left) != len(right):
        return False
    diff = [(x, y) for x, y in zip(left, right) if x.casefold() != y.casefold()]
    if len(diff) != 1:
        return False
    x, y = diff[0]
    if _ROMAN.fullmatch(x) or _ROMAN.fullmatch(y) or min(len(x), len(y)) < 5:
        return False
    return SequenceMatcher(None, x.casefold(), y.casefold()).ratio() >= 0.8


def name_variants(entries: list[dict]) -> list[dict]:
    """Company names spelled differently inside quoted evidence (quotes only, not AI prose)."""
    quotes = [(e.get("id"), (e.get("source") or {}).get("document"),
               clean((e.get("source") or {}).get("evidence") or "")) for e in entries]
    names: dict[str, set] = defaultdict(set)
    for eid, doc, text in quotes:
        for match in _FULL_NAME.finditer(text):
            names[match[1]].add((eid, doc))
    found = []
    ordered = sorted(names)
    for i, a in enumerate(ordered):
        for b in ordered[i + 1:]:
            if _similar(a, b):
                found.append({"kind": "spelling", "names": [a, b],
                              "entries": sorted({x for x, _ in names[a] | names[b]})})
        bare = re.compile(rf"\b{re.escape(a)}\b(?!,? {_SUFFIX}\b)(?! [A-Z])")
        hits = sorted({eid for eid, _, text in quotes if bare.search(text)})
        if hits:
            found.append({"kind": "missing_suffix", "names": [a], "entries": hits})
    return found


def audit(entries: list[dict]) -> dict:
    facts = [e for e in entries if e.get("type") == "observation"]
    quoted = [e for e in facts if str((e.get("source") or {}).get("evidence") or "").strip()]
    mismatches = []
    for entry in quoted:
        source = entry["source"]
        context = f"{source.get('section') or ''} {source.get('document') or ''}"
        bad = missing_numbers(entry.get("content") or "", source["evidence"], context)
        if bad:
            mismatches.append({"id": entry.get("id"), "numbers": bad, "claim": entry.get("content"),
                               "quote": source["evidence"]})
    return {
        "entries": len(entries),
        "marked_verified": sum(e.get("verified") is not None for e in entries),
        "contradictions_recorded": sum(bool(e.get("contradicts")) for e in entries),
        "observations": len(facts),
        "observations_without_quote": len(facts) - len(quoted),
        "observations_with_quote": len(quoted),
        "number_not_in_quote": mismatches,
        "name_variants": name_variants(entries),
    }
