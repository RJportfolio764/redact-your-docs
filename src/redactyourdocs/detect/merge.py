"""Merge findings from all detectors: overlap resolution, allow/deny lists, propagation, category toggles."""

from __future__ import annotations

import re

import regex as fuzzy_re

from ..models import Category, EntityType, Finding, NUMERIC_TYPES, digits_only, norm_text
from ..textmap import PageText
from .base import fold_text

BOILERPLATE_ALLOW = {
    "internal revenue service", "department of the treasury", "social security administration", "irs",
    "form w-2", "form 1040", "wage and tax statement", "united states", "u.s.", "usa", "copy b", "copy c", "copy 2",
    "medicare", "social security", "federal", "state", "local", "employer", "employee", "payer", "recipient",
}

_PROPAGATE_TYPES = {EntityType.PERSON, EntityType.ORG, EntityType.ADDRESS, EntityType.EMAIL, EntityType.SSN,
                    EntityType.EIN, EntityType.ITIN, EntityType.TAX_ID, EntityType.ROUTING, EntityType.ACCOUNT,
                    EntityType.ID_NUMBER, EntityType.PHONE, EntityType.CARD, EntityType.IBAN, EntityType.CUSTOM}


def _span_overlap(a: tuple[int, int], b: tuple[int, int]) -> float:
    inter = max(0, min(a[1], b[1]) - max(a[0], b[0]))
    if inter <= 0:
        return 0.0
    return inter / max(1, min(a[1] - a[0], b[1] - b[0]))


def _box_overlap(f: Finding, g: Finding) -> float:
    best = 0.0
    for a in f.boxes:
        for b in g.boxes:
            if a.page != b.page or not a.intersects(b):
                continue
            ix = max(0.0, min(a.x1, b.x1) - max(a.x0, b.x0))
            iy = max(0.0, min(a.y1, b.y1) - max(a.y0, b.y0))
            inter = ix * iy
            best = max(best, inter / max(1e-6, min(a.area, b.area)))
    return best


def _overlap(f: Finding, g: Finding) -> float:
    if f.span is not None and g.span is not None:
        return _span_overlap(f.span, g.span) if f.location == g.location else 0.0
    if f.boxes and g.boxes:
        return _box_overlap(f, g)
    return 0.0


def _rank(f: Finding) -> tuple[int, float, int]:
    return (f.specificity(), f.score, len(f.text))


def _stitch(hi: Finding, lo: Finding, span: tuple[int, int]) -> str | None:
    """Text of the union of two overlapping spans in the same text unit, rebuilt from both findings' texts.

    Keeping only the longer text would drop the part that only the other finding covered (e.g. "1234 Elm" when
    "1234 Elm Street Apt 5B" overlaps "Street Apt 5B, Springfield"), and that part would then never be redacted.
    """
    start, end = span
    chars: list[str | None] = [None] * (end - start)
    for f in (lo, hi):  # hi last, so it wins if the two ever disagree
        s0 = f.span[0] - start
        if len(f.text) != f.span[1] - f.span[0]:
            return None  # text was normalised; offsets cannot be trusted
        for i, ch in enumerate(f.text):
            chars[s0 + i] = ch
    if any(c is None for c in chars):
        return None
    return "".join(chars)  # type: ignore[arg-type]


def _union(f: Finding, g: Finding) -> Finding:
    """Keep the higher-ranked finding, extend it with the other's geometry/sources."""
    hi, lo = (f, g) if _rank(f) >= _rank(g) else (g, f)
    boxes = list(hi.boxes)
    for b in lo.boxes:
        if not any(b.iou(x) > 0.95 for x in boxes):
            merged = False
            for i, x in enumerate(boxes):
                if x.page == b.page and abs(x.y0 - b.y0) < 0.6 * max(x.height, b.height) and (x.intersects(b) or abs(x.x1 - b.x0) < 6 or abs(b.x1 - x.x0) < 6):
                    boxes[i] = x.union(b)
                    merged = True
                    break
            if not merged:
                boxes.append(b)
    span = hi.span
    text = hi.text if len(hi.text) >= len(lo.text) else lo.text
    if hi.span and lo.span and hi.location == lo.location:
        span = (min(hi.span[0], lo.span[0]), max(hi.span[1], lo.span[1]))
        text = _stitch(hi, lo, span) or text
    return Finding(id=hi.id, type=hi.type, category=hi.category, text=text, score=max(hi.score, lo.score),
                   sources=list(dict.fromkeys(hi.sources + lo.sources)), page=hi.page, boxes=boxes, span=span,
                   location=hi.location, enabled=hi.enabled and lo.enabled,
                   reasons=list(dict.fromkeys(hi.reasons + lo.reasons)))


def resolve_overlaps(findings: list[Finding]) -> list[Finding]:
    """Group overlapping findings (≥50 % of the smaller one) and keep one per group."""
    items = sorted(findings, key=_rank, reverse=True)
    out: list[Finding] = []
    for f in items:
        merged = False
        for i, g in enumerate(out):
            if g.type == EntityType.FACE or f.type == EntityType.FACE:
                continue
            ov = _overlap(f, g)
            # different kinds of data on one row (a name box next to an SSN box) stay separate findings unless one
            # practically contains the other; same-category hits merge at 50 %
            same_kind = f.category == g.category or f.type == g.type
            if ov >= (0.5 if same_kind else 0.9):
                out[i] = _union(g, f)
                merged = True
                break
            if 0 < ov < 0.5 and f.span is not None and g.span is not None and f.location == g.location:
                # trim the lower-ranked finding (f) to its non-overlapping part
                fs, fe = f.span
                gs, ge = g.span
                if fs < gs:
                    f = f.model_copy(update={"span": (fs, gs), "text": f.text[: gs - fs]})
                elif fe > ge:
                    f = f.model_copy(update={"span": (ge, fe), "text": f.text[ge - fs:]})
        if not merged:
            out.append(f)
    return out


def apply_allow_list(findings: list[Finding], allow_terms: list[str], warnings: list[str] | None = None) -> list[Finding]:
    terms = {norm_text(t) for t in allow_terms if t.strip()} | BOILERPLATE_ALLOW
    kept: list[Finding] = []
    for f in findings:
        if f.type == EntityType.CUSTOM:
            kept.append(f)
            continue
        n = f.normalized()
        if n in terms or (f.type not in NUMERIC_TYPES and any(n and n in t for t in terms if len(t) > len(n))):
            if warnings is not None and f.type not in (EntityType.ORG,) or f.score >= 0.9:
                pass
            if warnings is not None and n not in BOILERPLATE_ALLOW:
                warnings.append(f"kept by allow-list: {f.text}")
            continue
        kept.append(f)
    return kept


class DenyDetector:
    """User terms that must always be redacted (fuzzy on OCR text)."""

    name = "deny"

    def __init__(self, terms: list[str]) -> None:
        self.terms = [t.strip() for t in terms if t.strip()]

    def detect(self, text: str, ctx):
        from .base import RawMatch

        out = []
        for t in self.terms:
            pat = r"\s+".join(fuzzy_re.escape(p) for p in t.split())
            if ctx.is_ocr and len(t) >= 6:
                pat = f"(?:{pat}){{e<=1}}"
            for m in fuzzy_re.finditer(pat, text, flags=fuzzy_re.IGNORECASE | fuzzy_re.BESTMATCH):
                if m.end() > m.start():
                    out.append(RawMatch(m.start(), m.end(), EntityType.CUSTOM, 1.0, "deny", m.group(0), f"always-redact term '{t}'"))
        return out


def _needles(findings: list[Finding]) -> list[tuple[Finding, str, str]]:
    """(finding, kind, needle). kind: digits | text | surname"""
    out = []
    seen: set[str] = set()
    for f in findings:
        if not f.enabled or f.type not in _PROPAGATE_TYPES or f.score < 0.7:
            continue
        if f.type in NUMERIC_TYPES:
            d = digits_only(f.text)
            if len(d) >= 6 and d not in seen:
                seen.add(d)
                out.append((f, "digits", d))
        else:
            n = norm_text(f.text)
            min_len = 4 if f.type in (EntityType.PERSON, EntityType.ORG) else 5
            if len(n) >= min_len and n not in seen and n not in BOILERPLATE_ALLOW:
                seen.add(n)
                out.append((f, "text", n))
            if f.type == EntityType.PERSON:
                parts = [p for p in re.split(r"[\s,]+", f.text.strip()) if p.strip(".")]
                if len(parts) >= 2:
                    surname = parts[-1].strip(".,")
                    if len(surname) >= 4 and surname.casefold() not in seen and surname[0].isupper():
                        seen.add(surname.casefold())
                        out.append((f, "surname", surname))
    return out


def propagate(findings: list[Finding], pages: list[PageText], text_units: dict[str, str], file_id: str,
              excluded_by_page: dict[int, list[tuple[int, int]]] | None = None) -> list[Finding]:
    """Redact every other occurrence of a found name/id anywhere in the file (fuzzy for OCR)."""
    needles = _needles(findings)
    if not needles:
        return []
    out: list[Finding] = []
    excluded_by_page = excluded_by_page or {}

    def emit(src: Finding, text: str, page=None, boxes=None, span=None, location=None):
        if page is not None and not boxes:
            return
        out.append(Finding.create(file_id, src.type, text, min(src.score, 0.85), "propagate", page=page, boxes=boxes,
                                  span=span, location=location,
                                  reason=f"same as '{src.text}'" + (f" (page {src.page + 1})" if src.page is not None else "")))

    def search(text: str, is_ocr: bool):
        hits: list[tuple[Finding, int, int, str]] = []
        folded = fold_text(text) if is_ocr else text
        for src, kind, needle in needles:
            if kind == "digits":
                pat = r"(?<!\d)" + r"[-\s.‐-―]?".join(needle) + r"(?!\d)"
                for m in re.finditer(pat, folded):
                    hits.append((src, m.start(), m.end(), text[m.start():m.end()]))
            elif kind == "text":
                words = [re.escape(w) for w in needle.split()]
                pat = r"(?<![\w])" + r"[\s,.]+".join(words) + r"(?![\w])"
                if is_ocr and len(needle) >= 8:
                    pat = f"(?:{pat}){{e<=1}}"
                    for m in fuzzy_re.finditer(pat, text, flags=fuzzy_re.IGNORECASE | fuzzy_re.BESTMATCH):
                        hits.append((src, m.start(), m.end(), m.group(0)))
                else:
                    for m in re.finditer(pat, text, flags=re.IGNORECASE):
                        hits.append((src, m.start(), m.end(), m.group(0)))
            else:  # surname: capitalized, whole word
                for m in re.finditer(r"(?<![\w'])" + re.escape(needle) + r"(?![\w'])", text):
                    hits.append((src, m.start(), m.end(), m.group(0)))
        return hits

    for pt in pages:
        excl = excluded_by_page.get(pt.page, [])
        for src, s, e, txt in search(pt.text, pt.is_scanned):
            if src.type in NUMERIC_TYPES and any(s < xe and xs < e for xs, xe in excl):
                continue
            emit(src, txt, page=pt.page, boxes=pt.span_to_boxes(s, e))
    for loc, text in text_units.items():
        for src, s, e, txt in search(text, False):
            emit(src, txt, span=(s, e), location=loc)
    return out


def apply_categories(findings: list[Finding], categories: list[Category]) -> None:
    """Disable findings of unticked categories. Always-redact terms, manual boxes and custom patterns filed under
    'custom' stay on; a custom pattern with another category (e.g. ids) follows that category's toggle."""
    on = set(categories)
    for f in findings:
        if f.category in on:
            continue
        if f.type == EntityType.CUSTOM and f.category == Category.custom:
            continue
        if any(s in ("deny", "manual") for s in f.sources):
            continue
        f.enabled = False


def run_custom_patterns(pages: list[PageText], text_units: dict[str, str], file_id: str,
                        patterns=None, warnings: list[str] | None = None) -> list[Finding]:
    """User-defined patterns from custom_patterns.yaml over every page (OCR-aware) and text unit."""
    from ..pipeline.runner import matches_to_page_findings, matches_to_text_findings
    from .base import DetectContext
    from .custom import CustomPatternDetector, load_custom_patterns

    if patterns is None:
        patterns, errors = load_custom_patterns()
        if errors and warnings is not None:
            for e in errors:
                msg = f"custom pattern skipped: {e}"
                if msg not in warnings:
                    warnings.append(msg)
    if not patterns:
        return []
    det = CustomPatternDetector(patterns)
    out: list[Finding] = []
    for pt in pages:
        out += matches_to_page_findings(pt, det.detect(pt.text, DetectContext(is_ocr=pt.is_scanned, file_id=file_id)), file_id)
    for loc, text in text_units.items():
        out += matches_to_text_findings(text, det.detect(text, DetectContext(file_id=file_id)), file_id, loc)
    return out


def merge_all(findings: list[Finding], *, pages: list[PageText], text_units: dict[str, str], file_id: str,
              allow_terms: list[str], categories: list[Category], propagate_enabled: bool = True,
              warnings: list[str] | None = None, excluded_by_page: dict[int, list[tuple[int, int]]] | None = None,
              custom_patterns=None) -> list[Finding]:
    """custom_patterns: list of CustomPattern to apply (None = load the user's custom_patterns.yaml, [] = none)."""
    findings = list(findings) + run_custom_patterns(pages, text_units, file_id, custom_patterns, warnings)
    merged = resolve_overlaps(findings)
    merged = apply_allow_list(merged, allow_terms, warnings)
    if propagate_enabled:
        extra = propagate(merged, pages, text_units, file_id, excluded_by_page)
        if extra:
            merged = resolve_overlaps(merged + extra)
            merged = apply_allow_list(merged, allow_terms, None)
    # dedupe by id, stable order: page, y, x / location, span
    seen: dict[str, Finding] = {}
    for f in merged:
        if f.id not in seen:
            seen[f.id] = f
    result = list(seen.values())
    result.sort(key=lambda f: (f.page if f.page is not None else 10**6, f.boxes[0].y0 if f.boxes else 0,
                               f.boxes[0].x0 if f.boxes else 0, f.location or "", f.span or (0, 0)))
    apply_categories(result, categories)
    return result
