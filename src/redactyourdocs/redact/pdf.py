"""True PDF redaction with PyMuPDF: structure sanitize → mark → apply → scrub → save."""

from __future__ import annotations

import io
import re
from collections import defaultdict
from pathlib import Path

import pymupdf
from PIL import Image, ImageDraw

from ..config import FLATTEN_DPI
from ..models import Finding
from ..pseudonyms import PseudonymMap

pymupdf.TOOLS.set_small_glyph_heights(True)

_UNSUPPORTED_IMAGE_FILTERS = ("JBIG2Decode", "JPXDecode", "CCITTFaxDecode")


class PdfOpenError(Exception):
    pass


_TEXT_WIDGETS = ("Text", "ComboBox", "ListBox")


def collect_widget_words(doc: pymupdf.Document) -> dict[int, list]:
    """Field values read straight from the form fields (before any flattening), as Words at the field rectangles.

    Many government forms (IRS 1040) render field text through appearance streams whose glyphs cannot be mapped
    back to characters, so the baked page text is empty where the SSN was. Reading the values directly makes
    detection independent of how the field is drawn.
    """
    from ..models import Box
    from ..textmap import Word

    out: dict[int, list] = {}
    for pno in range(doc.page_count):
        page = doc[pno]
        for w in page.widgets():
            try:
                if w.field_type_string not in _TEXT_WIDGETS:
                    continue
                val = w.field_value
                if not isinstance(val, str) or not val.strip():
                    continue
                r = pymupdf.Rect(w.rect) * page.rotation_matrix
                r.normalize()
            except Exception:
                continue
            box = Box(page=pno, x0=r.x0, y0=r.y0, x1=r.x1, y1=r.y1)
            out.setdefault(pno, []).append(Word(text=val.strip(), box=box, conf=1.0, source="widget"))
    return out


def _null_field_values(doc: pymupdf.Document, xref: int) -> None:
    """Remove /V and /DV from a field dict and its parents (values can sit on the parent of a widget)."""
    seen = set()
    while xref and xref not in seen:
        seen.add(xref)
        for key in ("V", "DV", "RV"):
            try:
                doc.xref_set_key(xref, key, "null")
            except Exception:
                pass
        try:
            parent = doc.xref_get_key(xref, "Parent")
            xref = int(parent[1].split()[0]) if parent[0] == "xref" else 0
        except Exception:
            xref = 0


def _blank_widgets(doc: pymupdf.Document, blank_boxes: dict[int, list]) -> int:
    """Delete every text field whose rectangle intersects a box to be redacted (before baking) and wipe its value
    from the field dictionary, so neither the appearance stream nor the form data carries it."""
    n = 0
    for pno, boxes in blank_boxes.items():
        if pno >= doc.page_count or not boxes:
            continue
        page = doc[pno]
        victims = []
        for w in page.widgets():
            try:
                if w.field_type_string not in _TEXT_WIDGETS:
                    continue
                r = pymupdf.Rect(w.rect) * page.rotation_matrix
                r.normalize()
                if any(r.x0 < b.x1 and b.x0 < r.x1 and r.y0 < b.y1 and b.y0 < r.y1 for b in boxes):
                    victims.append(w.xref)
            except Exception:
                continue
        for xref in victims:
            _null_field_values(doc, xref)
            # the appearance stream is what bake would draw: drop it too, so even a failed delete renders nothing
            for key in ("AP", "MK"):
                try:
                    doc.xref_set_key(xref, key, "null")
                except Exception:
                    pass
        for w in list(page.widgets()):
            if w.xref in victims:
                try:
                    page.delete_widget(w)
                    n += 1
                except Exception:
                    pass
    return n


def open_and_sanitize(path: str | Path, *, password: str | None = None, extras: dict | None = None,
                      blank_boxes: dict[int, list] | None = None) -> tuple[pymupdf.Document, list[str]]:
    """Open a document and make hidden/structured content visible and inert BEFORE detection.

    Form-field values become page content (bake), annotations/links/embedded files/actions are removed,
    bookmarks dropped, optional-content layers switched on. Returns (doc, warnings).
    `extras["widget_words"]` receives the field values as Words (see collect_widget_words); `blank_boxes`
    erases field values under boxes that are about to be redacted so they are never rendered.
    """
    warnings: list[str] = []
    try:
        doc = pymupdf.open(str(path))
    except Exception as exc:  # noqa: BLE001
        raise PdfOpenError(f"cannot open: {exc}") from exc
    if doc.needs_pass:
        if not (password and doc.authenticate(password)) and not doc.authenticate(""):
            doc.close()
            raise PdfOpenError("PDF is encrypted; a password is required")
    if not doc.is_pdf:
        pdfbytes = doc.convert_to_pdf()
        doc.close()
        doc = pymupdf.open("pdf", pdfbytes)
        warnings.append("converted to PDF")

    cat = doc.pdf_catalog()
    try:
        xfa = doc.xref_get_key(cat, "AcroForm/XFA")
        if xfa and xfa[0] not in ("null", None):
            # hybrid AcroForm/XFA (IRS forms): the visible values live in the AcroForm fields, which we read directly;
            # the XFA packet is dropped so no copy of the data survives in it
            doc.xref_set_key(cat, "AcroForm/XFA", "null")
            warnings.append("removed the XFA data packet (hybrid form)")
    except Exception:
        pass

    n_widgets = sum(1 for p in doc for _ in p.widgets())
    if n_widgets:
        if extras is not None:
            extras["widget_words"] = collect_widget_words(doc)
        if blank_boxes:
            n_blanked = _blank_widgets(doc, blank_boxes)
            if n_blanked:
                warnings.append(f"erased {n_blanked} form-field value(s) before flattening")
        try:
            for p in doc:
                for w in p.widgets():
                    try:
                        w.update()
                    except Exception:
                        pass
            doc.bake(annots=False, widgets=True)
            # the field dictionaries (with their /V values) are still reachable through the AcroForm tree: cut it
            try:
                doc.xref_set_key(cat, "AcroForm", "null")
            except Exception:
                pass
            # reopen from bytes with full garbage collection: no stale objects and no orphaned field data survive
            data = doc.tobytes(garbage=4, clean=True)
            doc.close()
            doc = pymupdf.open("pdf", data)
            cat = doc.pdf_catalog()
            warnings.append(f"flattened {n_widgets} form field(s) into page content")
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"could not flatten form fields: {exc}")

    n_annots = n_links = 0
    for pno in range(doc.page_count):
        page = doc[pno]
        for link in page.get_links():
            page.delete_link(link)
            n_links += 1
        annot = page.first_annot
        while annot:
            try:
                annot = page.delete_annot(annot)
                n_annots += 1
            except Exception:
                break
        w = page.first_widget
        while w:
            try:
                w = page.delete_widget(w)
            except Exception:
                break
        try:
            doc.xref_set_key(page.xref, "AA", "null")
        except Exception:
            pass
    if n_annots:
        warnings.append(f"removed {n_annots} annotation(s)/comment(s)")
    if n_links:
        warnings.append(f"removed {n_links} link(s)")

    names = doc.embfile_names()
    for name in list(names):
        try:
            doc.embfile_del(name)
        except Exception:
            pass
    if names:
        warnings.append(f"removed {len(names)} embedded file(s)")

    for key in ("OpenAction", "AA", "Names/JavaScript"):
        try:
            doc.xref_set_key(cat, key, "null")
        except Exception:
            pass
    try:
        if doc.get_toc():
            doc.set_toc([])
            warnings.append("removed bookmarks")
    except Exception:
        pass
    try:
        ocgs = doc.get_ocgs()
        if ocgs:
            doc.set_layer(-1, on=list(ocgs.keys()))
            warnings.append(f"{len(ocgs)} optional-content layer(s) found; all switched on so hidden text is scanned")
    except Exception:
        pass
    return doc, warnings


def page_has_unsupported_images(doc: pymupdf.Document, page: pymupdf.Page) -> bool:
    try:
        for img in page.get_images(full=True):
            flt = doc.xref_get_key(img[0], "Filter")[1] or ""
            if any(f in flt for f in _UNSUPPORTED_IMAGE_FILTERS):
                return True
    except Exception:
        return False
    return False


def _rect_for_box(page: pymupdf.Page, box) -> pymupdf.Rect:
    """Display-space box → unrotated page space, padded slightly so glyph edges are covered."""
    r = pymupdf.Rect(box.x0, box.y0, box.x1, box.y1) * page.derotation_matrix
    r.normalize()
    r = pymupdf.Rect(r.x0 - 0.5, r.y0 - 0.3, r.x1 + 0.5, r.y1 + 0.3)
    if r.height < 2:
        r = pymupdf.Rect(r.x0, r.y0 - 1, r.x1, r.y1 + 1)
    return r


def _slim(r: pymupdf.Rect) -> pymupdf.Rect:
    """Middle band of a box: still intersects every glyph on the line, never the lines above/below.

    apply_redactions deletes any character whose bbox *touches* the rectangle; with tight leading the
    ascender/descender boxes of neighbouring lines overlap the word box, so text removal uses this band.
    """
    h = r.height
    if h <= 3:
        return r
    inset = 0.3 * h
    return pymupdf.Rect(r.x0, r.y0 + inset, r.x1, r.y1 - inset)


def _draw_boxes(page: pymupdf.Page, rects: list[tuple[Finding, pymupdf.Rect]], style: str, pmap: PseudonymMap) -> None:
    shape = page.new_shape()
    for _, r in rects:
        shape.draw_rect(r)
    shape.finish(color=(0, 0, 0), fill=(0, 0, 0), width=0)
    shape.commit()
    if style == "black":
        return
    for f, r in rects:
        label = pmap.replacement(f, style)
        if label.startswith("█"):
            continue
        rot = page.rotation
        avail_w, avail_h = (r.width, r.height) if rot in (0, 180) else (r.height, r.width)
        # insert_textbox needs ~1.3× the font size of height; shrink until the label fits, else widen the box a touch
        fs = min(8.0, (avail_h - 0.5) / 1.3)
        while fs >= 4.0 and 0.56 * fs * len(label) > avail_w - 1:
            fs -= 0.5
        if fs < 4.0:
            continue
        box = pymupdf.Rect(r)
        for attempt in range(4):
            try:
                rc = page.insert_textbox(box, label, fontsize=fs, fontname="helv", color=(1, 1, 1),
                                         align=pymupdf.TEXT_ALIGN_CENTER, rotate=rot)
            except Exception:
                break
            if rc >= 0:
                break
            fs -= 0.5
            if fs < 4.0:
                # last resort: give the text box 2pt more height (the black box is already drawn; the text stays white)
                box = pymupdf.Rect(box.x0, box.y0 - 1, box.x1, box.y1 + 1)
                fs = 4.0


def flatten_page(doc: pymupdf.Document, pno: int, boxes: list, dpi: int = FLATTEN_DPI) -> None:
    """Replace a page with a rasterized copy that has the boxes burned in (fallback for images PyMuPDF cannot edit)."""
    page = doc[pno]
    w, h = page.rect.width, page.rect.height
    zoom = dpi / 72.0
    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), colorspace=pymupdf.csRGB, alpha=False)
    img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    draw = ImageDraw.Draw(img)
    for b in boxes:
        draw.rectangle([b.x0 * zoom, b.y0 * zoom, b.x1 * zoom, b.y1 * zoom], fill=(0, 0, 0))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    new = doc.new_page(pno=pno, width=w, height=h)
    new.insert_image(new.rect, stream=buf.getvalue())
    doc.delete_page(pno + 1)


def flatten_all(doc: pymupdf.Document, dpi: int = FLATTEN_DPI) -> pymupdf.Document:
    out = pymupdf.open()
    zoom = dpi / 72.0
    for page in doc:
        pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), colorspace=pymupdf.csRGB, alpha=False)
        p = out.new_page(width=page.rect.width, height=page.rect.height)
        p.insert_image(p.rect, pixmap=pix)
    return out


def mark_and_apply(doc: pymupdf.Document, findings: list[Finding], *, style: str, pmap: PseudonymMap,
                   warnings: list[str] | None = None) -> int:
    """Add redaction annotations for every enabled finding box and apply them. Returns the number of boxes."""
    by_page: dict[int, list[tuple[Finding, object]]] = defaultdict(list)
    for f in findings:
        if not f.enabled:
            continue
        for b in f.boxes:
            by_page[b.page].append((f, b))
    total = 0
    for pno in sorted(by_page):
        if pno < 0 or pno >= doc.page_count:
            continue
        page = doc[pno]
        items = by_page[pno]
        if page_has_unsupported_images(doc, page):
            flatten_page(doc, pno, [b for _, b in items])
            if warnings is not None:
                warnings.append(f"page {pno + 1}: scan uses an image encoding that cannot be edited in place; page flattened")
            total += len(items)
            continue
        rects = [(f, _rect_for_box(page, b)) for f, b in items]
        # pass A: remove glyphs using the slim middle band (protects neighbouring lines)
        for _, r in rects:
            page.add_redact_annot(_slim(r), fill=False, cross_out=False)
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
                              text=pymupdf.PDF_REDACT_TEXT_REMOVE)
        # pass B: blank image pixels and covered vector art under the full box, keep (remaining) text
        for _, r in rects:
            page.add_redact_annot(r, fill=False, cross_out=False)
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_PIXELS,
                              graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED,
                              text=pymupdf.PDF_REDACT_TEXT_NONE)
        # visual: opaque black box with the pseudonym/label as real (white) text
        _draw_boxes(page, rects, style, pmap)
        total += len(rects)
    return total


def scrub(doc: pymupdf.Document, *, hidden_text: bool = True) -> None:
    """Acrobat 'Sanitize Document' equivalent."""
    doc.scrub(
        attached_files=True, clean_pages=True, embedded_files=True, hidden_text=hidden_text, javascript=True,
        metadata=True, redactions=True, redact_images=0, remove_links=True, reset_fields=True,
        reset_responses=True, thumbnails=True, xml_metadata=True,
    )
    try:
        doc.set_metadata({})
    except Exception:
        pass
    try:
        doc.del_xml_metadata()
    except Exception:
        try:
            doc.set_xml_metadata("")
        except Exception:
            pass
    cat = doc.pdf_catalog()
    for key in ("OCProperties", "OpenAction", "AA", "Names/JavaScript", "Names/EmbeddedFiles", "Outlines", "PageMode",
                "AcroForm"):
        try:
            doc.xref_set_key(cat, key, "null")
        except Exception:
            pass
    # sweep: any object still holding a script or action key (field actions, name trees, page /AA) loses it
    for xref in range(1, doc.xref_length()):
        try:
            obj = doc.xref_object(xref, compressed=True) or ""
        except Exception:
            continue
        if re.search(r"/(JS|JavaScript|AA|Launch|RichMedia)\b(?!\s*null\b)", obj):
            for key in ("JS", "JavaScript", "AA", "A", "Names", "RichMedia"):
                if re.search(rf"/{key}\b(?!\s*null\b)", obj):
                    try:
                        doc.xref_set_key(xref, key, "null")
                    except Exception:
                        pass
    for pno in range(doc.page_count):
        page = doc[pno]
        annot = page.first_annot
        while annot:
            try:
                annot = page.delete_annot(annot)
            except Exception:
                break


def save(doc: pymupdf.Document, out_path: str | Path) -> None:
    """Full (never incremental) save with garbage collection so pre-redaction objects are physically gone."""
    doc.save(str(out_path), garbage=4, deflate=True, clean=True, preserve_metadata=0)


def export_markdown(doc: pymupdf.Document) -> str:
    parts: list[str] = []
    for i, page in enumerate(doc):
        txt = page.get_text("text").strip()
        parts.append(f"<!-- page {i + 1} -->\n{txt}" if txt else f"<!-- page {i + 1}: no text layer -->")
    return "\n\n---\n\n".join(parts) + "\n"
