"""Tax profile on text-layer and scanned W-2 / fillable 1040 (OCR via Apple Vision, no ML)."""

import pymupdf
import pytest

from redactyourdocs.detect.tax_forms import classify_tax_form
from redactyourdocs.extract.ocr import get_engine
from redactyourdocs.models import EntityType, JobOptions
from redactyourdocs.pipeline.pdf_flow import analyze_pdf, apply_pdf
from redactyourdocs.pseudonyms import PseudonymMap

OPTS = JobOptions(use_ml=False, faces=False)


def by_type(findings):
    d = {}
    for f in findings:
        if f.enabled:
            d.setdefault(f.type, set()).add(f.text)
    return d


def test_classifier():
    ok, kinds, _ = classify_tax_form(["Form W-2 Wage and Tax Statement 2025 OMB No. 1545-0008"])
    assert ok and "W-2" in kinds
    ok, kinds, _ = classify_tax_form(["Dear customer, your invoice total is $12.00"])
    assert not ok


def test_w2_text_layer_profile(fixtures, tmp_path):
    d, planted = fixtures
    plan, pages = analyze_pdf(d / "w2.pdf", "f1", "w2.pdf", OPTS)
    assert plan.is_tax_form and "W-2" in plan.tax_form_kinds
    t = by_type(plan.findings)
    assert "536-22-1234" in t[EntityType.SSN]
    assert "94-1234567" in t[EntityType.EIN]
    assert any("John Q. Public" in x for x in t[EntityType.PERSON])
    assert any("1234 Elm Street" in x for x in t[EntityType.ADDRESS])
    assert any("500 Main Street" in x for x in t[EntityType.ADDRESS])
    assert any("Acme Widgets" in x for x in t.get(EntityType.ORG, set()) | t.get(EntityType.PERSON, set()))
    # wage-box numbers are never ids
    all_text = {x for s in t.values() for x in s}
    assert "123456789" not in all_text and "65,432.10" not in all_text
    assert EntityType.ID_NUMBER in t and "A1B2C3" in t[EntityType.ID_NUMBER]
    out = tmp_path / "w2.redacted.pdf"
    plan, md = apply_pdf(d / "w2.pdf", out, plan, OPTS, PseudonymMap(), ocr_verify=False)
    assert plan.status == "verified", plan.verify
    text = pymupdf.open(out)[0].get_text()
    for s in planted["w2.pdf"].secrets:
        assert s not in text, s
    for k in planted["w2.pdf"].keep:
        assert k in text, k
    assert "[PERSON_1]" in md and "[SSN_1]" in md


@pytest.mark.vision
def test_w2_scanned_profile(fixtures, tmp_path):
    if get_engine("auto") is None:
        pytest.skip("no OCR engine")
    d, planted = fixtures
    for name in ("w2_scanned.pdf", "w2_scanned_noisy.pdf", "w2_hybrid.pdf"):
        plan, pages = analyze_pdf(d / name, "f1", name, OPTS)
        assert plan.pages[0].is_scanned
        assert plan.is_tax_form, name
        t = by_type(plan.findings)
        assert any("536" in x for x in t.get(EntityType.SSN, set())), (name, t)
        assert any("1234567" in x for x in t.get(EntityType.EIN, set())), (name, t)
        assert any("Public" in x for x in t.get(EntityType.PERSON, set())), (name, t)
        all_text = {x for s in t.values() for x in s}
        assert "123456789" not in all_text, name
        out = tmp_path / name
        plan, md = apply_pdf(d / name, out, plan, OPTS, PseudonymMap(), ocr_verify=True)
        assert plan.status in ("verified", "needs_review"), (name, plan.verify)
        assert "536" not in md.replace("[SSN", "")


def test_fillable_1040_profile(fixtures, tmp_path):
    d, planted = fixtures
    plan, _ = analyze_pdf(d / "1040_fillable.pdf", "f1", "1040.pdf", OPTS)
    assert plan.is_tax_form and "1040" in plan.tax_form_kinds
    t = by_type(plan.findings)
    assert "536-22-1234" in t[EntityType.SSN] and "541-33-9876" in t[EntityType.SSN]
    assert "021000021" in t.get(EntityType.ROUTING, set())
    assert "000123456789" in t.get(EntityType.ACCOUNT, set())
    assert any("John Q. Public" in x for x in t.get(EntityType.PERSON, set()))
    out = tmp_path / "1040.pdf"
    plan, md = apply_pdf(d / "1040_fillable.pdf", out, plan, OPTS, PseudonymMap(), ocr_verify=False)
    assert plan.status == "verified", plan.verify
    assert "65,432.10" in md and "536-22-1234" not in md


def test_irs_style_hybrid_form(fixtures, tmp_path):
    """Labels inside the field boxes, fields sharing a row, XFA packet, field JavaScript: values must be read from the
    form fields, every one redacted, and nothing (field data, XFA, scripts) left in the output bytes."""
    d, planted = fixtures
    plan, pages = analyze_pdf(d / "1040_irs_style.pdf", "f1", "1040_irs_style.pdf", OPTS)
    assert any("XFA" in w for w in plan.warnings)
    t = by_type(plan.findings)
    assert "536221234" in t[EntityType.SSN] and "541339876" in t[EntityType.SSN]
    names = t.get(EntityType.PERSON, set())
    assert any("Robin" in x for x in names) and any("Sam" in x for x in names) and any("Brook" in x for x in names)
    addr = t.get(EntityType.ADDRESS, set())
    assert any("Denson" in x for x in addr) and any("Sunnyside" in x for x in addr) and any("98944" in x for x in addr)
    out = tmp_path / "irs.pdf"
    plan, md = apply_pdf(d / "1040_irs_style.pdf", out, plan, OPTS, PseudonymMap(), ocr_verify=False, pages=pages)
    assert plan.status == "verified", plan.verify
    raw = out.read_bytes()
    for s in planted["1040_irs_style.pdf"].secrets:
        assert s.encode() not in raw, s
    import re as _re
    assert b"/XFA" not in raw and b"AFNumber" not in raw
    assert not _re.search(rb"/JavaScript\b(?!\s*null\b)", raw)   # a nulled key is PyMuPDF's way of deleting it
    assert "65,432.10" in md and "[SSN_1]" in md and "[SSN_2]" in md
