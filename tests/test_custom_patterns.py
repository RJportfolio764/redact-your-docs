"""User-defined patterns: YAML loading/validation, context boost (text window vs OCR line), merge integration."""

import pytest

from redactyourdocs.detect import custom
from redactyourdocs.detect.base import DetectContext
from redactyourdocs.detect.merge import merge_all
from redactyourdocs.models import Category, EntityType, Finding, JobOptions
from redactyourdocs.pipeline.text_flow import scrub_string
from redactyourdocs.pseudonyms import PseudonymMap
from redactyourdocs.textmap import Word, build_page
from redactyourdocs.models import Box

GOOD_YAML = """
- name: case number
  regex: "(?<![\\\\w-])CA-\\\\d{4}-\\\\d{6}(?![\\\\w-])"
  context_words: [case, docket]
  score: 0.6
  category: ids
- name: badge
  regex: "(?i)badge\\\\s+(?P<value>[A-Z]{2}\\\\d{4})"
  score: 0.9
"""


def test_parse_valid_yaml():
    pats, errors = custom.parse_custom_patterns(GOOD_YAML)
    assert errors == []
    assert [p.name for p in pats] == ["case number", "badge"]
    assert pats[0].category == Category.ids and pats[0].context_words == ["case", "docket"] and pats[0].score == 0.6
    assert pats[1].category == Category.custom and pats[1].score == 0.9
    assert pats[0].to_dict()["regex"].startswith("(?<!")
    # the shipped template parses to no patterns and no errors
    assert custom.parse_custom_patterns(custom.DEFAULT_YAML) == ([], [])
    assert custom.parse_custom_patterns("") == ([], [])
    # mapping form with "patterns:" is accepted too
    pats2, _ = custom.parse_custom_patterns("patterns:\n  - name: x\n    regex: 'x\\\\d+'\n")
    assert len(pats2) == 1


def test_parse_reports_every_invalid_entry_and_keeps_the_good_ones():
    text = """
- name: ok
  regex: "ok-\\\\d+"
- name: broken
  regex: "(unclosed"
- name: empty
  regex: "a*"
- regex: "noname+"
- name: badscore
  regex: "x+"
  score: 7
- name: badcat
  regex: "x+"
  category: nope
- name: ok
  regex: "dup+"
"""
    pats, errors = custom.parse_custom_patterns(text)
    assert [p.name for p in pats] == ["ok"]
    joined = "\n".join(errors)
    assert "broken" in joined and "regex error" in joined
    assert "empty string" in joined
    assert "pattern 4: name is required" in joined
    assert "score must be" in joined
    assert "unknown category 'nope'" in joined
    assert "duplicate name" in joined
    assert custom.parse_custom_patterns("[unclosed")[1][0].startswith("not valid YAML")
    assert custom.parse_custom_patterns("just a string")[1] == ["expected a list of patterns (each with name, regex, context_words, score, category)"]


def test_context_boost_text_window_and_ocr_line():
    pats, _ = custom.parse_custom_patterns(GOOD_YAML)
    det = custom.CustomPatternDetector(pats)
    # within 40 characters → +0.2
    hits = det.detect("Re: docket for CA-2024-000123 (see attached)", DetectContext())
    assert [(h.text, h.score, h.source, h.reason, h.category) for h in hits] == [
        ("CA-2024-000123", 0.8, "custom:case number", "case number", Category.ids)]
    # context word too far away in plain text → base score
    far = "case " + "x" * 60 + " CA-2024-000123"
    assert det.detect(far, DetectContext())[0].score == 0.6
    # OCR: the same line counts, whatever the distance; the next line does not
    ocr_same = "case " + "x" * 60 + " CA-2024-000123\nnext line"
    assert det.detect(ocr_same, DetectContext(is_ocr=True))[0].score == 0.8
    ocr_other = "case\nCA-2024-000123"
    assert det.detect(ocr_other, DetectContext(is_ocr=True))[0].score == 0.6
    assert det.detect(ocr_other, DetectContext(is_ocr=False))[0].score == 0.8
    # named group narrows the redacted value
    h = det.detect("Security badge AB1234 issued", DetectContext())[0]
    assert h.text == "AB1234" and h.score == 0.9


def test_load_from_file_and_cache(tmp_path):
    path = tmp_path / "custom_patterns.yaml"
    assert custom.load_custom_patterns(path) == ([], [])          # missing file: no patterns, no error
    path.write_text(GOOD_YAML)
    pats, errors = custom.load_custom_patterns(path)
    assert len(pats) == 2 and not errors
    path.write_text("- name: bad\n  regex: '('\n")
    import os, time
    os.utime(path, (time.time() + 5, time.time() + 5))             # force a different mtime
    pats, errors = custom.load_custom_patterns(path)
    assert pats == [] and "regex error" in errors[0]
    with pytest.raises(ValueError):
        custom.write_yaml("- name: bad\n  regex: '('\n", path)
    saved = custom.write_yaml(GOOD_YAML, path)
    assert len(saved) == 2 and oct(path.stat().st_mode & 0o777) == "0o600"


def test_merge_all_runs_custom_patterns_on_text_units_and_pages():
    pats, _ = custom.parse_custom_patterns(GOOD_YAML)
    text = "Docket CA-2024-000123 for John"
    words = [Word(text=t, box=Box(page=0, x0=10 + 60 * i, y0=100, x1=60 + 60 * i, y1=112)) for i, t in enumerate(text.split())]
    pt = build_page(0, 600, 800, words, is_scanned=True, engine="test")
    out = merge_all([], pages=[pt], text_units={"text": text}, file_id="f1", allow_terms=[], categories=list(Category),
                    custom_patterns=pats)
    kinds = {(f.type, f.text, f.category, f.location is not None) for f in out}
    assert (EntityType.CUSTOM, "CA-2024-000123", Category.ids, True) in kinds
    assert (EntityType.CUSTOM, "CA-2024-000123", Category.ids, False) in kinds   # page hit with boxes
    assert all("custom:case number" in f.sources and "case number" in f.reasons for f in out)
    # category toggles apply to custom patterns filed under a real category…
    out2 = merge_all([], pages=[], text_units={"text": text}, file_id="f1", allow_terms=[], categories=[Category.names],
                     custom_patterns=pats)
    assert out2 and not any(f.enabled for f in out2)
    # …but 'custom' ones stay on, like always-redact terms
    out3 = merge_all([], pages=[], text_units={"text": "badge AB1234"}, file_id="f1", allow_terms=[], categories=[Category.names],
                     custom_patterns=pats)
    assert out3 and all(f.enabled for f in out3)
    # an empty list disables file loading entirely
    assert merge_all([], pages=[], text_units={"text": text}, file_id="f1", allow_terms=[], categories=list(Category),
                     custom_patterns=[]) == []


def test_scrub_uses_the_custom_file_and_tokens_carry_the_pattern_name(tmp_path, monkeypatch):
    from redactyourdocs import config

    path = tmp_path / "custom_patterns.yaml"
    path.write_text(GOOD_YAML)
    monkeypatch.setattr(config, "CUSTOM_PATTERNS_FILE", path)
    custom._cache.clear()
    pm = PseudonymMap()
    out, findings = scrub_string("Docket CA-2024-000123 is pending.", JobOptions(use_ml=False), pm)
    assert "CA-2024-000123" not in out and "[CASE_NUMBER_1]" in out
    assert pm.restore(out) == "Docket CA-2024-000123 is pending."
    # a broken file never crashes the job: it is skipped
    path.write_text("- name: bad\n  regex: '('\n")
    import os, time
    os.utime(path, (time.time() + 5, time.time() + 5))
    out2, _ = scrub_string("Docket CA-2024-000123 is pending.", JobOptions(use_ml=False), PseudonymMap())
    assert "CA-2024-000123" in out2
