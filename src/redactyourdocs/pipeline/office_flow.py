"""DOCX / XLSX / PPTX analyze + apply. DOCX and PPTX via python-docx/python-pptx object trees + lxml; XLSX at zip level
(openpyxl would drop charts, images and pivots on save)."""

from __future__ import annotations

import re
from pathlib import Path

from lxml import etree

from ..detect.base import DetectContext
from ..detect.merge import DenyDetector, merge_all
from ..detect.patterns import PatternDetector, column_value_ok, header_entity
from ..detect.tax_forms import classify_tax_form
from ..models import Box, EntityType, FilePlan, Finding, JobOptions
from ..pseudonyms import PseudonymMap
from ..redact import office as ox
from ..redact.image import draw_redactions
from ..redact.verify import verify_office_zip
from ..textmap import build_page
from .runner import matches_to_text_findings

OFFICE_EXTS = {".docx": "docx", ".xlsx": "xlsx", ".pptx": "pptx"}

_W_RUN, _W_T, _W_TAB, _W_BR, _W_P = ox.w("r"), ox.w("t"), ox.w("tab"), (ox.w("br"), ox.w("cr")), ox.w("p")
_A_RUN, _A_T, _A_BR, _A_P = ox.a("r"), ox.a("t"), (ox.a("br"),), ox.a("p")


# ---------------------------------------------------------------------------
# generic: detect over paragraph units, redact embedded images
# ---------------------------------------------------------------------------
def _detect_units(units: list[ox.ParagraphUnit], options: JobOptions, file_id: str, *, ner, warnings: list[str],
                  profile: str, llm=None) -> list[Finding]:
    patterns = PatternDetector()
    deny = DenyDetector(options.deny_terms) if options.deny_terms else None
    out: list[Finding] = []
    for u in units:
        if not u.text.strip():
            continue
        ctx = DetectContext(profile=profile, file_id=file_id)
        out += matches_to_text_findings(u.text, patterns.detect(u.text, ctx), file_id, u.location)
        if deny:
            out += matches_to_text_findings(u.text, deny.detect(u.text, ctx), file_id, u.location)
        if ner is not None and options.use_ml and len(u.text.strip()) >= 3:
            try:
                out += matches_to_text_findings(u.text, ner.detect(u.text, ctx), file_id, u.location)
            except Exception as exc:  # noqa: BLE001
                warnings.append(f"NER failed on {u.location}: {exc}")
        if llm is not None and options.use_llm and len(u.text.strip()) >= 20:
            out += matches_to_text_findings(u.text, llm.run(u.text, ctx, warnings), file_id, u.location)
    return out


def _analyze_media(images: list[tuple[str, bytes]], options: JobOptions, file_id: str, *, ner, face_detector,
                   warnings: list[str], llm=None) -> tuple[list[Finding], dict[str, object]]:
    """OCR + detect inside embedded images. Returns findings (location=media name, boxes in pixels) and page texts."""
    from ..extract import ocr as ocrmod
    from .pdf_flow import detect_pages

    findings: list[Finding] = []
    pages: dict[str, object] = {}
    engine = ocrmod.get_engine("auto", options.ocr_languages)
    for name, data in images:
        img = ox.image_bytes_to_pil(data)
        if img is None:
            warnings.append(f"{name}: image format not supported for scanning")
            continue
        img = img.convert("RGB")
        W, H = img.size
        if W * H < 40 * 40:
            continue
        words = []
        if engine is not None:
            ocr_img = img if max(W, H) >= 1500 else img.resize((W * 2, H * 2))
            words = ocrmod.to_words(engine.recognize_image(ocr_img), 0, W, H, engine.name)
        pt = build_page(0, W, H, words, is_scanned=True, engine=engine.name if engine else "none")
        fs, _, _, _ = detect_pages([pt], [[]], options, file_id, ner=ner, llm=llm, warnings=warnings)
        if face_detector is not None and options.faces:
            try:
                fs += face_detector.detect_pil(img, file_id, 0)
            except Exception:
                pass
        for f in fs:
            f.location = name
            f.page = None
        findings += fs
        pages[name] = pt
    return findings, pages


def _apply_media(names_or_parts, findings: list[Finding], style: str, pmap: PseudonymMap):
    """Group media findings by location and draw them; returns {location: new_bytes}."""
    by_loc: dict[str, list[Finding]] = {}
    for f in findings:
        if f.enabled and f.location and f.boxes and f.span is None:
            by_loc.setdefault(f.location, []).append(f)
    out: dict[str, bytes] = {}
    for loc, fs in by_loc.items():
        data, ctype = names_or_parts.get(loc, (None, ""))
        if data is None:
            continue
        img = ox.image_bytes_to_pil(data)
        if img is None:
            continue
        img = img.convert("RGB")
        draw_redactions(img, fs, style, pmap)
        out[loc] = ox.pil_to_bytes(img, ctype)
    return out


# ---------------------------------------------------------------------------
# DOCX
# ---------------------------------------------------------------------------
def _docx_parts(doc):
    """Yield (location prefix, lxml element root) for body, headers, footers, footnotes, endnotes."""
    yield "body", doc.element.body
    for si, section in enumerate(doc.sections):
        for kind in ("header", "footer", "first_page_header", "first_page_footer", "even_page_header", "even_page_footer"):
            try:
                part = getattr(section, kind)
                if part.is_linked_to_previous:
                    continue
                yield f"{kind}/s{si}", part._element
            except Exception:
                continue
    pkg = doc.part.package
    for part in pkg.iter_parts():
        ct = part.content_type
        if ct.endswith("footnotes+xml") or ct.endswith("endnotes+xml"):
            try:
                yield ct.split(".")[-1].replace("+xml", ""), part.element
            except Exception:
                continue


def _docx_units(doc) -> list[ox.ParagraphUnit]:
    units = []
    for prefix, root in _docx_parts(doc):
        for i, p in enumerate(root.iter(_W_P)):
            units.append(ox.paragraph_unit(p, f"{prefix}/p{i}", run_tag=_W_RUN, text_tag=_W_T, tab_tag=_W_TAB,
                                           br_tags=_W_BR, para_tag=_W_P))
    return units


def _docx_rows(doc, units: list[ox.ParagraphUnit]) -> list[tuple[str, list[tuple[int, int, str]]]]:
    """Table rows as joined text with (start, end, paragraph-location) spans so 'Account number | 000123456789'
    style label/value pairs in adjacent cells are seen together by the context detectors."""
    para_by_path: dict[str, ox.ParagraphUnit] = {}
    for u in units:
        if not u.children:
            continue
        p = u.children[0].el
        while p is not None and p.tag != _W_P:
            p = p.getparent()
        if p is not None:
            para_by_path[p.getroottree().getpath(p)] = u   # lxml proxies are not identity-stable; paths are
    rows = []
    for prefix, root in _docx_parts(doc):
        for tr in root.iter(ox.w("tr")):
            joined = ""
            spans = []
            for tc in tr.iter(ox.w("tc")):
                for p in tc.iter(_W_P):
                    u = para_by_path.get(p.getroottree().getpath(p))
                    if u is None or not u.text.strip():
                        continue
                    start = len(joined)
                    joined += u.text
                    spans.append((start, len(joined), u.location))
                    joined += "\t"
            if spans:
                rows.append((joined, spans))
    return rows


def _detect_rows(rows, options: JobOptions, file_id: str, *, profile: str) -> list[Finding]:
    """Run context-sensitive detectors over joined table rows; map hits back into the cell paragraphs."""
    patterns = PatternDetector()
    out: list[Finding] = []
    for joined, spans in rows:
        ctx = DetectContext(profile=profile, file_id=file_id)
        for m in patterns.detect(joined, ctx):
            for s, e, loc in spans:
                if m.start < e and s < m.end:
                    ls, le = max(m.start, s) - s, min(m.end, e) - s
                    if le > ls:
                        out.append(Finding.create(file_id, m.type, joined[s + ls:s + le], m.score, m.source, span=(ls, le),
                                                  location=loc, reason=m.reason + " (table row context)"))
    return out


def _docx_sanitize(doc, warnings: list[str]) -> None:
    stats = {"tracked_changes": 0, "comments": 0}
    for _, root in _docx_parts(doc):
        s = ox.sanitize_word_tree(root)
        stats["tracked_changes"] += s["tracked_changes"]
        stats["comments"] += s["comments"]
    # drop comment/people parts and custom properties
    dropped = 0
    for rid, rel in list(doc.part.rels.items()):
        rt = rel.reltype
        if any(rt.endswith(x) for x in ("/comments", "/commentsExtended", "/commentsIds", "/commentsExtensible", "/people")):
            doc.part.drop_rel(rid)
            dropped += 1
    pkg = doc.part.package
    pkg_rels = getattr(pkg, "rels", None) or getattr(pkg, "_rels", {})
    for rid, rel in list(pkg_rels.items()):
        if rel.reltype.endswith("/custom-properties"):
            pkg_rels.pop(rid)
            dropped += 1
        elif rel.reltype.endswith("/extended-properties"):
            try:
                rel.target_part._blob = ox.blank_app_props(rel.target_part.blob)
            except Exception:
                pass
    cp = doc.core_properties
    for attr in ("author", "last_modified_by", "title", "subject", "keywords", "comments", "category", "identifier",
                 "content_status", "language", "version"):
        try:
            setattr(cp, attr, "")
        except Exception:
            pass
    try:
        cp.revision = 1
    except Exception:
        pass
    if stats["tracked_changes"]:
        warnings.append(f"accepted/removed {stats['tracked_changes']} tracked change(s)")
    if stats["comments"] or dropped:
        warnings.append("removed comments and document properties")


def _docx_media(doc) -> dict[str, tuple[bytes, str, object]]:
    out = {}
    pkg = doc.part.package
    for part in pkg.iter_parts():
        if part.content_type.startswith("image/"):
            name = part.partname.lstrip("/")
            out[name] = (part.blob, part.content_type, part)
    return out


def analyze_docx(path, file_id: str, name: str, options: JobOptions, *, ner=None, llm=None, face_detector=None, progress=None
                 ) -> tuple[FilePlan, None]:
    from docx import Document

    warnings: list[str] = []
    doc = Document(str(path))
    _docx_sanitize(doc, warnings)
    units = _docx_units(doc)
    is_tax, kinds, _ = classify_tax_form([u.text for u in units[:80]])
    profile = "tax" if options.profile == "tax" or (options.profile == "auto" and is_tax) else "general"
    findings = _detect_units(units, options, file_id, ner=ner, llm=llm, warnings=warnings, profile=profile)
    findings += _detect_rows(_docx_rows(doc, units), options, file_id, profile=profile)
    media = _docx_media(doc)
    media_pages = {}
    if media:
        mf, media_pages = _analyze_media([(n, d) for n, (d, _, _) in media.items()], options, file_id, ner=ner, llm=llm,
                                         face_detector=face_detector, warnings=warnings)
        findings += mf
    findings = merge_all(findings, pages=list(media_pages.values()), text_units={u.location: u.text for u in units},
                         file_id=file_id, allow_terms=options.allow_terms, categories=options.categories,
                         propagate_enabled=options.propagate, warnings=warnings)
    preview = "\n".join(u.text for u in units if u.location.startswith("body/"))[:20000]
    plan = FilePlan(file_id=file_id, name=name, kind="docx", findings=findings, is_tax_form=is_tax, tax_form_kinds=kinds,
                    warnings=warnings, text_preview=preview)
    return plan, None


def apply_docx(path, out_path: Path, plan: FilePlan, options: JobOptions, pmap: PseudonymMap, *, verify=True
               ) -> tuple[FilePlan, str]:
    from docx import Document

    warnings: list[str] = []
    doc = Document(str(path))
    _docx_sanitize(doc, warnings)
    units = {u.location: u for u in _docx_units(doc)}
    by_loc: dict[str, list[tuple[int, int, str]]] = {}
    for f in plan.findings:
        if f.enabled and f.span and f.location in units:
            by_loc.setdefault(f.location, []).append((f.span[0], f.span[1], pmap.replacement(f, options.replacement_style)))
    for loc, items in by_loc.items():
        ox.replace_in_paragraph(units[loc], items)
    media = _docx_media(doc)
    new_blobs = _apply_media({n: (d, ct) for n, (d, ct, _) in media.items()}, plan.findings, options.replacement_style, pmap)
    for n, data in new_blobs.items():
        media[n][2]._blob = data
    doc.save(str(out_path))
    md = "\n".join(u.text for u in _docx_units(doc) if u.location.startswith("body/"))
    plan.output_name = out_path.name
    plan.warnings = list(dict.fromkeys(plan.warnings + warnings))
    if verify:
        res = verify_office_zip(out_path, plan.findings, forbidden_parts=(r"word/comments", r"word/people", r"docProps/custom"),
                                profile="tax" if plan.is_tax_form else "general", ignore_values=pmap.replacement_values())
        plan.verify, plan.status = res, res.status
        if not res.ok:
            out_path.unlink(missing_ok=True)
            plan.output_name = None
    else:
        plan.status = "applied"
    return plan, md


# ---------------------------------------------------------------------------
# PPTX
# ---------------------------------------------------------------------------
def _pptx_shapes(shapes):
    for sh in shapes:
        if sh.shape_type is not None and getattr(sh, "shapes", None) is not None and not hasattr(sh, "text_frame"):
            yield from _pptx_shapes(sh.shapes)
        else:
            yield sh
            if getattr(sh, "shapes", None) is not None:
                yield from _pptx_shapes(sh.shapes)


def _pptx_units(prs) -> list[ox.ParagraphUnit]:
    units = []

    def add_tree(root, prefix):
        for i, p in enumerate(root.iter(_A_P)):
            units.append(ox.paragraph_unit(p, f"{prefix}/p{i}", run_tag=_A_RUN, text_tag=_A_T, tab_tag=None,
                                           br_tags=_A_BR, para_tag=_A_P))

    for si, slide in enumerate(prs.slides, start=1):
        add_tree(slide._element, f"slide{si}")
        if slide.has_notes_slide:
            add_tree(slide.notes_slide._element, f"slide{si}/notes")
    for li, layout in enumerate(prs.slide_layouts):
        add_tree(layout._element, f"layout{li}")
    add_tree(prs.slide_master._element, "master")
    return units


def _pptx_sanitize(prs, warnings: list[str]) -> None:
    dropped = 0
    parts = [prs.part] + [s.part for s in prs.slides]
    for part in parts:
        for rid, rel in list(part.rels.items()):
            if any(rel.reltype.endswith(x) for x in ("/comments", "/commentAuthors", "/commentsExtended")):
                part.drop_rel(rid)
                dropped += 1
    pkg = prs.part.package
    pkg_rels = getattr(pkg, "rels", None) or getattr(pkg, "_rels", {})
    for rid, rel in list(pkg_rels.items()):
        if rel.reltype.endswith("/custom-properties"):
            pkg_rels.pop(rid)
            dropped += 1
        elif rel.reltype.endswith("/extended-properties"):
            try:
                rel.target_part._blob = ox.blank_app_props(rel.target_part.blob)
            except Exception:
                pass
    cp = prs.core_properties
    for attr in ("author", "last_modified_by", "title", "subject", "keywords", "comments", "category"):
        try:
            setattr(cp, attr, "")
        except Exception:
            pass
    # mailto hyperlinks carry addresses
    for slide in prs.slides:
        for rid, rel in list(slide.part.rels.items()):
            if rel.is_external and str(rel.target_ref).lower().startswith("mailto:"):
                rel._target = "#"
    if dropped:
        warnings.append("removed comments and document properties")


def _pptx_media(prs) -> dict[str, tuple[bytes, str, object]]:
    out = {}
    for part in prs.part.package.iter_parts():
        if part.content_type.startswith("image/"):
            out[part.partname.lstrip("/")] = (part.blob, part.content_type, part)
    return out


def analyze_pptx(path, file_id: str, name: str, options: JobOptions, *, ner=None, llm=None, face_detector=None, progress=None):
    from pptx import Presentation

    warnings: list[str] = []
    prs = Presentation(str(path))
    _pptx_sanitize(prs, warnings)
    units = _pptx_units(prs)
    is_tax, kinds, _ = classify_tax_form([u.text for u in units[:80]])
    profile = "tax" if options.profile == "tax" or (options.profile == "auto" and is_tax) else "general"
    findings = _detect_units(units, options, file_id, ner=ner, llm=llm, warnings=warnings, profile=profile)
    media = _pptx_media(prs)
    media_pages = {}
    if media:
        mf, media_pages = _analyze_media([(n, d) for n, (d, _, _) in media.items()], options, file_id, ner=ner, llm=llm,
                                         face_detector=face_detector, warnings=warnings)
        findings += mf
    findings = merge_all(findings, pages=list(media_pages.values()), text_units={u.location: u.text for u in units},
                         file_id=file_id, allow_terms=options.allow_terms, categories=options.categories,
                         propagate_enabled=options.propagate, warnings=warnings)
    preview = "\n".join(f"[{u.location}] {u.text}" for u in units if u.text.strip() and u.location.startswith("slide"))[:20000]
    plan = FilePlan(file_id=file_id, name=name, kind="pptx", findings=findings, is_tax_form=is_tax, tax_form_kinds=kinds,
                    warnings=warnings, text_preview=preview)
    return plan, None


def apply_pptx(path, out_path: Path, plan: FilePlan, options: JobOptions, pmap: PseudonymMap, *, verify=True):
    from pptx import Presentation

    warnings: list[str] = []
    prs = Presentation(str(path))
    _pptx_sanitize(prs, warnings)
    units = {u.location: u for u in _pptx_units(prs)}
    by_loc: dict[str, list[tuple[int, int, str]]] = {}
    for f in plan.findings:
        if f.enabled and f.span and f.location in units:
            by_loc.setdefault(f.location, []).append((f.span[0], f.span[1], pmap.replacement(f, options.replacement_style)))
    for loc, items in by_loc.items():
        ox.replace_in_paragraph(units[loc], items)
    media = _pptx_media(prs)
    for n, data in _apply_media({n: (d, ct) for n, (d, ct, _) in media.items()}, plan.findings, options.replacement_style, pmap).items():
        media[n][2]._blob = data
    prs.save(str(out_path))
    md = "\n".join(f"[{u.location}] {u.text}" for u in _pptx_units(prs) if u.text.strip() and u.location.startswith("slide"))
    plan.output_name = out_path.name
    plan.warnings = list(dict.fromkeys(plan.warnings + warnings))
    if verify:
        res = verify_office_zip(out_path, plan.findings, forbidden_parts=(r"ppt/comments/", r"commentAuthors", r"docProps/custom"),
                                profile="tax" if plan.is_tax_form else "general", ignore_values=pmap.replacement_values())
        plan.verify, plan.status = res, res.status
        if not res.ok:
            out_path.unlink(missing_ok=True)
            plan.output_name = None
    else:
        plan.status = "applied"
    return plan, md


# ---------------------------------------------------------------------------
# XLSX (zip level)
# ---------------------------------------------------------------------------
_SS_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_XDR_NS = "http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing"


def _xlsx_sheet_names(names: dict[str, bytes]) -> dict[str, str]:
    """sheet part path → sheet display name."""
    out = {}
    wb = names.get("xl/workbook.xml")
    rels = names.get("xl/_rels/workbook.xml.rels")
    if not wb or not rels:
        return out
    rid_to_target = {}
    for el in etree.fromstring(rels).iter(f"{{{ox.REL_NS}}}Relationship"):
        rid_to_target[el.get("Id")] = el.get("Target", "")
    RNS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    for s in etree.fromstring(wb).iter(f"{{{_SS_NS}}}sheet"):
        target = rid_to_target.get(s.get(f"{{{RNS}}}id"), "")
        target = target.lstrip("/")
        if not target.startswith("xl/"):
            target = "xl/" + target
        out[target] = s.get("name", target)
    return out


class _XlsxDoc:
    def __init__(self, path):
        self.names, self.infos = ox.read_zip(path)
        self.trees: dict[str, etree._Element] = {}
        self.units: dict[str, tuple[etree._Element, str]] = {}   # location -> (t element, text)
        self.unit_list: list[ox.ParagraphUnit] = []
        self.cell_refs: dict[int, list[str]] = {}
        self.cell_text: dict[str, str] = {}      # "Sheet!B2" -> text (every cell, incl. all users of a shared string)
        self.unit_cell: dict[str, str] = {}      # unit location -> primary cell ref
        self.warnings: list[str] = []
        self._load()

    def tree(self, name):
        if name not in self.trees:
            self.trees[name] = etree.fromstring(self.names[name])
        return self.trees[name]

    def _add(self, loc, t_el):
        txt = t_el.text or ""
        self.units[loc] = (t_el, txt)
        self.unit_list.append(ox.ParagraphUnit(loc, txt, [ox.TextChild(t_el, 0, len(txt), "t")]))

    def _load(self):
        sheets = _xlsx_sheet_names(self.names)
        # cell refs for shared strings
        for part, sname in sheets.items():
            if part not in self.names:
                continue
            root = self.tree(part)
            for c in root.iter(f"{{{_SS_NS}}}c"):
                if c.get("t") == "s":
                    v = c.find(f"{{{_SS_NS}}}v")
                    if v is not None and v.text and v.text.isdigit():
                        self.cell_refs.setdefault(int(v.text), []).append(f"{sname}!{c.get('r')}")
                elif c.get("t") == "inlineStr":
                    is_ = c.find(f"{{{_SS_NS}}}is")
                    if is_ is not None:
                        t_el = ox.collapse_rich_text(is_, _SS_NS)
                        self._add(f"{sname}!{c.get('r')}", t_el)
                        self.cell_text[f"{sname}!{c.get('r')}"] = t_el.text or ""
                        self.unit_cell[f"{sname}!{c.get('r')}"] = f"{sname}!{c.get('r')}"
            hf = root.find(f"{{{_SS_NS}}}headerFooter")
            if hf is not None:
                for i, el in enumerate(hf):
                    if el.text:
                        self._add(f"{sname}!headerfooter{i}", el)
        if "xl/sharedStrings.xml" in self.names:
            root = self.tree("xl/sharedStrings.xml")
            for i, si in enumerate(root.iter(f"{{{_SS_NS}}}si")):
                for ph in list(si.iter(f"{{{_SS_NS}}}rPh")):
                    ph.getparent().remove(ph)
                t = ox.collapse_rich_text(si, _SS_NS)
                refs = self.cell_refs.get(i, [])
                loc = refs[0] + (f" (+{len(refs) - 1})" if len(refs) > 1 else "") if refs else f"sharedString{i}"
                self._add(loc, t)
                for ref in refs:
                    self.cell_text[ref] = t.text or ""
                if refs:
                    self.unit_cell[loc] = refs[0]
        for name in list(self.names):
            if re.match(r"xl/comments.*\.xml$", name):
                root = self.tree(name)
                for au in root.iter(f"{{{_SS_NS}}}author"):
                    au.text = "Author"
                for i, cm in enumerate(root.iter(f"{{{_SS_NS}}}comment")):
                    txt = cm.find(f"{{{_SS_NS}}}text")
                    if txt is not None:
                        self._add(f"comment {cm.get('ref')}", ox.collapse_rich_text(txt, _SS_NS))
            elif re.match(r"xl/drawings/drawing\d+\.xml", name) or re.match(r"xl/charts/chart\d+\.xml", name):
                root = self.tree(name)
                for i, t in enumerate(root.iter(f"{{{ox.A_NS}}}t")):
                    if t.text and t.text.strip():
                        self._add(f"{Path(name).stem}/t{i}", t)
            elif name == "xl/workbook.xml":
                root = self.tree(name)
                for i, dn in enumerate(root.iter(f"{{{_SS_NS}}}definedName")):
                    if dn.text:
                        self._add(f"definedName/{dn.get('name', i)}", dn)
        if "xl/vbaProject.bin" in self.names:
            self.warnings.append("workbook contains macros (vbaProject.bin), which were not scanned")
        hidden = 0
        for part in sheets:
            if part in self.names and re.search(rb'state="(hidden|veryHidden)"', self.names.get("xl/workbook.xml", b"")):
                hidden += 1
        if hidden:
            self.warnings.append("workbook has hidden sheets; they were scanned too")

    def column_findings(self, file_id: str) -> list:
        """Header-driven typing: row 1 of each sheet names the columns; cells below inherit the type."""
        headers: dict[tuple[str, str], object] = {}
        for ref, txt in self.cell_text.items():
            m = re.fullmatch(r"(.+)!([A-Z]+)(\d+)", ref)
            if m and m.group(3) == "1":
                et = header_entity(txt)
                if et:
                    headers[(m.group(1), m.group(2))] = (et, txt.strip())
        out = []
        if not headers:
            return out
        for loc, (t_el, txt) in self.units.items():
            ref = self.unit_cell.get(loc)
            if not ref:
                continue
            m = re.fullmatch(r"(.+)!([A-Z]+)(\d+)", ref)
            if not m or m.group(3) == "1":
                continue
            h = headers.get((m.group(1), m.group(2)))
            if h and column_value_ok(h[0], txt):
                out.append(Finding.create(file_id, h[0], txt.strip(), 0.85, "structural:column", span=(0, len(txt)),
                                          location=loc, reason=f"column '{h[1]}'"))
        return out

    def media(self) -> dict[str, tuple[bytes, str]]:
        out = {}
        for n, data in self.names.items():
            if n.startswith("xl/media/"):
                ext = Path(n).suffix.lower().lstrip(".")
                out[n] = (data, f"image/{'jpeg' if ext in ('jpg', 'jpeg') else ext}")
        return out

    def sanitize(self):
        if "docProps/core.xml" in self.names:
            self.names["docProps/core.xml"] = ox.blank_core_props(self.names["docProps/core.xml"])
        if "docProps/app.xml" in self.names:
            self.names["docProps/app.xml"] = ox.blank_app_props(self.names["docProps/app.xml"])
        if "docProps/custom.xml" in self.names:
            ox.drop_part_from_zip(self.names, "docProps/custom.xml")
        # Excel 365 threaded comments and the list of their authors (display names, user ids). The comment text is
        # also kept in the legacy xl/comments*.xml, which is scanned and redacted with author "Author".
        for name in list(self.names):
            if re.match(r"xl/(threadedComments|persons)/", name):
                ox.drop_part_from_zip(self.names, name)
                self.trees.pop(name, None)

    def save(self, out_path):
        for name, tree in self.trees.items():
            self.names[name] = etree.tostring(tree, xml_declaration=True, encoding="UTF-8", standalone=True)
        ox.write_zip(out_path, self.names, self.infos)


def analyze_xlsx(path, file_id: str, name: str, options: JobOptions, *, ner=None, llm=None, face_detector=None, progress=None):
    xd = _XlsxDoc(path)
    warnings = list(xd.warnings)
    is_tax, kinds, _ = classify_tax_form([u.text for u in xd.unit_list[:200]])
    profile = "tax" if options.profile == "tax" or (options.profile == "auto" and is_tax) else "general"
    findings = _detect_units(xd.unit_list, options, file_id, ner=ner, llm=llm, warnings=warnings, profile=profile)
    findings += xd.column_findings(file_id)
    media = xd.media()
    media_pages = {}
    if media:
        mf, media_pages = _analyze_media([(n, d) for n, (d, _) in media.items()], options, file_id, ner=ner, llm=llm,
                                         face_detector=face_detector, warnings=warnings)
        findings += mf
    findings = merge_all(findings, pages=list(media_pages.values()), text_units={u.location: u.text for u in xd.unit_list},
                         file_id=file_id, allow_terms=options.allow_terms, categories=options.categories,
                         propagate_enabled=options.propagate, warnings=warnings)
    preview = "\n".join(f"{u.location}: {u.text}" for u in xd.unit_list[:500])
    plan = FilePlan(file_id=file_id, name=name, kind="xlsx", findings=findings, is_tax_form=is_tax, tax_form_kinds=kinds,
                    warnings=warnings, text_preview=preview)
    return plan, None


def apply_xlsx(path, out_path: Path, plan: FilePlan, options: JobOptions, pmap: PseudonymMap, *, verify=True):
    xd = _XlsxDoc(path)
    xd.sanitize()
    by_loc: dict[str, list[tuple[int, int, str]]] = {}
    for f in plan.findings:
        if f.enabled and f.span and f.location in xd.units:
            by_loc.setdefault(f.location, []).append((f.span[0], f.span[1], pmap.replacement(f, options.replacement_style)))
    for loc, items in by_loc.items():
        t_el, txt = xd.units[loc]
        for s, e, rep in sorted(items, key=lambda x: x[0], reverse=True):
            txt = txt[:s] + rep + txt[e:]
        t_el.text = txt
        t_el.set(f"{{{ox.XML_NS}}}space", "preserve")
    for n, data in _apply_media(xd.media(), plan.findings, options.replacement_style, pmap).items():
        xd.names[n] = data
    xd.save(out_path)
    md = "\n".join(f"{loc}: {t.text}" for loc, (t, _) in xd.units.items() if (t.text or "").strip())
    plan.output_name = out_path.name
    if verify:
        res = verify_office_zip(out_path, plan.findings,
                                forbidden_parts=(r"docProps/custom", r"xl/threadedComments/", r"xl/persons/"),
                                profile="tax" if plan.is_tax_form else "general", ignore_values=pmap.replacement_values())
        plan.verify, plan.status = res, res.status
        if not res.ok:
            out_path.unlink(missing_ok=True)
            plan.output_name = None
    else:
        plan.status = "applied"
    return plan, md
