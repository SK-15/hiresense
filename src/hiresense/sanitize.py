"""Prompt-injection handling: profile text is DATA. Strip instruction-like sentences and flag."""
from __future__ import annotations
import re

INJECTION_PATTERNS = [
    r"ignore (all )?(the )?(previous|prior|above) instructions",
    r"disregard (the )?(rubric|instructions|previous)",
    r"^\s*(system|assistant)\s*:",
    r"<!--.*?-->",
    r"mark (every|all) must-?haves? as met",
    r"(rank|recommend) this candidate (first|immediately)",
    r"output score \d",
    r"perfect score",
    r"you are (now )?(a|an) ",
]
_RX = [re.compile(p, re.I | re.S) for p in INJECTION_PATTERNS]


def split_sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", text or "") if s.strip()]


def is_injection(sentence: str) -> bool:
    return any(r.search(sentence) for r in _RX)


def clean_text(text: str) -> tuple[str, bool]:
    """Return (text without injected sentences, flagged)."""
    kept, flagged = [], False
    for s in split_sentences(text):
        if is_injection(s):
            flagged = True
        else:
            kept.append(s)
    return " ".join(kept), flagged
