"""Overlapping findings in the same text must merge into the full union, never drop the part only one covered.

Regression: on a runner whose OCR read an image as "Street Apt 5B, Springfield", that value was propagated into
the body text, overlapped the regex hit "1234 Elm Street Apt 5B", and the merged finding kept only the longer
text, so "1234 Elm" would have stayed in the redacted output.
"""

from redactyourdocs.detect.merge import resolve_overlaps
from redactyourdocs.models import EntityType, Finding

TEXT = "Employee John Q. Public lives at 1234 Elm Street Apt 5B, Springfield, IL 62704."


def at(value: str, score: float, source: str) -> Finding:
    s = TEXT.index(value)
    return Finding.create("f", EntityType.ADDRESS, value, score, source, span=(s, s + len(value)), location="body/p0")


def test_partial_overlap_keeps_the_union_text_and_span():
    a = at("1234 Elm Street Apt 5B", 0.8, "structural:address")
    b = at("Street Apt 5B, Springfield", 0.9, "propagated")
    for order in ([a, b], [b, a]):
        merged = [f for f in resolve_overlaps(order) if f.type == EntityType.ADDRESS]
        assert len(merged) == 1
        f = merged[0]
        assert f.text == "1234 Elm Street Apt 5B, Springfield"
        assert TEXT[f.span[0]:f.span[1]] == f.text


def test_contained_finding_keeps_the_outer_text():
    a = at("1234 Elm Street Apt 5B", 0.8, "structural:address")
    b = at("Elm Street", 0.95, "ml")
    merged = resolve_overlaps([a, b])
    assert [f.text for f in merged] == ["1234 Elm Street Apt 5B"]
