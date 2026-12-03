"""Glue: run text detectors over PageTexts / text units and turn RawMatches into Findings."""

from __future__ import annotations

from ..detect.base import DetectContext, RawMatch
from ..models import Finding
from ..textmap import PageText


def matches_to_page_findings(pt: PageText, matches: list[RawMatch], file_id: str) -> list[Finding]:
    out: list[Finding] = []
    for m in matches:
        boxes = pt.span_to_boxes(m.start, m.end)
        if not boxes:
            continue
        out.append(Finding.create(file_id, m.type, m.text or pt.text[m.start:m.end], m.score, m.source,
                                  page=pt.page, boxes=boxes, reason=m.reason, category=m.category))
    return out


def matches_to_text_findings(text: str, matches: list[RawMatch], file_id: str, location: str) -> list[Finding]:
    return [Finding.create(file_id, m.type, m.text or text[m.start:m.end], m.score, m.source,
                           span=(m.start, m.end), location=location, reason=m.reason, category=m.category) for m in matches]


def run_detectors_on_page(pt: PageText, detectors: list, ctx: DetectContext, file_id: str) -> list[Finding]:
    findings: list[Finding] = []
    for det in detectors:
        findings.extend(matches_to_page_findings(pt, det.detect(pt.text, ctx), file_id))
    return findings
