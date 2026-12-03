"""PDF analyze/apply flow: open+sanitize → extract (text layer / OCR) → detect → merge; apply → scrub → save → verify."""

from __future__ import annotations

import gc
from pathlib import Path

import pymupdf

from ..config import OCR_DPI, PREVIEW_DPI
from ..detect.base import DetectContext
from ..detect.merge import DenyDetector, merge_all
from ..detect.patterns import PatternDetector
from ..detect.tax_forms import TaxFormDetector, classify_tax_form, drawings_as_boxes
from ..extract import ocr as ocrmod
from ..extract.pdf_text import classify_page, extract_words, page_text_from_layer, render_page
from ..models import FilePlan, Finding, JobOptions, PageInfo
from ..pseudonyms import PseudonymMap
from ..redact import pdf as pdfr
from ..redact.verify import verify_pdf
from ..textmap import PageText, Word, build_page
from .runner import matches_to_page_findings, run_detectors_on_page


def _merge_layer_and_ocr(layer: list[Word], ocr_words: list[Word]) -> list[Word]:
    """Hybrid pages: OCR words carry the positions that match the image; add text-layer words only where OCR saw nothing.

    Existing OCR layers are often shifted by a few points, so matching is by text + proximity, not strict overlap.
    """
    out = list(ocr_words)
    for lw in layer:
        lcx, lcy = (lw.box.x0 + lw.box.x1) / 2, (lw.box.y0 + lw.box.y1) / 2
        h = max(lw.box.height, 4.0)
        dup = False
        for ow in ocr_words:
            if ow.box.iou(lw.box) > 0.3:
                dup = True
                break
            ocx, ocy = (ow.box.x0 + ow.box.x1) / 2, (ow.box.y0 + ow.box.y1) / 2
            if abs(ocy - lcy) < 0.8 * h and abs(ocx - lcx) < max(lw.box.width, ow.box.width):
                a, b = lw.text.casefold().strip(".,"), ow.text.casefold().strip(".,")
                if a == b or (len(a) >= 4 and (a in b or b in a)):
                    dup = True
                    break
        if not dup:
            out.append(lw)
    return out


def extract_pages(doc: pymupdf.Document, options: JobOptions, *, progress=None, warnings: list[str] | None = None,
                  widget_words: dict[int, list] | None = None) -> tuple[list[PageText], list[PageInfo], list[list]]:
    engine = ocrmod.get_engine("auto", options.ocr_languages)
    pages: list[PageText] = []
    infos: list[PageInfo] = []
    drawings: list[list] = []
    widget_words = widget_words or {}
    for pno in range(doc.page_count):
        page = doc[pno]
        if progress:
            progress("extract", pno, doc.page_count)
        cls = classify_page(page)
        words = extract_words(page, pno) if cls.kind in ("text", "hybrid") else []
        if widget_words.get(pno):
            # field values read from the form itself win over whatever the flattened appearance stream yields
            ww = widget_words[pno]

            def is_rendered_value(w, x) -> bool:
                """A baked word inside a field box that is (part of) the field's value — not a label printed there."""
                cx, cy = (w.box.x0 + w.box.x1) / 2, (w.box.y0 + w.box.y1) / 2
                if not (x.box.x0 - 1 <= cx <= x.box.x1 + 1 and x.box.y0 - 1 <= cy <= x.box.y1 + 1):
                    return False
                t = w.text.strip().casefold()
                return t in x.text.casefold() or not any(ch.isalpha() for ch in t)

            words = [w for w in words if not any(is_rendered_value(w, x) for x in ww)] + ww
        is_scanned = cls.kind in ("scanned", "hybrid")
        engine_name = "pdf"
        if is_scanned:
            if engine is None:
                if warnings is not None:
                    warnings.append(f"page {pno + 1} looks scanned but no OCR engine is available ({ocrmod.engine_status()['error']})")
            else:
                pix = render_page(page, OCR_DPI)
                ocr_words = ocrmod.ocr_pixmap(engine, pix, pno, page.rect.width, page.rect.height)
                del pix
                words = _merge_layer_and_ocr(words, ocr_words) if cls.kind == "hybrid" else ocr_words
                engine_name = engine.name if cls.kind == "scanned" else f"pdf+{engine.name}"
        pt = build_page(pno, page.rect.width, page.rect.height, words, is_scanned=is_scanned, engine=engine_name)
        pages.append(pt)
        infos.append(PageInfo(index=pno, width_pt=page.rect.width, height_pt=page.rect.height, is_scanned=is_scanned,
                              ocr_engine=engine_name))
        drawings.append(drawings_as_boxes(page, pno) if cls.kind != "scanned" else [])
        if pno % 20 == 19:
            gc.collect()
    return pages, infos, drawings


def detect_pages(pages: list[PageText], drawings: list[list], options: JobOptions, file_id: str, *, ner=None,
                 llm=None, face_detector=None, doc: pymupdf.Document | None = None, progress=None,
                 warnings: list[str] | None = None) -> tuple[list[Finding], bool, list[str]]:
    is_tax, kinds, _ = classify_tax_form([p.text for p in pages])
    profile = "tax" if options.profile == "tax" or (options.profile == "auto" and is_tax) else "general"
    tax = TaxFormDetector()
    patterns = PatternDetector()
    deny = DenyDetector(options.deny_terms) if options.deny_terms else None
    findings: list[Finding] = []
    excluded_by_page: dict[int, list[tuple[int, int]]] = {}
    for i, pt in enumerate(pages):
        if progress:
            progress("detect", i, len(pages))
        excluded = tax.amount_zones(pt, drawings[i]) if profile == "tax" else []
        excluded_by_page[pt.page] = excluded
        ctx = DetectContext(profile=profile, is_ocr=pt.is_scanned, excluded_spans=excluded, file_id=file_id)
        if profile == "tax":
            findings.extend(tax.detect_page(pt, drawings[i], ctx, file_id))
        findings.extend(run_detectors_on_page(pt, [patterns], ctx, file_id))
        if deny:
            findings.extend(matches_to_page_findings(pt, deny.detect(pt.text, ctx), file_id))
        if ner is not None and options.use_ml and len(pt.text.strip()) >= 20:
            try:
                findings.extend(matches_to_page_findings(pt, ner.detect(pt.text, ctx), file_id))
            except Exception as exc:  # noqa: BLE001
                if warnings is not None:
                    warnings.append(f"page {pt.page + 1}: NER failed: {exc}")
        if llm is not None and options.use_llm and len(pt.text.strip()) >= 20:
            findings.extend(matches_to_page_findings(pt, llm.run(pt.text, ctx, warnings), file_id))
        if face_detector is not None and options.faces and doc is not None and pt.is_scanned:
            try:
                findings.extend(face_detector.detect_pdf_page(doc[pt.page], pt.page, file_id))
            except Exception as exc:  # noqa: BLE001
                if warnings is not None:
                    warnings.append(f"page {pt.page + 1}: face detection failed: {exc}")
    return findings, profile == "tax", kinds, excluded_by_page


def analyze_pdf(path: str | Path, file_id: str, name: str, options: JobOptions, *, ner=None, llm=None, face_detector=None,
                preview_dir: Path | None = None, progress=None) -> tuple[FilePlan, list[PageText]]:
    extras: dict = {}
    doc, warnings = pdfr.open_and_sanitize(path, extras=extras)
    try:
        pages, infos, drawings = extract_pages(doc, options, progress=progress, warnings=warnings,
                                               widget_words=extras.get("widget_words"))
        findings, is_tax, kinds, excluded = detect_pages(pages, drawings, options, file_id, ner=ner, llm=llm,
                                                         face_detector=face_detector, doc=doc, progress=progress,
                                                         warnings=warnings)
        findings = merge_all(findings, pages=pages, text_units={}, file_id=file_id, allow_terms=options.allow_terms,
                             categories=options.categories, propagate_enabled=options.propagate, warnings=warnings,
                             excluded_by_page=excluded)
        if preview_dir is not None:
            preview_dir.mkdir(parents=True, exist_ok=True)
            for pno in range(doc.page_count):
                pix = render_page(doc[pno], PREVIEW_DPI)
                pix.save(str(preview_dir / f"p{pno}.png"))
                infos[pno].preview_url = f"pages/{pno}.png"
                del pix
    finally:
        doc.close()
    plan = FilePlan(file_id=file_id, name=name, kind="pdf", pages=infos, findings=findings, is_tax_form=is_tax,
                    tax_form_kinds=kinds, warnings=warnings)
    return plan, pages


def _markdown(doc: pymupdf.Document, plan: FilePlan, pages: list[PageText] | None, options: JobOptions,
              pmap: PseudonymMap) -> str:
    """LLM-ready text: the redacted text layer for text pages, OCR words with tokens for scanned pages."""
    from ..redact.image import text_with_tokens

    by_index = {p.page: p for p in (pages or [])}
    parts: list[str] = []
    for i, page in enumerate(doc):
        pt = by_index.get(i)
        if pt is not None and pt.is_scanned and pt.lines:
            txt = text_with_tokens(pt, plan.findings, options.replacement_style, pmap).strip()
        else:
            txt = page.get_text("text").strip()
        parts.append(f"<!-- page {i + 1} -->\n{txt}" if txt else f"<!-- page {i + 1}: no text -->")
    return "\n\n---\n\n".join(parts) + "\n"


def apply_pdf(path: str | Path, out_path: str | Path, plan: FilePlan, options: JobOptions, pmap: PseudonymMap,
              *, verify: bool = True, ocr_verify: bool = True, pages: list[PageText] | None = None) -> tuple[FilePlan, str]:
    """Re-open the original, apply the plan's enabled findings, scrub, save, verify. Returns (plan, markdown)."""
    blank: dict[int, list] = {}
    for f in plan.findings:
        if f.enabled:
            for b in f.boxes:
                blank.setdefault(b.page, []).append(b)
    doc, warnings = pdfr.open_and_sanitize(path, blank_boxes=blank)
    try:
        if options.flatten_pdf:
            n = pdfr.mark_and_apply(doc, plan.findings, style=options.replacement_style, pmap=pmap, warnings=warnings)
            flat = pdfr.flatten_all(doc)
            doc.close()
            doc = flat
            warnings.append("output flattened to images")
        else:
            n = pdfr.mark_and_apply(doc, plan.findings, style=options.replacement_style, pmap=pmap, warnings=warnings)
        pdfr.scrub(doc, hidden_text=options.remove_hidden_text)
        pdfr.save(doc, out_path)
        md = _markdown(doc, plan, pages, options, pmap) if options.export_markdown else ""
    finally:
        doc.close()
    plan.warnings = list(dict.fromkeys(plan.warnings + warnings))
    plan.output_name = Path(out_path).name
    if verify:
        ocr = ocrmod.verifier_ocr("auto") if ocr_verify else None
        res = verify_pdf(out_path, plan.findings, ocr=ocr, profile="tax" if plan.is_tax_form else "general",
                         ignore_values=pmap.replacement_values())
        plan.verify = res
        plan.status = res.status
        if not res.ok:
            try:
                Path(out_path).unlink()
            except OSError:
                pass
            plan.output_name = None
    else:
        plan.status = "applied"
    return plan, md
