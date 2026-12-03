"""Synthetic tax-form fixtures built with PyMuPDF only. Every planted secret is returned so tests can assert its absence."""

from __future__ import annotations

import io
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf
from PIL import Image, ImageFilter


@dataclass
class Planted:
    secrets: list[str] = field(default_factory=list)      # must disappear
    keep: list[str] = field(default_factory=list)         # must survive (amounts, labels)


W2_DEFAULT = dict(
    ssn="536-22-1234",
    ein="94-1234567",
    employer_name="Acme Widgets Inc",
    employer_addr1="500 Main Street",
    employer_addr2="Springfield, IL 62704",
    employee_name="John Q. Public",
    employee_addr1="1234 Elm Street Apt 5B",
    employee_addr2="Springfield, IL 62704",
    control="A1B2C3",
    wages="65,432.10",
    fed_tax="7,654.32",
    ss_wages="65,432.10",
    ss_tax="4,056.79",
    med_wages="65,432.10",
    med_tax="948.77",
    state_wages="123456789",   # bare 9 digits in a wage box: must NOT be redacted in the tax profile
)


def _box(page: pymupdf.Page, rect: pymupdf.Rect, label: str, value: str = "", *, label_size=5.5, value_size=9.5):
    page.draw_rect(rect, color=(0, 0, 0), width=0.6)
    page.insert_text((rect.x0 + 2, rect.y0 + 7), label, fontsize=label_size, fontname="helv")
    if value:
        page.insert_text((rect.x0 + 4, rect.y0 + 20), value, fontsize=value_size, fontname="helv")


def make_w2(path: Path, **over) -> Planted:
    v = {**W2_DEFAULT, **over}
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    page.insert_text((40, 40), "Form W-2 Wage and Tax Statement 2025", fontsize=12, fontname="hebo")
    page.insert_text((400, 40), "OMB No. 1545-0008", fontsize=7, fontname="helv")
    page.insert_text((40, 54), "Department of the Treasury - Internal Revenue Service", fontsize=7, fontname="helv")
    # left column: lettered boxes
    x0, y, w, h = 40, 70, 300, 30
    _box(page, pymupdf.Rect(x0, y, x0 + w, y + h), "a Employee's social security number", v["ssn"])
    y += h
    _box(page, pymupdf.Rect(x0, y, x0 + w, y + h), "b Employer identification number (EIN)", v["ein"])
    y += h
    r = pymupdf.Rect(x0, y, x0 + w, y + 54)
    page.draw_rect(r, color=(0, 0, 0), width=0.6)
    page.insert_text((r.x0 + 2, r.y0 + 7), "c Employer's name, address, and ZIP code", fontsize=5.5, fontname="helv")
    page.insert_text((r.x0 + 4, r.y0 + 20), v["employer_name"], fontsize=9.5, fontname="helv")
    page.insert_text((r.x0 + 4, r.y0 + 32), v["employer_addr1"], fontsize=9.5, fontname="helv")
    page.insert_text((r.x0 + 4, r.y0 + 44), v["employer_addr2"], fontsize=9.5, fontname="helv")
    y += 54
    _box(page, pymupdf.Rect(x0, y, x0 + w, y + h), "d Control number", v["control"])
    y += h
    r = pymupdf.Rect(x0, y, x0 + w, y + 54)
    page.draw_rect(r, color=(0, 0, 0), width=0.6)
    page.insert_text((r.x0 + 2, r.y0 + 7), "e Employee's first name and initial   Last name", fontsize=5.5, fontname="helv")
    page.insert_text((r.x0 + 4, r.y0 + 20), v["employee_name"], fontsize=9.5, fontname="helv")
    page.insert_text((r.x0 + 2, r.y0 + 31), "f Employee's address and ZIP code", fontsize=5.5, fontname="helv")
    page.insert_text((r.x0 + 4, r.y0 + 42), v["employee_addr1"], fontsize=9.5, fontname="helv")
    page.insert_text((r.x0 + 4, r.y0 + 52), v["employee_addr2"], fontsize=9.5, fontname="helv")
    # right column: numbered boxes
    rx, ry, rw = 350, 70, 110
    boxes = [
        ("1 Wages, tips, other comp.", v["wages"]), ("2 Federal income tax withheld", v["fed_tax"]),
        ("3 Social security wages", v["ss_wages"]), ("4 Social security tax withheld", v["ss_tax"]),
        ("5 Medicare wages and tips", v["med_wages"]), ("6 Medicare tax withheld", v["med_tax"]),
        ("7 Social security tips", ""), ("8 Allocated tips", ""),
        ("16 State wages, tips, etc.", v["state_wages"]), ("17 State income tax", "3,210.00"),
    ]
    for i, (lab, val) in enumerate(boxes):
        col = i % 2
        row = i // 2
        rr = pymupdf.Rect(rx + col * rw, ry + row * h, rx + (col + 1) * rw, ry + (row + 1) * h)
        _box(page, rr, lab, val)
    page.insert_text((40, 400), "Copy B - To Be Filed With Employee's FEDERAL Tax Return.", fontsize=7, fontname="helv")
    page.insert_text((40, 412), "This information is being furnished to the Internal Revenue Service.", fontsize=7, fontname="helv")
    doc.set_metadata({"author": v["employee_name"], "title": "W-2 " + v["employee_name"], "producer": "fixture"})
    doc.save(str(path))
    doc.close()
    return Planted(
        secrets=[v["ssn"], v["ein"], v["employer_name"], v["employer_addr1"], v["employee_name"], v["employee_addr1"]],
        keep=[v["wages"], v["fed_tax"], v["ss_tax"], v["state_wages"], "Wages, tips", "Employee's social security number"],
    )


def make_neighbour_lines(path: Path) -> Planted:
    """Tightly leaded lines: the SSN line must go, the lines above/below must stay intact."""
    doc = pymupdf.open()
    page = doc.new_page()
    y = 100
    lines = ["Line above stays intact", "SSN 536-22-1234", "Line below stays intact"]
    for ln in lines:
        page.insert_text((50, y), ln, fontsize=11, fontname="helv")
        y += 11.5   # leading ≈ font size
    doc.save(str(path))
    doc.close()
    return Planted(secrets=["536-22-1234"], keep=["Line above stays intact", "Line below stays intact"])


def make_fillable_1040(path: Path, ssn="536-22-1234", spouse_ssn="541-33-9876", name="John Q. Public") -> Planted:
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    page.insert_text((40, 40), "Form 1040 U.S. Individual Income Tax Return 2025", fontsize=12, fontname="hebo")
    page.insert_text((400, 40), "OMB No. 1545-0074", fontsize=7, fontname="helv")
    page.insert_text((40, 70), "Your first name and middle initial", fontsize=6, fontname="helv")
    page.insert_text((300, 70), "Last name", fontsize=6, fontname="helv")
    page.insert_text((450, 70), "Your social security number", fontsize=6, fontname="helv")
    page.insert_text((450, 110), "Spouse's social security number", fontsize=6, fontname="helv")
    page.insert_text((40, 150), "Routing number", fontsize=6, fontname="helv")
    page.insert_text((300, 150), "Account number", fontsize=6, fontname="helv")
    page.insert_text((40, 200), "Wages, salaries, tips (Form W-2, box 1)   65,432.10", fontsize=9, fontname="helv")

    def widget(name_, rect, value):
        w = pymupdf.Widget()
        w.field_name = name_
        w.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
        w.rect = pymupdf.Rect(*rect)
        w.field_value = value
        w.text_fontsize = 10
        page.add_widget(w)

    widget("first", (40, 74, 290, 92), name)
    widget("ssn", (450, 74, 570, 92), ssn)
    widget("spouse_ssn", (450, 114, 570, 132), spouse_ssn)
    widget("routing", (40, 154, 200, 172), "021000021")
    widget("account", (300, 154, 500, 172), "000123456789")
    doc.save(str(path))
    doc.close()
    return Planted(secrets=[ssn, spouse_ssn, name, "021000021", "000123456789"], keep=["65,432.10", "Your social security number"])


def make_irs_style_1040(path: Path) -> Planted:
    """IRS-style hybrid form: labels printed inside the field boxes, first/last/SSN fields on one row, an XFA key,
    and a JavaScript field action — the shape of the real f1040.pdf."""
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    page.insert_text((40, 40), "Form 1040 U.S. Individual Income Tax Return 2025", fontsize=12, fontname="hebo")
    page.insert_text((400, 40), "OMB No. 1545-0074", fontsize=7, fontname="helv")
    rows = [
        (102, [("Your first name and middle initial", (36, 238), "Robin"), ("Last name", (238, 468), "Brook"),
               ("Your social security number", (468, 576), "536221234")]),
        (126, [("If joint return, spouse's first name and middle initial", (36, 238), "Sam"), ("Last name", (238, 468), "Brook"),
               ("Spouse's social security number", (468, 576), "541339876")]),
        (150, [("Home address (number and street). If you have a P.O. box, see instructions.", (36, 418), "1219 Denson Ave"),
               ("Apt. no.", (418, 468), "")]),
        (174, [("City, town, or post office", (36, 338), "Sunnyside"), ("State", (338, 402), "WA"), ("ZIP code", (402, 468), "98944")]),
    ]
    planted = []
    for y, fields in rows:
        for label, (x0, x1), value in fields:
            r = pymupdf.Rect(x0, y, x1, y + 24)
            page.draw_rect(r, color=(0, 0, 0), width=0.5)
            page.insert_text((x0 + 4, y + 8), label, fontsize=5.5, fontname="helv")
            if value:
                w = pymupdf.Widget()
                w.field_name = f"f_{x0}_{y}"
                w.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
                w.rect = r
                w.field_value = value
                w.text_fontsize = 9
                w.script_calculate = "AFNumber_Keystroke(0,0,0,0,'',true);"
                page.add_widget(w)
                planted.append(value)
    page.insert_text((40, 220), "Wages, salaries, tips (Form W-2, box 1)   65,432.10", fontsize=9, fontname="helv")
    cat = doc.pdf_catalog()
    xfa_xref = doc.get_new_xref()
    doc.update_object(xfa_xref, "<< /Length 0 >>")
    doc.update_stream(xfa_xref, b"<xdp:xdp xmlns:xdp='http://ns.adobe.com/xdp/'><datasets><data><ssn>536221234</ssn></data></datasets></xdp:xdp>")
    doc.xref_set_key(cat, "AcroForm/XFA", f"[(datasets) {xfa_xref} 0 R]")
    doc.save(str(path))
    doc.close()
    return Planted(secrets=[v for v in planted if len(v) > 2], keep=["65,432.10", "Your social security number", "Last name"])


def make_scanned(src: Path, dst: Path, *, dpi=200, rotate_deg=0.0, noise=False, hybrid=False) -> None:
    """Rasterize a PDF into an image-only PDF (optionally with slight rotation/noise, or a misaligned hidden text layer)."""
    src_doc = pymupdf.open(str(src))
    out = pymupdf.open()
    zoom = dpi / 72.0
    for page in src_doc:
        pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), colorspace=pymupdf.csRGB, alpha=False)
        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        if rotate_deg:
            img = img.rotate(rotate_deg, resample=Image.BICUBIC, expand=False, fillcolor=(255, 255, 255))
        if noise:
            img = img.filter(ImageFilter.GaussianBlur(0.6))
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=70 if noise else 90)
        p = out.new_page(width=page.rect.width, height=page.rect.height)
        p.insert_image(p.rect, stream=buf.getvalue())
        if hybrid:
            # misaligned invisible OCR layer like many scanner outputs
            for w in page.get_text("words"):
                p.insert_text((w[0] + 3, w[3] + 2), w[4], fontsize=7, fontname="helv", render_mode=3)
    out.save(str(dst))
    out.close()
    src_doc.close()


def make_rotated(src: Path, dst: Path, rotation: int = 90) -> None:
    doc = pymupdf.open(str(src))
    for page in doc:
        page.set_rotation(rotation)
    doc.save(str(dst))
    doc.close()


def make_all(out_dir: Path) -> dict[str, Planted]:
    out_dir.mkdir(parents=True, exist_ok=True)
    planted: dict[str, Planted] = {}
    planted["w2.pdf"] = make_w2(out_dir / "w2.pdf")
    planted["w2_bare_ssn.pdf"] = make_w2(out_dir / "w2_bare_ssn.pdf", ssn="536221234")
    planted["w2_masked_ssn.pdf"] = make_w2(out_dir / "w2_masked_ssn.pdf", ssn="XXX-XX-1234")
    planted["neighbours.pdf"] = make_neighbour_lines(out_dir / "neighbours.pdf")
    planted["1040_fillable.pdf"] = make_fillable_1040(out_dir / "1040_fillable.pdf")
    planted["1040_irs_style.pdf"] = make_irs_style_1040(out_dir / "1040_irs_style.pdf")
    make_scanned(out_dir / "w2.pdf", out_dir / "w2_scanned.pdf")
    planted["w2_scanned.pdf"] = planted["w2.pdf"]
    make_scanned(out_dir / "w2.pdf", out_dir / "w2_scanned_noisy.pdf", rotate_deg=0.7, noise=True)
    planted["w2_scanned_noisy.pdf"] = planted["w2.pdf"]
    make_scanned(out_dir / "w2.pdf", out_dir / "w2_hybrid.pdf", hybrid=True)
    planted["w2_hybrid.pdf"] = planted["w2.pdf"]
    make_rotated(out_dir / "w2.pdf", out_dir / "w2_rotated90.pdf", 90)
    planted["w2_rotated90.pdf"] = planted["w2.pdf"]
    make_rotated(out_dir / "w2.pdf", out_dir / "w2_rotated270.pdf", 270)
    planted["w2_rotated270.pdf"] = planted["w2.pdf"]
    return planted


if __name__ == "__main__":
    import sys
    d = Path(sys.argv[1] if len(sys.argv) > 1 else "tests/fixtures/out")
    for k in make_all(d):
        print("wrote", d / k)
