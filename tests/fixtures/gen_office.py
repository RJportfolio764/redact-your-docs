"""DOCX / XLSX / PPTX / image / text fixtures with planted PII."""

from __future__ import annotations

import io
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .gen_pdf import Planted


def _w2_image(size=(1700, 1100)) -> Image.Image:
    img = Image.new("RGB", size, "white")
    d = ImageDraw.Draw(img)
    try:
        big = ImageFont.load_default(size=34)
        small = ImageFont.load_default(size=22)
    except Exception:
        big = small = ImageFont.load_default()
    d.text((60, 40), "Form W-2 Wage and Tax Statement 2025", fill="black", font=big)
    d.text((1100, 50), "OMB No. 1545-0008", fill="black", font=small)
    y = 130
    for label, value in (("a Employee's social security number", "536-22-1234"), ("b Employer identification number (EIN)", "94-1234567"),
                         ("d Control number", "A1B2C3")):
        d.rectangle([60, y, 900, y + 90], outline="black", width=2)
        d.text((70, y + 6), label, fill="black", font=small)
        d.text((80, y + 44), value, fill="black", font=big)
        y += 90
    d.rectangle([60, y, 900, y + 170], outline="black", width=2)
    d.text((70, y + 6), "e Employee's first name and initial   Last name", fill="black", font=small)
    d.text((80, y + 40), "John Q. Public", fill="black", font=big)
    d.text((70, y + 90), "f Employee's address and ZIP code", fill="black", font=small)
    d.text((80, y + 120), "1234 Elm Street Apt 5B, Springfield, IL 62704", fill="black", font=big)
    d.rectangle([950, 130, 1300, 220], outline="black", width=2)
    d.text((960, 136), "1 Wages, tips, other comp.", fill="black", font=small)
    d.text((970, 174), "65,432.10", fill="black", font=big)
    return img


def make_images(out: Path) -> dict[str, Planted]:
    out.mkdir(parents=True, exist_ok=True)
    img = _w2_image()
    planted = Planted(secrets=["536-22-1234", "94-1234567", "John Q. Public", "1234 Elm Street"], keep=["65,432.10"])
    # JPEG with EXIF (orientation + a GPS-ish tag) to prove stripping
    exif = Image.Exif()
    exif[0x0112] = 1
    exif[0x010F] = "FixturePhone"
    exif[0x9003] = "2025:04:12 10:00:00"
    img.save(out / "w2_photo.jpg", format="JPEG", quality=90, exif=exif.tobytes())
    img.save(out / "w2_scan.png", format="PNG")
    res = {"w2_photo.jpg": planted, "w2_scan.png": planted}
    try:
        import pillow_heif

        pillow_heif.register_heif_opener()
        img.save(out / "w2.heic", format="HEIF", quality=90)
        res["w2.heic"] = planted
    except Exception:
        pass
    return res


def make_docx(out: Path) -> Planted:
    from docx import Document

    doc = Document()
    doc.core_properties.author = "John Q. Public"
    doc.core_properties.comments = "contains SSN 536-22-1234"
    sec = doc.sections[0]
    sec.header.paragraphs[0].text = "Payroll memo — contact john.public@example.com"
    p = doc.add_paragraph()
    p.add_run("Employee Jo").bold = True
    p.add_run("hn Q. Pub")
    p.add_run("lic (SSN 536-22-1234) lives at 1234 Elm Street Apt 5B, Springfield, IL 62704.").italic = True
    doc.add_paragraph("Call 415-555-0198 or email john.public@example.com. Wages this year: $65,432.10.")
    t = doc.add_table(rows=2, cols=2)
    t.cell(0, 0).text = "Routing number"
    t.cell(0, 1).text = "021000021"
    t.cell(1, 0).text = "Account number"
    t.cell(1, 1).text = "000123456789"
    p3 = doc.add_paragraph("Reviewed by ")
    r = p3.add_run("Maria Gonzalez")
    try:
        doc.add_comment(runs=[r], text="Maria's note: her DOB is 04/12/1985", author="Maria Gonzalez")
    except Exception:
        pass
    # tracked insertion containing a phone number
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    p4 = doc.add_paragraph("Tracked: ")
    ins = OxmlElement("w:ins")
    ins.set(qn("w:id"), "1")
    ins.set(qn("w:author"), "John Q. Public")
    r_el = OxmlElement("w:r")
    t_el = OxmlElement("w:t")
    t_el.text = "new phone 212-555-0142"
    r_el.append(t_el)
    ins.append(r_el)
    p4._p.append(ins)
    dele = OxmlElement("w:del")
    dele.set(qn("w:id"), "2")
    dele.set(qn("w:author"), "John Q. Public")
    r2 = OxmlElement("w:r")
    dt = OxmlElement("w:delText")
    dt.text = "old SSN 541-33-9876"
    r2.append(dt)
    dele.append(r2)
    p4._p.append(dele)
    # embedded image of the W-2
    buf = io.BytesIO()
    _w2_image((1200, 800)).save(buf, format="PNG")
    buf.seek(0)
    from docx.shared import Inches

    doc.add_picture(buf, width=Inches(5))
    doc.save(str(out))
    return Planted(secrets=["John Q. Public", "536-22-1234", "1234 Elm Street", "415-555-0198", "john.public@example.com",
                            "021000021", "000123456789", "Maria Gonzalez", "212-555-0142", "541-33-9876"],
                   keep=["$65,432.10", "Wages this year", "Routing number"])


def make_xlsx(out: Path) -> Planted:
    from openpyxl import Workbook
    from openpyxl.chart import BarChart, Reference
    from openpyxl.comments import Comment
    from openpyxl.drawing.image import Image as XLImage

    wb = Workbook()
    ws = wb.active
    ws.title = "Payroll"
    ws.append(["Name", "SSN", "Email", "Wages"])
    ws.append(["John Q. Public", "536-22-1234", "john.public@example.com", 65432.10])
    ws.append(["Maria Gonzalez", "541-33-9876", "maria.g@example.org", 72000])
    ws["F1"] = "Notes"
    ws["F2"] = "call 415-555-0198"
    ws["A2"].comment = Comment("Address 1234 Elm Street", "John Q. Public")
    chart = BarChart()
    chart.add_data(Reference(ws, min_col=4, min_row=1, max_row=3), titles_from_data=True)
    ws.add_chart(chart, "H2")
    buf = io.BytesIO()
    _w2_image((800, 500)).save(buf, format="PNG")
    buf.seek(0)
    ws.add_image(XLImage(buf), "H20")
    wb.properties.creator = "John Q. Public"
    wb.save(str(out))
    return Planted(secrets=["John Q. Public", "536-22-1234", "john.public@example.com", "Maria Gonzalez", "541-33-9876",
                            "415-555-0198", "1234 Elm Street"], keep=["Wages", "Notes"])


def make_pptx(out: Path) -> Planted:
    from pptx import Presentation
    from pptx.util import Inches

    prs = Presentation()
    s = prs.slides.add_slide(prs.slide_layouts[1])
    s.shapes.title.text = "Onboarding: John Q. Public"
    body = s.placeholders[1].text_frame
    body.text = "SSN 536-22-1234"
    p = body.add_paragraph()
    p.text = "Email john.public@example.com, phone 415-555-0198"
    s.notes_slide.notes_text_frame.text = "Speaker note: home address 1234 Elm Street, Springfield, IL 62704"
    buf = io.BytesIO()
    _w2_image((900, 600)).save(buf, format="PNG")
    buf.seek(0)
    s.shapes.add_picture(buf, Inches(1), Inches(3), width=Inches(5))
    prs.core_properties.author = "John Q. Public"
    prs.save(str(out))
    return Planted(secrets=["John Q. Public", "536-22-1234", "john.public@example.com", "415-555-0198", "1234 Elm Street"],
                   keep=["Onboarding"])


def make_text_files(out: Path) -> dict[str, Planted]:
    out.mkdir(parents=True, exist_ok=True)
    (out / "notes.txt").write_text(
        "Meeting with John Q. Public (SSN 536-22-1234, DOB 04/12/1985).\n"
        "He lives at 1234 Elm Street Apt 5B, Springfield, IL 62704. Email john.public@example.com.\n"
        "Invoice total $12,345.67 due 2025-03-01. Account number 000123456789 routing 021000021.\n"
        "John said Public Library is open. Call John at 415-555-0198.\n", encoding="utf-8")
    (out / "customers.csv").write_text(
        "id,first,last,email,ssn,balance\n1,John,Public,john.public@example.com,536-22-1234,1234.56\n"
        "2,Maria,Gonzalez,maria.g@example.org,541-33-9876,99.00\n", encoding="utf-8")
    (out / "profile.json").write_text(json.dumps({"customer": {"name": "John Q. Public", "ssn": "536-22-1234",
                                                                "email": "john.public@example.com", "balance": 1234.56,
                                                                "tags": ["vip", "lives at 1234 Elm Street"]}}, indent=2),
                                      encoding="utf-8")
    notes = Planted(secrets=["John Q. Public", "536-22-1234", "john.public@example.com", "1234 Elm Street"],
                    keep=["$12,345.67", "Invoice total"])
    prof = Planted(secrets=["John Q. Public", "536-22-1234", "john.public@example.com", "1234 Elm Street"],
                   keep=["1234.56", "balance"])
    return {"notes.txt": notes, "customers.csv": Planted(secrets=["john.public@example.com", "536-22-1234", "maria.g@example.org", "541-33-9876"], keep=["1234.56", "99.00", "balance"]),
            "profile.json": prof}


THREADED_COMMENTER = "Priya Venkataraman-Holloway"   # invented; appears only in xl/persons/person.xml


def make_xlsx_threaded(out: Path, base: Path) -> Planted:
    """payroll.xlsx plus a modern threaded comment (xl/threadedComments/) whose author is listed by display name in
    xl/persons/person.xml, as Excel 365 writes them. openpyxl cannot create these, so the parts are added by hand."""
    import zipfile

    tc_ns = "http://schemas.microsoft.com/office/spreadsheetml/2018/threadedcomments"
    person_id = "{6A1C3D2E-0000-4000-8000-000000000001}"
    persons = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<personList xmlns="{tc_ns}">'
               f'<person displayName="{THREADED_COMMENTER}" id="{person_id}" userId="pvh@example.net" providerId="AD"/>'
               '</personList>')
    threaded = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<ThreadedComments xmlns="{tc_ns}">'
                f'<threadedComment ref="B3" dT="2024-01-02T10:00:00.00" personId="{person_id}" '
                'id="{6A1C3D2E-0000-4000-8000-000000000002}"><text>Please double-check this row</text></threadedComment>'
                '</ThreadedComments>')
    with zipfile.ZipFile(base) as zin, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "[Content_Types].xml":
                data = data.replace(b"</Types>", (
                    b'<Override PartName="/xl/persons/person.xml" ContentType="application/vnd.ms-excel.person+xml"/>'
                    b'<Override PartName="/xl/threadedComments/threadedComment1.xml" '
                    b'ContentType="application/vnd.ms-excel.threadedcomments+xml"/></Types>'))
            elif item.filename == "xl/_rels/workbook.xml.rels":
                data = data.replace(b"</Relationships>", (
                    b'<Relationship Id="rIdPersons" Type="http://schemas.microsoft.com/office/2017/10/relationships/person" '
                    b'Target="persons/person.xml"/></Relationships>'))
            elif item.filename == "xl/worksheets/_rels/sheet1.xml.rels":
                data = data.replace(b"</Relationships>", (
                    b'<Relationship Id="rIdTc1" Type="http://schemas.microsoft.com/office/2017/10/relationships/threadedComment" '
                    b'Target="../threadedComments/threadedComment1.xml"/></Relationships>'))
            zout.writestr(item, data)
        zout.writestr("xl/persons/person.xml", persons)
        zout.writestr("xl/threadedComments/threadedComment1.xml", threaded)
    return Planted(secrets=[THREADED_COMMENTER, "pvh@example.net"], keep=["Wages"])


def make_all(out_dir: Path) -> dict[str, Planted]:
    out_dir.mkdir(parents=True, exist_ok=True)
    res = {}
    res["payroll.docx"] = make_docx(out_dir / "payroll.docx")
    res["payroll.xlsx"] = make_xlsx(out_dir / "payroll.xlsx")
    res["threaded.xlsx"] = make_xlsx_threaded(out_dir / "threaded.xlsx", out_dir / "payroll.xlsx")
    res["onboarding.pptx"] = make_pptx(out_dir / "onboarding.pptx")
    res.update(make_images(out_dir))
    res.update(make_text_files(out_dir))
    return res
