"""True-redaction end-to-end on text-layer PDFs (no OCR, no ML): regex detectors only."""

import pymupdf

from redactyourdocs.detect.base import DetectContext
from redactyourdocs.detect.patterns import PatternDetector
from redactyourdocs.extract.pdf_text import classify_page, page_text_from_layer
from redactyourdocs.models import EntityType
from redactyourdocs.pipeline.runner import run_detectors_on_page
from redactyourdocs.pseudonyms import PseudonymMap
from redactyourdocs.redact import pdf as pdfr
from redactyourdocs.redact.verify import verify_pdf


def redact_file(src, dst, profile="tax", style="pseudonym"):
    doc, warnings = pdfr.open_and_sanitize(src)
    findings = []
    for pno, page in enumerate(doc):
        pt = page_text_from_layer(page, pno)
        findings += run_detectors_on_page(pt, [PatternDetector()], DetectContext(profile=profile), "f1")
    pmap = PseudonymMap()
    pdfr.mark_and_apply(doc, findings, style=style, pmap=pmap, warnings=warnings)
    pdfr.scrub(doc)
    pdfr.save(doc, dst)
    doc.close()
    return findings, warnings, pmap


def test_w2_text_layer_true_redaction(fixtures, tmp_path):
    d, planted = fixtures
    out = tmp_path / "w2.redacted.pdf"
    findings, warnings, pmap = redact_file(d / "w2.pdf", out)
    types = {f.type for f in findings}
    assert EntityType.SSN in types and EntityType.EIN in types and EntityType.ADDRESS in types
    res = verify_pdf(out, findings, profile="tax")
    assert res.ok, res.errors
    doc = pymupdf.open(out)
    text = doc[0].get_text()
    assert "536-22-1234" not in text and "12-3456789" not in text
    for k in ("65,432.10", "7,654.32", "Wages, tips"):
        assert k in text
    assert "[SSN_1]" in text  # pseudonym drawn inside the box and present in the text layer
    assert not doc.metadata.get("author")
    doc.close()
    raw = out.read_bytes()
    assert b"536-22-1234" not in raw and b"John Q. Public" not in raw


def test_bare_and_masked_ssn(fixtures, tmp_path):
    d, _ = fixtures
    for name, secret in (("w2_bare_ssn.pdf", "536221234"), ("w2_masked_ssn.pdf", "XXX-XX-1234")):
        out = tmp_path / name
        findings, _, _ = redact_file(d / name, out)
        assert any(f.type == EntityType.SSN and f.text == secret for f in findings), name
        res = verify_pdf(out, findings, profile="tax")
        assert res.ok, res.errors
        assert secret not in pymupdf.open(out)[0].get_text()


def test_neighbour_lines_survive(fixtures, tmp_path):
    d, _ = fixtures
    out = tmp_path / "n.pdf"
    findings, _, _ = redact_file(d / "neighbours.pdf", out, profile="general", style="black")
    text = pymupdf.open(out)[0].get_text()
    assert "536-22-1234" not in text
    assert "Line above stays intact" in text and "Line below stays intact" in text


def test_fillable_form_values_are_redacted(fixtures, tmp_path):
    d, planted = fixtures
    out = tmp_path / "1040.pdf"
    findings, warnings, _ = redact_file(d / "1040_fillable.pdf", out)
    assert any("form field" in w for w in warnings)
    found = {f.text for f in findings}
    assert "536-22-1234" in found and "541-33-9876" in found
    res = verify_pdf(out, findings, profile="tax")
    assert res.ok, res.errors
    doc = pymupdf.open(out)
    assert doc[0].first_widget is None
    text = doc[0].get_text()
    assert "536-22-1234" not in text and "021000021" not in text and "65,432.10" in text


def test_rotated_pages(fixtures, tmp_path):
    d, _ = fixtures
    for name in ("w2_rotated90.pdf", "w2_rotated270.pdf"):
        src = d / name
        doc = pymupdf.open(src)
        assert classify_page(doc[0]).kind == "text"
        out = tmp_path / name
        findings, _, _ = redact_file(src, out)
        assert any(f.type == EntityType.SSN for f in findings)
        res = verify_pdf(out, findings, profile="tax")
        assert res.ok, (name, res.errors)
        assert "536-22-1234" not in pymupdf.open(out)[0].get_text()


def test_classification(fixtures):
    d, _ = fixtures
    assert classify_page(pymupdf.open(d / "w2.pdf")[0]).kind == "text"
    assert classify_page(pymupdf.open(d / "w2_scanned.pdf")[0]).kind == "scanned"
    assert classify_page(pymupdf.open(d / "w2_hybrid.pdf")[0]).kind == "hybrid"
