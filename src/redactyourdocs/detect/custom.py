"""User-defined entity patterns from ~/Library/Application Support/Redact Your Docs/custom_patterns.yaml.

Each entry is ``{name, regex, context_words: [...], score, category}``. Hits are type CUSTOM with the entry's name as
reason (and as token family: ``[CASE_NUMBER_1]``). A context word within 40 characters (or on the same OCR line) raises
the score by 0.2. Invalid entries are reported and skipped; they can never crash a job.
"""

from __future__ import annotations

import os
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .. import config
from ..models import Category, EntityType
from .base import DetectContext, RawMatch

CONTEXT_WINDOW = 40
CONTEXT_BOOST = 0.2
MAX_PATTERNS = 200
MAX_REGEX_LEN = 500

DEFAULT_YAML = """# Custom entity patterns for Redact Your Docs (YAML list). Each entry:
#   name:          short label, becomes the token family: [CASE_NUMBER_1]
#   regex:         Python regular expression; a (?P<value>...) group narrows what is redacted
#   context_words: optional words that, within 40 characters (same line on scans), add 0.2 to the score
#   score:         0..1 confidence without context (default 0.6)
#   category:      names | emails | phones | ids | addresses | dates | financial | credentials | network | custom
#                  (default custom; "custom" patterns are always on, others follow the category toggles)
#
# - name: case number
#   regex: "(?<![\\\\w-])CA-\\\\d{4}-\\\\d{6}(?![\\\\w-])"
#   context_words: [case, docket, matter]
#   score: 0.7
#   category: ids
"""


@dataclass
class CustomPattern:
    name: str
    regex: re.Pattern
    context_words: list[str] = field(default_factory=list)
    score: float = 0.6
    category: Category = Category.custom

    def to_dict(self) -> dict:
        return {"name": self.name, "regex": self.regex.pattern, "context_words": list(self.context_words),
                "score": self.score, "category": self.category.value}


def parse_custom_patterns(text: str) -> tuple[list[CustomPattern], list[str]]:
    """Parse YAML text. Returns (valid patterns, human-readable errors for the invalid ones)."""
    errors: list[str] = []
    try:
        data = yaml.safe_load(text) if text and text.strip() else None
    except yaml.YAMLError as exc:
        return [], [f"not valid YAML: {str(exc).splitlines()[0]}"]
    if data is None:
        return [], []
    if isinstance(data, dict) and "patterns" in data:
        data = data["patterns"]
    if isinstance(data, dict):
        data = [data]
    if not isinstance(data, list):
        return [], ["expected a list of patterns (each with name, regex, context_words, score, category)"]
    out: list[CustomPattern] = []
    names: set[str] = set()
    for i, item in enumerate(data[:MAX_PATTERNS], start=1):
        where = f"pattern {i}"
        if not isinstance(item, dict):
            errors.append(f"{where}: must be a mapping with name/regex")
            continue
        name = str(item.get("name") or "").strip()
        if name:
            where = f"pattern {i} ('{name}')"
        if not name:
            errors.append(f"{where}: name is required")
            continue
        if len(name) > 40:
            errors.append(f"{where}: name must be at most 40 characters")
            continue
        if name.casefold() in names:
            errors.append(f"{where}: duplicate name")
            continue
        rx_src = item.get("regex")
        if not isinstance(rx_src, str) or not rx_src.strip():
            errors.append(f"{where}: regex is required")
            continue
        if len(rx_src) > MAX_REGEX_LEN:
            errors.append(f"{where}: regex longer than {MAX_REGEX_LEN} characters")
            continue
        try:
            rx = re.compile(rx_src)
        except re.error as exc:
            errors.append(f"{where}: regex error: {exc}")
            continue
        if rx.match("") is not None or rx.search("") is not None:
            errors.append(f"{where}: regex matches the empty string")
            continue
        words = item.get("context_words") or []
        if isinstance(words, str):
            words = [w for w in re.split(r"[,\n]", words)]
        if not isinstance(words, list) or not all(isinstance(w, (str, int, float)) for w in words):
            errors.append(f"{where}: context_words must be a list of words")
            continue
        words = [str(w).strip() for w in words if str(w).strip()]
        score = item.get("score", 0.6)
        try:
            score = float(score)
        except (TypeError, ValueError):
            errors.append(f"{where}: score must be a number between 0 and 1")
            continue
        if not 0.0 <= score <= 1.0:
            errors.append(f"{where}: score must be between 0 and 1")
            continue
        cat_raw = str(item.get("category") or "custom").strip().lower()
        try:
            category = Category(cat_raw)
        except ValueError:
            errors.append(f"{where}: unknown category '{cat_raw}' (one of {', '.join(c.value for c in Category)})")
            continue
        if category == Category.faces:
            errors.append(f"{where}: category 'faces' cannot be used for a text pattern")
            continue
        names.add(name.casefold())
        out.append(CustomPattern(name=name, regex=rx, context_words=words, score=round(score, 3), category=category))
    if len(data) > MAX_PATTERNS:
        errors.append(f"only the first {MAX_PATTERNS} patterns are used")
    return out, errors


def patterns_path() -> Path:
    return config.CUSTOM_PATTERNS_FILE


def read_yaml(path: Path | None = None) -> str:
    p = path or patterns_path()
    try:
        return p.read_text(encoding="utf-8")
    except FileNotFoundError:
        return DEFAULT_YAML
    except OSError:
        return ""


def write_yaml(text: str, path: Path | None = None) -> list[CustomPattern]:
    """Validate and save. Raises ValueError with the joined messages when any entry is invalid (nothing is written)."""
    patterns, errors = parse_custom_patterns(text)
    if errors:
        raise ValueError("; ".join(errors))
    p = path or patterns_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass
    _cache.clear()
    return patterns


_cache: dict[str, tuple[float, list[CustomPattern], list[str]]] = {}
_cache_lock = threading.Lock()


def load_custom_patterns(path: Path | None = None) -> tuple[list[CustomPattern], list[str]]:
    """Patterns from the YAML file (cached by mtime). A missing or unreadable file means no patterns, never an error."""
    p = path or patterns_path()
    try:
        mtime = p.stat().st_mtime
    except OSError:
        return [], []
    with _cache_lock:
        hit = _cache.get(str(p))
        if hit and hit[0] == mtime:
            return list(hit[1]), list(hit[2])
    try:
        patterns, errors = parse_custom_patterns(p.read_text(encoding="utf-8"))
    except OSError as exc:
        return [], [f"cannot read {p.name}: {exc}"]
    with _cache_lock:
        _cache[str(p)] = (mtime, patterns, errors)
    return list(patterns), list(errors)


def _line_bounds(text: str, s: int, e: int) -> tuple[int, int]:
    a = text.rfind("\n", 0, s) + 1
    b = text.find("\n", e)
    return a, (len(text) if b < 0 else b)


class CustomPatternDetector:
    name = "custom"

    def __init__(self, patterns: list[CustomPattern]) -> None:
        self.patterns = patterns

    def detect(self, text: str, ctx: DetectContext) -> list[RawMatch]:
        out: list[RawMatch] = []
        for p in self.patterns:
            try:
                matches = list(p.regex.finditer(text))
            except Exception:  # noqa: BLE001 - a pathological pattern must never take the job down
                continue
            for m in matches:
                if "value" in p.regex.groupindex and m.group("value") is not None:
                    s, e = m.start("value"), m.end("value")
                else:
                    s, e = m.start(), m.end()
                if e <= s:
                    continue
                score = p.score
                if p.context_words:
                    if ctx.is_ocr:
                        a, b = _line_bounds(text, s, e)
                    else:
                        a, b = max(0, s - CONTEXT_WINDOW), min(len(text), e + CONTEXT_WINDOW)
                    window = text[a:s] + " " + text[e:b]
                    if any(re.search(r"(?<!\w)" + re.escape(w) + r"(?!\w)", window, re.IGNORECASE) for w in p.context_words):
                        score = round(min(1.0, score + CONTEXT_BOOST), 3)
                out.append(RawMatch(s, e, EntityType.CUSTOM, score, f"custom:{p.name}", text[s:e], p.name,
                                    category=p.category))
        out.sort(key=lambda r: (r.start, -r.end))
        return out
