"""Unified word → line → page text model.

Both the PDF text layer and OCR produce `Word`s with boxes in display space (points, origin top-left).
Lines join words with single spaces and keep a char → (word, char) map, so a regex or NER span over the
reconstructed text can be mapped back to exact boxes:
  * whole word covered            → the word's box
  * part of a text-layer word     → union of the covered glyph boxes (exact)
  * part of an OCR word           → proportional slice of the word box
A match inside a longer token (``SSN:123-45-6789``) therefore leaves ``SSN:`` visible.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .models import Box


@dataclass
class Word:
    text: str
    box: Box
    conf: float = 1.0
    source: str = "pdf"                 # pdf | vision | rapidocr
    char_boxes: list[Box] | None = None  # exact glyph boxes (text layer only)


@dataclass
class Line:
    words: list[Word]
    text: str = ""
    char_map: list[tuple[int, int] | None] = field(default_factory=list)
    box: Box | None = None

    def __post_init__(self) -> None:
        if not self.text:
            self.rebuild()

    def rebuild(self) -> None:
        parts: list[str] = []
        cmap: list[tuple[int, int] | None] = []
        for wi, w in enumerate(self.words):
            if wi:
                parts.append(" ")
                cmap.append(None)
            parts.append(w.text)
            cmap.extend((wi, ci) for ci in range(len(w.text)))
        self.text = "".join(parts)
        self.char_map = cmap
        if self.words:
            b = self.words[0].box
            for w in self.words[1:]:
                b = b.union(w.box)
            self.box = b

    @property
    def height(self) -> float:
        return self.box.height if self.box else 0.0

    @property
    def cy(self) -> float:
        return (self.box.y0 + self.box.y1) / 2 if self.box else 0.0

    def span_to_boxes(self, start: int, end: int) -> list[Box]:
        """Boxes covering text[start:end]; returns one union box (per line) or [] if nothing is covered."""
        covered: dict[int, list[int]] = {}
        for i in range(max(0, start), min(end, len(self.char_map))):
            m = self.char_map[i]
            if m is None:
                continue
            wi, ci = m
            covered.setdefault(wi, [ci, ci])
            covered[wi][0] = min(covered[wi][0], ci)
            covered[wi][1] = max(covered[wi][1], ci)
        rects: list[Box] = []
        for wi, (cs, ce) in covered.items():
            w = self.words[wi]
            ce += 1
            if cs == 0 and ce >= len(w.text):
                rects.append(w.box)
            elif w.char_boxes and len(w.char_boxes) == len(w.text):
                b = w.char_boxes[cs]
                for cb in w.char_boxes[cs + 1:ce]:
                    b = b.union(cb)
                rects.append(b)
            else:
                fx = w.box.width / max(1, len(w.text))
                rects.append(Box(page=w.box.page, x0=w.box.x0 + cs * fx, y0=w.box.y0, x1=w.box.x0 + ce * fx, y1=w.box.y1))
        if not rects:
            return []
        u = rects[0]
        for r in rects[1:]:
            u = u.union(r)
        # use the line's vertical extent so adjacent words merge into one clean bar
        if self.box is not None:
            u = Box(page=u.page, x0=u.x0, y0=min(u.y0, self.box.y0), x1=u.x1, y1=max(u.y1, self.box.y1))
        return [u]

    def word_span(self, wi: int) -> tuple[int, int]:
        """Char span of word `wi` within this line's text."""
        start = sum(len(w.text) + 1 for w in self.words[:wi])
        return start, start + len(self.words[wi].text)

    def words_in_span(self, start: int, end: int) -> list[Word]:
        seen: list[int] = []
        for i in range(max(0, start), min(end, len(self.char_map))):
            m = self.char_map[i]
            if m is not None and m[0] not in seen:
                seen.append(m[0])
        return [self.words[i] for i in seen]


@dataclass
class PageText:
    page: int
    width: float
    height: float
    lines: list[Line]
    text: str = ""
    line_starts: list[int] = field(default_factory=list)
    is_scanned: bool = False
    engine: str = "pdf"

    def __post_init__(self) -> None:
        self.rebuild()

    def rebuild(self) -> None:
        starts: list[int] = []
        pos = 0
        parts: list[str] = []
        for i, ln in enumerate(self.lines):
            if i:
                pos += 1  # newline
            starts.append(pos)
            parts.append(ln.text)
            pos += len(ln.text)
        self.text = "\n".join(parts)
        self.line_starts = starts

    def line_at(self, offset: int) -> int:
        """Index of the line containing page-text offset."""
        lo, hi = 0, len(self.line_starts) - 1
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if self.line_starts[mid] <= offset:
                lo = mid
            else:
                hi = mid - 1
        return lo

    def span_to_boxes(self, start: int, end: int) -> list[Box]:
        """Map a span over `text` (may cross lines) to one box per line."""
        if not self.lines or end <= start:
            return []
        boxes: list[Box] = []
        first = self.line_at(start)
        last = self.line_at(max(start, end - 1))
        for li in range(first, last + 1):
            ls = self.line_starts[li]
            line = self.lines[li]
            s = max(0, start - ls)
            e = min(len(line.text), end - ls)
            if e > s:
                boxes.extend(line.span_to_boxes(s, e))
        return boxes

    def word_span(self, li: int, wi: int) -> tuple[int, int]:
        s, e = self.lines[li].word_span(wi)
        return self.line_starts[li] + s, self.line_starts[li] + e

    @property
    def words(self) -> list[Word]:
        return [w for ln in self.lines for w in ln.words]


def group_words_into_lines(words: list[Word]) -> list[Line]:
    """Cluster words into lines by vertical overlap, then order left→right and top→bottom."""
    if not words:
        return []
    ws = sorted(words, key=lambda w: ((w.box.y0 + w.box.y1) / 2, w.box.x0))
    lines: list[list[Word]] = []
    centers: list[float] = []
    heights: list[float] = []
    for w in ws:
        cy = (w.box.y0 + w.box.y1) / 2
        h = max(w.box.height, 1.0)
        placed = False
        # search recent lines first (words are y-sorted, so the matching line is near the end)
        for li in range(len(lines) - 1, max(-1, len(lines) - 6), -1):
            tol = 0.5 * min(h, heights[li])
            if abs(cy - centers[li]) <= tol:
                lines[li].append(w)
                n = len(lines[li])
                centers[li] = (centers[li] * (n - 1) + cy) / n
                heights[li] = max(heights[li], h)
                placed = True
                break
        if not placed:
            lines.append([w])
            centers.append(cy)
            heights.append(h)
    out: list[Line] = []
    for ws_ in lines:
        ws_.sort(key=lambda w: w.box.x0)
        # column-aware: a horizontal gap much wider than a word space starts a new line segment
        seg: list[Word] = []
        for w in ws_:
            if seg:
                prev = seg[-1]
                h = max(prev.box.height, w.box.height, 4.0)
                if w.box.x0 - prev.box.x1 > max(1.6 * h, 10.0):
                    out.append(Line(words=seg))
                    seg = []
            seg.append(w)
        if seg:
            out.append(Line(words=seg))
    out.sort(key=lambda ln: (round(ln.cy, 1), ln.box.x0 if ln.box else 0))
    return out


def build_page(page: int, width: float, height: float, words: list[Word], *, is_scanned: bool = False,
               engine: str = "pdf") -> PageText:
    return PageText(page=page, width=width, height=height, lines=group_words_into_lines(words),
                    is_scanned=is_scanned, engine=engine)
