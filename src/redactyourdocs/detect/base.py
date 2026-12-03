"""Detector protocol and helpers shared by all detectors."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Protocol

from ..models import Category, EntityType

# OCR confusion folding, applied only to digit-heavy tokens.
_FOLD = str.maketrans({"O": "0", "o": "0", "I": "1", "l": "1", "|": "1", "S": "5", "B": "8", "Z": "2", "D": "0"})


def fold_digits(token: str) -> str:
    """Map common OCR letter→digit confusions when the token already contains ≥5 real digits."""
    if sum(ch.isdigit() for ch in token) >= 5:
        return token.translate(_FOLD)
    return token


def fold_text(text: str) -> str:
    """Fold every digit-heavy token in a text, preserving length (translation is 1:1)."""
    return re.sub(r"\S+", lambda m: fold_digits(m.group(0)), text)


@dataclass
class RawMatch:
    start: int
    end: int
    type: EntityType
    score: float
    source: str
    text: str = ""
    reason: str = ""
    category: Category | None = None   # override of the type's default category (custom patterns)


@dataclass
class DetectContext:
    profile: str = "general"           # general | tax
    is_ocr: bool = False
    excluded_spans: list[tuple[int, int]] = field(default_factory=list)   # dollar amounts etc.
    file_id: str = ""

    def overlaps_excluded(self, s: int, e: int) -> bool:
        return any(s < xe and xs < e for xs, xe in self.excluded_spans)


class TextDetector(Protocol):
    name: str

    def detect(self, text: str, ctx: DetectContext) -> list[RawMatch]: ...
