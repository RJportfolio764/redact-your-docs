"""PDF page classification and text-layer extraction into display-space Words."""

from __future__ import annotations

from dataclasses import dataclass

import pymupdf

from ..config import IMAGE_COVER_THRESHOLD, SCANNED_MIN_CHARS
from ..models import Box
from ..textmap import PageText, Word, build_page


@dataclass
class PageClass:
    kind: str          # text | scanned | hybrid | empty
    n_chars: int
    image_cover: float


def classify_page(page: pymupdf.Page) -> PageClass:
    text = page.get_text("text")
    n_chars = sum(1 for ch in text if not ch.isspace())
    prect = page.rect
    parea = max(1.0, prect.width * prect.height)
    cover = 0.0
    try:
        for img in page.get_images(full=True):
            for r in page.get_image_rects(img[0]):
                r = r & prect
                if not r.is_empty:
                    cover += r.width * r.height
    except Exception:
        pass
    cover = min(1.0, cover / parea)
    if n_chars < SCANNED_MIN_CHARS and cover >= 0.2:
        kind = "scanned"
    elif n_chars < SCANNED_MIN_CHARS:
        kind = "empty" if n_chars == 0 and cover < 0.05 else "scanned"
    elif cover >= IMAGE_COVER_THRESHOLD:
        kind = "hybrid"
    else:
        kind = "text"
    return PageClass(kind, n_chars, cover)


def _to_display(r: pymupdf.Rect, page: pymupdf.Page, pno: int) -> Box:
    rr = pymupdf.Rect(r) * page.rotation_matrix
    rr.normalize()
    return Box(page=pno, x0=rr.x0, y0=rr.y0, x1=rr.x1, y1=rr.y1)


def extract_words(page: pymupdf.Page, pno: int) -> list[Word]:
    """Words with exact glyph boxes from the text layer, in display space."""
    words: list[Word] = []
    try:
        raw = page.get_text("rawdict", sort=True, flags=pymupdf.TEXTFLAGS_TEXT & ~pymupdf.TEXT_PRESERVE_LIGATURES)
    except TypeError:
        raw = page.get_text("rawdict", sort=True)
    for block in raw.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            for span in line.get("spans", []):
                cur_chars: list[dict] = []

                def flush() -> None:
                    if not cur_chars:
                        return
                    text = "".join(c["c"] for c in cur_chars)
                    cboxes = [_to_display(pymupdf.Rect(c["bbox"]), page, pno) for c in cur_chars]
                    b = cboxes[0]
                    for cb in cboxes[1:]:
                        b = b.union(cb)
                    if text.strip():
                        words.append(Word(text=text, box=b, conf=1.0, source="pdf", char_boxes=cboxes))
                    cur_chars.clear()

                for ch in span.get("chars", []):
                    c = ch.get("c", "")
                    if c.isspace() or c == " ":
                        flush()
                    else:
                        cur_chars.append(ch)
                flush()
    return words


def page_text_from_layer(page: pymupdf.Page, pno: int) -> PageText:
    r = page.rect
    return build_page(pno, r.width, r.height, extract_words(page, pno), is_scanned=False, engine="pdf")


def render_page(page: pymupdf.Page, dpi: int) -> pymupdf.Pixmap:
    zoom = dpi / 72.0
    return page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), colorspace=pymupdf.csRGB, alpha=False)
