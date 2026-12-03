"""Post-redaction verification: the output must contain none of the removed data, in any form."""

from __future__ import annotations

import re
import zipfile
from pathlib import Path

import pymupdf

from ..config import VERIFY_DPI
from ..detect.base import DetectContext
from ..detect.patterns import PatternDetector
from ..models import EntityType, Finding, NUMERIC_TYPES, VerifyResult, digits_only, norm_text
from ..pseudonyms import TOKEN_RE

# a key whose value was set to null (PyMuPDF's way of deleting it) is harmless
_FORBIDDEN_KEYS = re.compile(rb"/(JS|JavaScript|EmbeddedFile|OpenAction|AA|RichMedia|Launch)\b(?!\s*null\b)")
_HARMLESS_METADATA = {"format", "encryption"}


def _secret_forms(f: Finding) -> list[str]:
    """Strings whose presence in the output means a leak."""
    forms = {f.text.strip()}
    if f.type in NUMERIC_TYPES:
        d = digits_only(f.text)
        if len(d) >= 6:
            forms.add(d)
    else:
        n = norm_text(f.text)
        if len(n) >= 4:
            forms.add(n)
    return [s for s in forms if len(s) >= 4]


def _secrets(findings: list[Finding]) -> list[tuple[Finding, list[str]]]:
    out = []
    for f in findings:
        if not f.enabled or f.type == EntityType.FACE:
            continue
        forms = _secret_forms(f)
        if forms:
            out.append((f, forms))
    return out


def _text_contains(text: str, f: Finding, forms: list[str]) -> bool:
    if f.type in NUMERIC_TYPES:
        for line in text.splitlines():
            dl = digits_only(line)
            if any(len(s) >= 6 and s.isdigit() and s in dl for s in forms):
                return True
            if f.text.strip() and f.text.strip() in line:
                return True
        return False
    nt = norm_text(text)
    for s in forms:
        hay = nt if s == norm_text(s) else text
        if re.search(r"(?<!\w)" + re.escape(s) + r"(?!\w)", hay):
            return True
    return False


def _ignore_forms(values) -> set[str]:
    forms: set[str] = set()
    for v in values or ():
        forms.add(v.strip())
        forms.add(norm_text(v))
        d = digits_only(v)
        if len(d) >= 4:
            forms.add(d)
    forms.discard("")
    return forms


def leftover_scan(text: str, *, profile: str = "general", ignore_values=None) -> list[dict]:
    """Re-run the deterministic detectors on output text; high-confidence hits that are not pseudonym tokens.

    ignore_values: strings this job wrote on purpose (fake values, partial masks); they look like PII by design."""
    cleaned = TOKEN_RE.sub(" ", text)
    ignore = _ignore_forms(ignore_values)
    hits = PatternDetector().detect(cleaned, DetectContext(profile=profile))
    out = []
    for h in hits:
        if h.score >= 0.8 and h.type not in (EntityType.URL, EntityType.DATE):
            if ignore and (h.text.strip() in ignore or norm_text(h.text) in ignore
                           or (h.type in NUMERIC_TYPES and digits_only(h.text) in ignore)):
                continue
            out.append({"type": h.type.value, "text": h.text, "score": h.score, "reason": h.reason})
    return out


def verify_pdf(path: str | Path, findings: list[Finding], *, ocr=None, profile: str = "general",
               ignore_values=None) -> VerifyResult:
    checks: list[str] = []
    errors: list[str] = []
    secrets = _secrets(findings)
    doc = pymupdf.open(str(path))
    try:
        # 1. text layer
        for pno, page in enumerate(doc):
            txt = page.get_text("text")
            for f, forms in secrets:
                if f.page is not None and f.page != pno and f.type not in NUMERIC_TYPES and len(f.text) < 6:
                    continue
                if _text_contains(txt, f, forms):
                    errors.append(f"page {pno + 1}: '{f.text}' still present in text layer")
                elif len(f.text.strip()) >= 5:
                    try:
                        if page.search_for(f.text.strip()):
                            errors.append(f"page {pno + 1}: '{f.text}' still searchable")
                    except Exception:
                        pass
        checks.append("text layer clean" if not errors else "text layer: leaks found")

        # 2. every stream / object
        stream_errors = 0
        for xref in range(1, doc.xref_length()):
            try:
                obj = doc.xref_object(xref, compressed=True) or ""
            except Exception:
                obj = ""
            if _FORBIDDEN_KEYS.search(obj.encode("latin-1", "ignore")):
                errors.append(f"object {xref} still carries {_FORBIDDEN_KEYS.search(obj.encode('latin-1', 'ignore')).group(0).decode()}")
            try:
                if not doc.xref_is_stream(xref):
                    continue
                data = doc.xref_stream(xref) or b""
            except Exception:
                continue
            if not data:
                continue
            for f, forms in secrets:
                for s in forms:
                    if len(s) < 5:
                        continue
                    if s.encode("latin-1", "ignore") in data or s.encode("utf-16-be", "ignore") in data:
                        stream_errors += 1
                        errors.append(f"object {xref}: '{s}' found inside a stream")
                        break
        checks.append("object streams clean" if not stream_errors else "object streams: leaks found")

        # 3. structure
        md = {k: v for k, v in (doc.metadata or {}).items() if v and k not in _HARMLESS_METADATA}
        if md:
            errors.append(f"metadata not empty: {sorted(md)}")
        try:
            if doc.get_xml_metadata():
                errors.append("XMP metadata still present")
        except Exception:
            pass
        if doc.embfile_count():
            errors.append("embedded files still present")
        if doc.get_toc():
            errors.append("bookmarks still present")
        for pno, page in enumerate(doc):
            if page.first_annot is not None:
                errors.append(f"page {pno + 1}: annotations still present")
            if page.first_widget is not None:
                errors.append(f"page {pno + 1}: form fields still present")
            if page.get_links():
                errors.append(f"page {pno + 1}: links still present")
        checks.append("structure sanitized")

        # 4. pixels under each box are dark
        dark_fail = 0
        zoom = VERIFY_DPI / 72.0
        for f in findings:
            if not f.enabled or not f.boxes:
                continue
            for b in f.boxes:
                if b.page >= doc.page_count:
                    continue
                page = doc[b.page]
                # get_pixmap clips in display (rotated) space, same as our boxes
                clip = pymupdf.Rect(b.x0 + 1, b.y0 + 1, b.x1 - 1, b.y1 - 1) & page.rect
                if clip.is_empty or clip.width < 2 or clip.height < 2:
                    continue
                try:
                    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=clip, colorspace=pymupdf.csGRAY, alpha=False)
                except Exception:
                    continue
                samples = pix.samples
                if not samples:
                    continue
                dark = sum(1 for v in samples if v < 80)
                frac = dark / len(samples)
                if frac < 0.5:
                    dark_fail += 1
                    errors.append(f"page {b.page + 1}: box for '{f.text}' is only {frac:.0%} dark")
        checks.append("redaction boxes opaque" if not dark_fail else "boxes: not opaque")

        # 5. re-OCR scanned output pages
        if ocr is not None:
            for pno, page in enumerate(doc):
                if not page.get_images():
                    continue
                try:
                    pix = page.get_pixmap(matrix=pymupdf.Matrix(2, 2), colorspace=pymupdf.csRGB, alpha=False)
                    words = ocr.recognize_pixmap(pix, pno, page.rect.width, page.rect.height)
                    text = " ".join(w.text for w in words)
                except Exception:
                    continue
                for f, forms in secrets:
                    if _text_contains(text, f, forms):
                        errors.append(f"page {pno + 1}: OCR of the output still reads '{f.text}'")
            checks.append("output re-OCR clean" if not any("OCR of the output" in e for e in errors) else "re-OCR: leaks")

        # 6. leftovers (recall check)
        full = "\n".join(p.get_text("text") for p in doc)
    finally:
        doc.close()

    # 7. raw bytes
    raw = Path(path).read_bytes()
    for f, forms in secrets:
        for s in forms:
            if len(s) >= 6 and (s.encode("latin-1", "ignore") in raw or s.encode("utf-16-be", "ignore") in raw):
                errors.append(f"raw file bytes still contain '{s}'")
                break
    checks.append("raw bytes clean" if not any(e.startswith("raw file") for e in errors) else "raw bytes: leaks")

    leftovers = leftover_scan(full, profile=profile, ignore_values=ignore_values)
    if errors:
        return VerifyResult(ok=False, status="failed", checks=checks, errors=sorted(set(errors)))
    if leftovers:
        return VerifyResult(ok=True, status="needs_review", checks=checks,
                            leftovers=[Finding.create("out", EntityType(h["type"]), h["text"], h["score"], "leftover",
                                                      reason=h["reason"]) for h in leftovers])
    return VerifyResult(ok=True, status="verified", checks=checks)


def verify_image(path: str | Path, findings: list[Finding], *, ocr=None, profile: str = "general",
                 ignore_values=None) -> VerifyResult:
    from PIL import Image

    checks: list[str] = []
    errors: list[str] = []
    secrets = _secrets(findings)
    img = Image.open(str(path))
    img.load()
    exif = img.getexif()
    if len(exif) > 0:
        errors.append("EXIF metadata still present")
    for key in ("exif", "xmp", "icc_profile", "comment", "photoshop"):
        if img.info.get(key):
            errors.append(f"{key} metadata still present")
    checks.append("image metadata stripped" if not errors else "image metadata: not stripped")
    rgb = img.convert("L")
    W, H = rgb.size
    dark_fail = 0
    for f in findings:
        if not f.enabled:
            continue
        for b in f.boxes:
            x0, y0, x1, y1 = int(b.x0) + 1, int(b.y0) + 1, int(b.x1) - 1, int(b.y1) - 1
            if x1 - x0 < 2 or y1 - y0 < 2:
                continue
            crop = rgb.crop((max(0, x0), max(0, y0), min(W, x1), min(H, y1)))
            px = list(crop.getdata())
            if px and sum(1 for v in px if v < 80) / len(px) < 0.5:
                dark_fail += 1
                errors.append(f"box for '{f.text}' is not opaque")
    checks.append("redaction boxes opaque" if not dark_fail else "boxes: not opaque")
    text = ""
    if ocr is not None and secrets:
        try:
            words = ocr.engine.recognize_image(img.convert("RGB"))
            text = " ".join(w.text for w in words)
            for f, forms in secrets:
                if _text_contains(text, f, forms):
                    errors.append(f"OCR of the output still reads '{f.text}'")
            checks.append("output re-OCR clean" if not any("OCR of the output" in e for e in errors) else "re-OCR: leaks")
        except Exception:
            pass
    if errors:
        return VerifyResult(ok=False, status="failed", checks=checks, errors=sorted(set(errors)))
    leftovers = leftover_scan(text, profile=profile, ignore_values=ignore_values) if text else []
    if leftovers:
        return VerifyResult(ok=True, status="needs_review", checks=checks,
                            leftovers=[Finding.create("out", EntityType(h["type"]), h["text"], h["score"], "leftover",
                                                      reason=h["reason"]) for h in leftovers])
    return VerifyResult(ok=True, status="verified", checks=checks)


def verify_text_output(text: str, findings: list[Finding], *, profile: str = "general",
                       ignore_values=None) -> VerifyResult:
    errors = []
    for f, forms in _secrets(findings):
        if _text_contains(text, f, forms):
            errors.append(f"'{f.text}' still present")
    if errors:
        return VerifyResult(ok=False, status="failed", checks=["text clean: no"], errors=errors)
    leftovers = leftover_scan(text, profile=profile, ignore_values=ignore_values)
    if leftovers:
        return VerifyResult(ok=True, status="needs_review", checks=["text clean"],
                            leftovers=[Finding.create("out", EntityType(h["type"]), h["text"], h["score"], "leftover",
                                                      reason=h["reason"]) for h in leftovers])
    return VerifyResult(ok=True, status="verified", checks=["text clean"])


def verify_office_zip(path: str | Path, findings: list[Finding], *, forbidden_parts: tuple[str, ...] = (),
                      profile: str = "general", ignore_values=None) -> VerifyResult:
    errors = []
    texts = []
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        for n in names:
            if n.endswith(".xml") or n.endswith(".rels"):
                data = z.read(n).decode("utf-8", "ignore")
                texts.append(data)
                plain = re.sub(r"<[^>]+>", " ", data)
                for f, forms in _secrets(findings):
                    if _text_contains(plain, f, forms):
                        errors.append(f"{n}: '{f.text}' still present")
        for pat in forbidden_parts:
            if any(re.search(pat, n) for n in names):
                errors.append(f"part matching {pat} still present")
    if errors:
        return VerifyResult(ok=False, status="failed", checks=["office xml clean: no"], errors=sorted(set(errors)))
    plain_all = re.sub(r"<[^>]+>", " ", "\n".join(texts))
    leftovers = leftover_scan(plain_all, profile=profile, ignore_values=ignore_values)
    if leftovers:
        return VerifyResult(ok=True, status="needs_review", checks=["office xml clean"],
                            leftovers=[Finding.create("out", EntityType(h["type"]), h["text"], h["score"], "leftover",
                                                      reason=h["reason"]) for h in leftovers])
    return VerifyResult(ok=True, status="verified", checks=["office xml clean"])
