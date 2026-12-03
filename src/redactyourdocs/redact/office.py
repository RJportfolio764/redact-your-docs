"""Shared OOXML helpers: run-level text units with offset tables, in-place replacement, comment/track-change removal."""

from __future__ import annotations

import copy
import io
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from lxml import etree

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
XML_NS = "http://www.w3.org/XML/1998/namespace"
CP_NS = "http://schemas.openxmlformats.org/package/2006/metadata/core-properties"
DC_NS = "http://purl.org/dc/elements/1.1/"
DCTERMS_NS = "http://purl.org/dc/terms/"
CT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"


def w(tag: str) -> str:
    return f"{{{W_NS}}}{tag}"


def a(tag: str) -> str:
    return f"{{{A_NS}}}{tag}"


@dataclass
class TextChild:
    el: etree._Element
    start: int
    end: int
    kind: str          # t | tab | br


@dataclass
class ParagraphUnit:
    location: str
    text: str
    children: list[TextChild] = field(default_factory=list)


# ---------------------------------------------------------------------------
# paragraph → text + offsets (works for w:p in Word and a:p in DrawingML)
# ---------------------------------------------------------------------------
def paragraph_unit(p: etree._Element, location: str, *, run_tag: str, text_tag: str, tab_tag: str | None,
                   br_tags: tuple[str, ...], para_tag: str) -> ParagraphUnit:
    parts: list[str] = []
    children: list[TextChild] = []
    pos = 0
    for r in p.iter(run_tag):
        # skip runs that belong to a nested paragraph (text boxes)
        anc = r.getparent()
        owner = None
        while anc is not None:
            if anc.tag == para_tag:
                owner = anc
                break
            anc = anc.getparent()
        if owner is not p:
            continue
        for ch in r:
            if ch.tag == text_tag:
                t = ch.text or ""
                children.append(TextChild(ch, pos, pos + len(t), "t"))
                parts.append(t)
                pos += len(t)
            elif tab_tag and ch.tag == tab_tag:
                children.append(TextChild(ch, pos, pos + 1, "tab"))
                parts.append("\t")
                pos += 1
            elif ch.tag in br_tags:
                children.append(TextChild(ch, pos, pos + 1, "br"))
                parts.append("\n")
                pos += 1
    return ParagraphUnit(location, "".join(parts), children)


def replace_in_paragraph(unit: ParagraphUnit, items: list[tuple[int, int, str]]) -> None:
    """Apply [(start, end, replacement)] to the paragraph's text children, keeping run formatting.

    The replacement goes into the first text child the span touches; the rest of the span is deleted from the
    following children. Processed from the end so earlier offsets stay valid.
    """
    for s, e, rep in sorted(items, key=lambda x: x[0], reverse=True):
        first = True
        for ch in unit.children:
            if ch.end <= s or ch.start >= e:
                continue
            ls, le = max(s, ch.start) - ch.start, min(e, ch.end) - ch.start
            if ch.kind == "t":
                t = ch.el.text or ""
                ch.el.text = t[:ls] + (rep if first else "") + t[le:]
                ch.el.set(f"{{{XML_NS}}}space", "preserve")
                first = False
            else:
                # a tab/break inside the span: drop it (replace it with the token if it is the first child)
                parent = ch.el.getparent()
                if first:
                    new = etree.Element(parent.tag.replace("}tab", "}t").replace("}br", "}t").replace("}cr", "}t"))
                    new.text = rep
                    new.set(f"{{{XML_NS}}}space", "preserve")
                    parent.replace(ch.el, new)
                    first = False
                else:
                    parent.remove(ch.el)
        if first and unit.children:
            # span fell between children (should not happen); append to the last child
            last = unit.children[-1].el
            last.text = (last.text or "") + rep


# ---------------------------------------------------------------------------
# Word-specific sanitizing on an element tree
# ---------------------------------------------------------------------------
_TRACK_UNWRAP = (w("ins"), w("moveTo"))
_TRACK_REMOVE = (w("del"), w("moveFrom"), w("rPrChange"), w("pPrChange"), w("sectPrChange"), w("tblPrChange"),
                 w("trPrChange"), w("tcPrChange"), w("numberingChange"), w("cellIns"), w("cellDel"))
_COMMENT_TAGS = (w("commentRangeStart"), w("commentRangeEnd"), w("commentReference"))
_RSID_RE = re.compile(r"^\{%s\}rsid" % re.escape(W_NS))


def sanitize_word_tree(root: etree._Element) -> dict[str, int]:
    stats = {"tracked_changes": 0, "comments": 0}
    for tag in _TRACK_UNWRAP:
        for el in list(root.iter(tag)):
            parent = el.getparent()
            if parent is None:
                continue
            idx = parent.index(el)
            for child in list(el):
                parent.insert(idx, child)
                idx += 1
            parent.remove(el)
            stats["tracked_changes"] += 1
    for tag in _TRACK_REMOVE:
        for el in list(root.iter(tag)):
            parent = el.getparent()
            if parent is not None:
                parent.remove(el)
                stats["tracked_changes"] += 1
    for tag in _COMMENT_TAGS:
        for el in list(root.iter(tag)):
            parent = el.getparent()
            if parent is not None:
                # commentReference lives inside a run; drop the run if it becomes empty
                parent.remove(el)
                stats["comments"] += 1
                if parent.tag == w("r") and len(parent) == 0:
                    gp = parent.getparent()
                    if gp is not None:
                        gp.remove(parent)
    for el in root.iter():
        for attr in list(el.attrib):
            if _RSID_RE.match(attr):
                del el.attrib[attr]
    for el in list(root.iter(w("proofErr"))):
        el.getparent().remove(el)
    return stats


# ---------------------------------------------------------------------------
# zip-level helpers (XLSX, props)
# ---------------------------------------------------------------------------
_CORE_FIELDS = (f"{{{DC_NS}}}creator", f"{{{CP_NS}}}lastModifiedBy", f"{{{DC_NS}}}title", f"{{{DC_NS}}}subject",
                f"{{{DC_NS}}}description", f"{{{CP_NS}}}keywords", f"{{{CP_NS}}}category", f"{{{CP_NS}}}contentStatus",
                f"{{{DC_NS}}}identifier", f"{{{CP_NS}}}version", f"{{{DC_NS}}}language")


def blank_core_props(xml: bytes) -> bytes:
    root = etree.fromstring(xml)
    for tag in _CORE_FIELDS:
        for el in root.iter(tag):
            el.text = ""
    for el in list(root.iter(f"{{{CP_NS}}}lastPrinted")):
        el.getparent().remove(el)
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


def blank_app_props(xml: bytes) -> bytes:
    root = etree.fromstring(xml)
    for el in list(root):
        local = etree.QName(el).localname
        if local in ("Company", "Manager", "Template", "TotalTime", "HyperlinkBase", "TitlesOfParts", "HeadingPairs",
                     "Lines", "Paragraphs", "Words", "Characters", "CharactersWithSpaces", "Pages", "Notes", "Slides",
                     "HiddenSlides", "MMClips", "PresentationFormat", "LinksUpToDate", "SharedDoc", "AppVersion",
                     "DocSecurity", "ScaleCrop"):
            if local in ("Company", "Manager", "Template", "HyperlinkBase"):
                el.text = ""
            elif local in ("TitlesOfParts", "HeadingPairs"):
                root.remove(el)
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


def drop_part_from_zip(names: dict[str, bytes], part: str) -> None:
    """Remove a part plus its content-type override and any relationship pointing at it."""
    names.pop(part, None)
    ct = names.get("[Content_Types].xml")
    if ct:
        root = etree.fromstring(ct)
        for el in list(root.iter(f"{{{CT_NS}}}Override")):
            if el.get("PartName", "").lstrip("/") == part:
                root.remove(el)
        names["[Content_Types].xml"] = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
    base = Path(part)
    for rel_name in list(names):
        if not rel_name.endswith(".rels"):
            continue
        root = etree.fromstring(names[rel_name])
        changed = False
        rel_dir = Path(rel_name).parent.parent if rel_name != "_rels/.rels" else Path(".")
        for el in list(root.iter(f"{{{REL_NS}}}Relationship")):
            target = el.get("Target", "")
            resolved = (rel_dir / target).as_posix() if not target.startswith("/") else target.lstrip("/")
            resolved = re.sub(r"^\./", "", resolved)
            resolved = Path(resolved).as_posix()
            # normalise ../ segments
            parts: list[str] = []
            for seg in resolved.split("/"):
                if seg == "..":
                    if parts:
                        parts.pop()
                elif seg and seg != ".":
                    parts.append(seg)
            if "/".join(parts) == base.as_posix():
                root.remove(el)
                changed = True
        if changed:
            names[rel_name] = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


def read_zip(path: str | Path) -> tuple[dict[str, bytes], list[zipfile.ZipInfo]]:
    with zipfile.ZipFile(path) as z:
        infos = z.infolist()
        return {i.filename: z.read(i.filename) for i in infos}, infos


def write_zip(path: str | Path, names: dict[str, bytes], infos: list[zipfile.ZipInfo]) -> None:
    order = [i.filename for i in infos if i.filename in names]
    order += [n for n in names if n not in order]
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for n in order:
            if n == "mimetype":
                z.writestr(n, names[n], compress_type=zipfile.ZIP_STORED)
            else:
                z.writestr(n, names[n])


def collapse_rich_text(si: etree._Element, ns: str, run_tag: str = "r", text_tag: str = "t") -> etree._Element:
    """Turn <si><r><t>a</t></r><r><t>b</t></r></si> into <si><t>ab</t></si>; returns the single <t>."""
    runs = si.findall(f"{{{ns}}}{run_tag}")
    if not runs:
        t = si.find(f"{{{ns}}}{text_tag}")
        if t is None:
            t = etree.SubElement(si, f"{{{ns}}}{text_tag}")
            t.text = ""
        return t
    text = "".join((r.findtext(f"{{{ns}}}{text_tag}") or "") for r in runs)
    for child in list(si):
        si.remove(child)
    t = etree.SubElement(si, f"{{{ns}}}{text_tag}")
    t.text = text
    t.set(f"{{{XML_NS}}}space", "preserve")
    return t


def image_bytes_to_pil(data: bytes):
    from PIL import Image

    try:
        img = Image.open(io.BytesIO(data))
        img.load()
        return img
    except Exception:
        return None


def pil_to_bytes(img, content_type: str) -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    clean = Image.frombytes(img.mode, img.size, img.tobytes())
    if "jpeg" in content_type or "jpg" in content_type:
        clean.convert("RGB").save(buf, format="JPEG", quality=92)
    else:
        clean.save(buf, format="PNG")
    return buf.getvalue()


def deep_copy(el):
    return copy.deepcopy(el)
