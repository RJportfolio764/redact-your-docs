"""Text-family flow (TXT/MD/HTML/CSV/JSON): offset-based detection and replacement; structure preserved."""

from __future__ import annotations

import csv
import io
import json
import re
from dataclasses import dataclass
from pathlib import Path

from ..detect.base import DetectContext
from ..detect.merge import DenyDetector, merge_all
from ..detect.patterns import PatternDetector, column_value_ok, header_entity
from ..detect.tax_forms import classify_tax_form
from ..models import FilePlan, Finding, JobOptions
from ..pseudonyms import PseudonymMap
from ..redact.verify import verify_text_output
from .runner import matches_to_text_findings

TEXT_EXTS = {".txt": "text", ".md": "text", ".markdown": "text", ".html": "text", ".htm": "text", ".log": "text",
             ".csv": "csv", ".tsv": "csv", ".json": "json"}


@dataclass
class TextUnit:
    location: str
    text: str


@dataclass
class TextDoc:
    kind: str
    units: list[TextUnit]
    encoding: str = "utf-8"
    bom: bool = False
    newline: str = "\n"
    csv_rows: list[list[str]] | None = None
    csv_dialect: object | None = None
    json_obj: object = None
    json_indent: int | None = None


def _read(path: Path) -> tuple[str, str, bool]:
    raw = path.read_bytes()
    bom = raw.startswith(b"\xef\xbb\xbf")
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            return raw.decode(enc), enc, bom
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace"), "utf-8", bom


def load_text_doc(path: Path, kind: str) -> TextDoc:
    text, enc, bom = _read(path)
    newline = "\r\n" if "\r\n" in text else "\n"
    if kind == "csv":
        try:
            dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
        except csv.Error:
            dialect = csv.excel if path.suffix.lower() != ".tsv" else csv.excel_tab
        rows = list(csv.reader(io.StringIO(text), dialect=dialect))
        units = [TextUnit(f"r{r}c{c}", cell) for r, row in enumerate(rows) for c, cell in enumerate(row) if cell.strip()]
        return TextDoc("csv", units, enc, bom, newline, csv_rows=rows, csv_dialect=dialect)
    if kind == "json":
        obj = json.loads(text)
        indent = 2 if re.search(r"\n\s{2,}\"", text) else (4 if re.search(r"\n {4}", text) else None)
        units: list[TextUnit] = []

        def walk(o, loc):
            if isinstance(o, dict):
                for k, v in o.items():
                    walk(v, f"{loc}.{k}")
            elif isinstance(o, list):
                for i, v in enumerate(o):
                    walk(v, f"{loc}[{i}]")
            elif isinstance(o, str) and o.strip():
                units.append(TextUnit(loc, o))

        walk(obj, "$")
        return TextDoc("json", units, enc, bom, newline, json_obj=obj, json_indent=indent)
    return TextDoc("text", [TextUnit("text", text)], enc, bom, newline)


def _set_json(obj, loc: str, value: str) -> None:
    parts = re.findall(r"\.([^.\[\]]+)|\[(\d+)\]", loc[1:])
    cur = obj
    for i, (key, idx) in enumerate(parts):
        last = i == len(parts) - 1
        if key:
            if last:
                cur[key] = value
            else:
                cur = cur[key]
        else:
            if last:
                cur[int(idx)] = value
            else:
                cur = cur[int(idx)]


def analyze_text(path: str | Path, file_id: str, name: str, kind: str, options: JobOptions, *, ner=None, llm=None,
                 progress=None) -> tuple[FilePlan, TextDoc]:
    path = Path(path)
    doc = load_text_doc(path, kind)
    warnings: list[str] = []
    is_tax, kinds, _ = classify_tax_form([u.text for u in doc.units[:50]])
    profile = "tax" if options.profile == "tax" or (options.profile == "auto" and is_tax) else "general"
    patterns = PatternDetector()
    deny = DenyDetector(options.deny_terms) if options.deny_terms else None
    findings: list[Finding] = []
    units = {u.location: u.text for u in doc.units}
    for i, u in enumerate(doc.units):
        if progress and i % 50 == 0:
            progress("detect", i, len(doc.units))
        ctx = DetectContext(profile=profile, file_id=file_id)
        findings += matches_to_text_findings(u.text, patterns.detect(u.text, ctx), file_id, u.location)
        if deny:
            findings += matches_to_text_findings(u.text, deny.detect(u.text, ctx), file_id, u.location)
        if ner is not None and options.use_ml and len(u.text.strip()) >= 3 and doc.kind != "csv":
            try:
                findings += matches_to_text_findings(u.text, ner.detect(u.text, ctx), file_id, u.location)
            except Exception as exc:  # noqa: BLE001
                warnings.append(f"NER failed on {u.location}: {exc}")
        if llm is not None and options.use_llm and len(u.text.strip()) >= 20 and doc.kind != "csv":
            findings += matches_to_text_findings(u.text, llm.run(u.text, ctx, warnings), file_id, u.location)
    if doc.kind == "csv" and doc.csv_rows and len(doc.csv_rows) > 1:
        # header-driven columns: everything under "Last name" is a name, under "SSN" an SSN, whatever it looks like
        header_types = {c: header_entity(h) for c, h in enumerate(doc.csv_rows[0])}
        if any(header_types.values()):
            for r, row in enumerate(doc.csv_rows[1:], start=1):
                for c, cell in enumerate(row):
                    et = header_types.get(c)
                    if et and column_value_ok(et, cell):
                        findings.append(Finding.create(file_id, et, cell.strip(), 0.85, "structural:column", span=(0, len(cell)),
                                                       location=f"r{r}c{c}", reason=f"column '{doc.csv_rows[0][c].strip()}'"))
    if doc.kind == "csv" and ner is not None and options.use_ml and doc.csv_rows:
        # names split across columns: run NER per row and map hits back to cells
        for r, row in enumerate(doc.csv_rows):
            joined = ""
            spans = []
            for c, cell in enumerate(row):
                start = len(joined)
                joined += cell
                spans.append((start, len(joined), c))
                joined += " | "
            if len(joined.strip()) < 3:
                continue
            try:
                hits = ner.detect(joined, DetectContext(profile=profile, file_id=file_id))
            except Exception:
                continue
            for h in hits:
                for s, e, c in spans:
                    if h.start < e and s < h.end:
                        ls, le = max(h.start, s) - s, min(h.end, e) - s
                        if le > ls:
                            findings.append(Finding.create(file_id, h.type, row[c][ls:le], h.score, "gliner", span=(ls, le),
                                                           location=f"r{r}c{c}", reason=h.reason))
    findings = merge_all(findings, pages=[], text_units=units, file_id=file_id, allow_terms=options.allow_terms,
                         categories=options.categories, propagate_enabled=options.propagate, warnings=warnings)
    preview = doc.units[0].text if doc.kind == "text" else None
    if doc.kind == "csv" and doc.csv_rows:
        preview = "\n".join(" | ".join(r) for r in doc.csv_rows[:200])
    if doc.kind == "json":
        preview = json.dumps(doc.json_obj, indent=2, ensure_ascii=False)[:20000]
    plan = FilePlan(file_id=file_id, name=name, kind=doc.kind if doc.kind != "text" else "text", findings=findings,
                    is_tax_form=is_tax, tax_form_kinds=kinds, warnings=warnings, text_preview=preview)
    return plan, doc


def _replace(text: str, items: list[tuple[int, int, str]]) -> str:
    for s, e, rep in sorted(items, key=lambda x: x[0], reverse=True):
        text = text[:s] + rep + text[e:]
    return text


def render_text_doc(doc: TextDoc, plan: FilePlan, style: str, pmap: PseudonymMap) -> str:
    by_loc: dict[str, list[tuple[int, int, str]]] = {}
    for f in plan.findings:
        if not f.enabled or f.span is None or f.location is None:
            continue
        by_loc.setdefault(f.location, []).append((f.span[0], f.span[1], pmap.replacement(f, style)))
    if doc.kind == "csv":
        rows = [list(r) for r in doc.csv_rows or []]
        for loc, items in by_loc.items():
            m = re.fullmatch(r"r(\d+)c(\d+)", loc)
            if m:
                r, c = int(m.group(1)), int(m.group(2))
                rows[r][c] = _replace(rows[r][c], items)
        buf = io.StringIO()
        w = csv.writer(buf, dialect=doc.csv_dialect or csv.excel, lineterminator=doc.newline)
        w.writerows(rows)
        return buf.getvalue()
    if doc.kind == "json":
        obj = json.loads(json.dumps(doc.json_obj))
        for u in doc.units:
            if u.location in by_loc:
                _set_json(obj, u.location, _replace(u.text, by_loc[u.location]))
        return json.dumps(obj, indent=doc.json_indent, ensure_ascii=False) + ("\n" if doc.json_indent else "")
    return _replace(doc.units[0].text, by_loc.get("text", []))


def apply_text(path: str | Path, out_path: Path, plan: FilePlan, options: JobOptions, pmap: PseudonymMap,
               doc: TextDoc | None = None, *, verify: bool = True) -> tuple[FilePlan, str]:
    path = Path(path)
    doc = doc or load_text_doc(path, plan.kind)
    pmap.reserve(f for f in plan.findings if f.enabled)
    out = render_text_doc(doc, plan, options.replacement_style, pmap)
    data = out.encode(doc.encoding if doc.encoding != "utf-8-sig" else "utf-8")
    if doc.bom:
        data = b"\xef\xbb\xbf" + data
    out_path.write_bytes(data)
    plan.output_name = out_path.name
    if verify:
        res = verify_text_output(out, plan.findings, profile="tax" if plan.is_tax_form else "general",
                                 ignore_values=pmap.replacement_values())
        plan.verify = res
        plan.status = res.status
        if not res.ok:
            out_path.unlink(missing_ok=True)
            plan.output_name = None
    else:
        plan.status = "applied"
    return plan, out


def scrub_string(text: str, options: JobOptions, pmap: PseudonymMap, *, ner=None, llm=None,
                 warnings: list[str] | None = None) -> tuple[str, list[Finding]]:
    """Paste mode: scrub a string in memory."""
    is_tax, _, _ = classify_tax_form([text])
    profile = "tax" if options.profile == "tax" or (options.profile == "auto" and is_tax) else "general"
    ctx = DetectContext(profile=profile, file_id="paste")
    findings = matches_to_text_findings(text, PatternDetector().detect(text, ctx), "paste", "text")
    if options.deny_terms:
        findings += matches_to_text_findings(text, DenyDetector(options.deny_terms).detect(text, ctx), "paste", "text")
    if ner is not None and options.use_ml and len(text.strip()) >= 3:
        try:
            findings += matches_to_text_findings(text, ner.detect(text, ctx), "paste", "text")
        except Exception:
            pass
    if llm is not None and options.use_llm and len(text.strip()) >= 20:
        findings += matches_to_text_findings(text, llm.run(text, ctx, warnings), "paste", "text")
    findings = merge_all(findings, pages=[], text_units={"text": text}, file_id="paste", allow_terms=options.allow_terms,
                         categories=options.categories, propagate_enabled=options.propagate)
    pmap.reserve(f for f in findings if f.enabled)
    out = _replace(text, [(f.span[0], f.span[1], pmap.replacement(f, options.replacement_style))
                          for f in findings if f.enabled and f.span])
    return out, findings
