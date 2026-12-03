"""DOCX/XLSX/PPTX, images and text-family end-to-end (regex + tax profile, no ML)."""

import zipfile

import pytest
from PIL import Image

from redactyourdocs.extract.ocr import get_engine
from redactyourdocs.models import EntityType, JobOptions
from redactyourdocs.pipeline.image_flow import analyze_image, apply_image
from redactyourdocs.pipeline.office_flow import analyze_docx, analyze_pptx, analyze_xlsx, apply_docx, apply_pptx, apply_xlsx
from redactyourdocs.pipeline.text_flow import analyze_text, apply_text, scrub_string
from redactyourdocs.pseudonyms import PseudonymMap

from fixtures.gen_office import make_all

OPTS = JobOptions(use_ml=False, faces=False)


@pytest.fixture(scope="module")
def office(tmp_path_factory):
    d = tmp_path_factory.mktemp("office")
    return d, make_all(d)


def texts(plan):
    return {f.text for f in plan.findings if f.enabled}


def test_docx(office, tmp_path):
    d, planted = office
    plan, _ = analyze_docx(d / "payroll.docx", "f", "payroll.docx", OPTS)
    found = texts(plan)
    assert "John Q. Public" in found           # split across three runs
    assert "536-22-1234" in found and "john.public@example.com" in found
    assert "212-555-0142" in found              # inside a tracked insertion (accepted)
    assert "000123456789" in found and "021000021" in found
    assert any("Elm Street" in t for t in found), "FINDINGS: " + " | ".join(f"{f.location}:{f.type.value}:{f.text!r}:{f.enabled}" for f in plan.findings)
    assert any(f.location and f.location.startswith("header") for f in plan.findings)
    out = tmp_path / "payroll.redacted.docx"
    plan, md = apply_docx(d / "payroll.docx", out, plan, OPTS, PseudonymMap())
    assert plan.status in ("verified", "needs_review"), plan.verify
    with zipfile.ZipFile(out) as z:
        names = z.namelist()
        xml = z.read("word/document.xml").decode()
        assert not any("comments" in n for n in names)
        assert "w:ins" not in xml and "w:del" not in xml and "541-33-9876" not in xml
        core = z.read("docProps/core.xml").decode()
        assert "John" not in core
        assert any(n.startswith("word/media/") for n in names)
    assert "$65,432.10" in md and "[PERSON_1]" in md and "536-22-1234" not in md


def test_xlsx_threaded_comments_and_commenter_names_are_removed(office, tmp_path):
    from fixtures.gen_office import THREADED_COMMENTER

    d, planted = office
    src = d / "threaded.xlsx"
    with zipfile.ZipFile(src) as z:
        assert THREADED_COMMENTER in z.read("xl/persons/person.xml").decode()      # the fixture really has it
    plan, _ = analyze_xlsx(src, "f", "threaded.xlsx", OPTS)
    out = tmp_path / "threaded.redacted.xlsx"
    plan, md = apply_xlsx(src, out, plan, OPTS, PseudonymMap())
    assert plan.status in ("verified", "needs_review"), plan.verify
    with zipfile.ZipFile(out) as z:
        names = z.namelist()
        assert not any(n.startswith(("xl/threadedComments/", "xl/persons/")) for n in names)
        blob = b"".join(z.read(n) for n in names)
        rels = z.read("xl/_rels/workbook.xml.rels") + z.read("xl/worksheets/_rels/sheet1.xml.rels")
        types = z.read("[Content_Types].xml")
    for secret in planted["threaded.xlsx"].secrets:
        assert secret.encode() not in blob, secret
    assert b"threadedComment" not in rels and b"persons/person.xml" not in rels and b"person+xml" not in types
    assert "1234 Elm Street" not in md


def test_xlsx(office, tmp_path):
    d, planted = office
    plan, _ = analyze_xlsx(d / "payroll.xlsx", "f", "payroll.xlsx", OPTS)
    found = texts(plan)
    assert "536-22-1234" in found and "541-33-9876" in found and "john.public@example.com" in found
    assert any("Elm Street" in t for t in found)   # inside a cell comment
    assert any(f.location and f.location.startswith("Payroll!B2") for f in plan.findings)
    out = tmp_path / "payroll.redacted.xlsx"
    plan, md = apply_xlsx(d / "payroll.xlsx", out, plan, OPTS, PseudonymMap())
    assert plan.status in ("verified", "needs_review"), plan.verify
    with zipfile.ZipFile(out) as z:
        names = z.namelist()
        assert any(n.startswith("xl/charts/") for n in names) and any(n.startswith("xl/media/") for n in names)
        blob = "\n".join(z.read(n).decode("utf-8", "ignore") for n in names if n.endswith(".xml"))
        assert "536-22-1234" not in blob and "[SSN_1]" in blob and "Wages" in blob
        assert "John" not in z.read("docProps/core.xml").decode()
    from openpyxl import load_workbook

    wb = load_workbook(out)
    assert wb["Payroll"]["D2"].value == 65432.10


def test_pptx(office, tmp_path):
    d, planted = office
    plan, _ = analyze_pptx(d / "onboarding.pptx", "f", "onboarding.pptx", OPTS)
    found = texts(plan)
    assert "536-22-1234" in found and "john.public@example.com" in found
    assert any("Elm Street" in t for t in found)   # speaker notes
    out = tmp_path / "onboarding.redacted.pptx"
    plan, md = apply_pptx(d / "onboarding.pptx", out, plan, OPTS, PseudonymMap())
    assert plan.status in ("verified", "needs_review"), plan.verify
    with zipfile.ZipFile(out) as z:
        blob = "\n".join(z.read(n).decode("utf-8", "ignore") for n in z.namelist() if n.endswith(".xml"))
        assert "536-22-1234" not in blob and "Onboarding" in blob


@pytest.mark.vision
def test_images(office, tmp_path):
    if get_engine("auto") is None:
        pytest.skip("no OCR engine")
    d, planted = office
    for name in ("w2_photo.jpg", "w2_scan.png", "w2.heic"):
        if not (d / name).exists():
            continue
        plan, pages = analyze_image(d / name, "f", name, OPTS)
        found = texts(plan)
        assert any("536" in t for t in found), (name, found)
        assert any("Public" in t for t in found), (name, found)
        assert "65,432.10" not in found
        plan, md, out = apply_image(d / name, tmp_path, plan, OPTS, PseudonymMap(), pages)
        assert plan.status in ("verified", "needs_review"), (name, plan.verify)
        img = Image.open(out)
        assert len(img.getexif()) == 0 and not img.info.get("exif")
        assert "[SSN_1]" in md and "536-22-1234" not in md


def _run_text_family(d, planted, tmp_path, opts, ner, check_names):
    for name, kind in (("notes.txt", "text"), ("customers.csv", "csv"), ("profile.json", "json")):
        plan, doc = analyze_text(d / name, "f", name, kind, opts, ner=ner)
        found = texts(plan)
        assert "536-22-1234" in found, name
        assert "john.public@example.com" in found, name
        out = tmp_path / f"{name}"
        plan, rendered = apply_text(d / name, out, plan, opts, PseudonymMap(), doc)
        assert plan.status in ("verified", "needs_review"), (name, plan.verify)
        for s in planted[name].secrets:
            if not check_names and s[0].isalpha() and "@" not in s:
                continue
            assert s not in rendered, (name, s)
        for k in planted[name].keep:
            assert k in rendered, (name, k)
    csv_out = (tmp_path / "customers.csv").read_text()
    assert csv_out.splitlines()[0] == "id,first,last,email,ssn,balance"
    assert "[SSN_1]" in csv_out and "[SSN_2]" in csv_out


def test_text_family(office, tmp_path):
    d, planted = office
    _run_text_family(d, planted, tmp_path, OPTS, None, check_names=False)


@pytest.mark.ml
def test_text_family_ml(office, tmp_path):
    from redactyourdocs.detect.ner import get_ner

    ner = get_ner()
    if not ner.load():
        pytest.skip(ner.error)
    d, planted = office
    _run_text_family(d, planted, tmp_path, JobOptions(use_ml=True, faces=False), ner, check_names=True)


def test_paste_and_restore():
    pmap = PseudonymMap()
    text = "John Q. Public (536-22-1234) emailed john.public@example.com; John Q. Public again. 536221234."
    out, findings = scrub_string(text, OPTS, pmap)
    assert "536-22-1234" not in out and "[SSN_1]" in out and out.count("[SSN_1]") == 2
    assert "[EMAIL_1]" in out
    restored = pmap.restore(out)
    assert "536-22-1234" in restored and "john.public@example.com" in restored
