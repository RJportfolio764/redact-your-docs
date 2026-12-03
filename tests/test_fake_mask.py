"""Replacement styles ``fake`` and ``mask``: consistency, safety of the invented values, restore round-trip, shapes.

All inputs are invented test data (the same fixtures the other tests use)."""

import re

import pymupdf
import pytest

from redactyourdocs.detect import checksums as ck
from redactyourdocs.detect.base import DetectContext
from redactyourdocs.detect.patterns import PatternDetector
from redactyourdocs.models import EntityType, Finding, JobOptions, NUMERIC_TYPES, digits_only
from redactyourdocs.pipeline.text_flow import scrub_string
from redactyourdocs.pseudonyms import PseudonymMap, mask_value
from redactyourdocs.redact.verify import leftover_scan, verify_text_output

SAMPLES = [
    (EntityType.PERSON, "John Q. Public"),
    (EntityType.ORG, "Acme Widgets Inc"),
    (EntityType.ADDRESS, "123 Main St, Apt 4"),
    (EntityType.ADDRESS, "Springfield, IL 62704"),
    (EntityType.EMAIL, "john.public@example.com"),
    (EntityType.PHONE, "(415) 555-0198"),
    (EntityType.SSN, "536-22-1234"),
    (EntityType.SSN, "536221234"),
    (EntityType.EIN, "12-3456789"),
    (EntityType.ITIN, "912-70-1234"),
    (EntityType.ROUTING, "021000021"),
    (EntityType.ACCOUNT, "000123456789"),
    (EntityType.CARD, "4111 1111 1111 1111"),
    (EntityType.IBAN, "GB82 WEST 1234 5698 7654 32"),
    (EntityType.DATE, "01/15/2024"),
    (EntityType.DOB, "March 3, 1980"),
    (EntityType.IP, "10.1.2.3"),
    (EntityType.MAC, "00:1A:2B:3C:4D:5E"),
    (EntityType.URL, "https://acme.example/x"),
    (EntityType.ID_NUMBER, "AB123456"),
]


def finding(etype, text):
    return Finding.create("f1", etype, text, 0.9, "test")


def test_fake_is_consistent_and_type_aware():
    m = PseudonymMap(seed="unit-test-seed")
    fakes = {}
    for etype, text in SAMPLES:
        a = m.replacement(finding(etype, text), "fake")
        b = m.replacement(finding(etype, text), "fake")
        assert a == b, etype                                   # same real value → same fake inside a job
        assert a.strip() != text.strip(), etype                # never the original
        fakes[(etype, text)] = a
    # dashed and bare SSN are the same entity → same digits
    assert digits_only(fakes[(EntityType.SSN, "536-22-1234")]) == digits_only(fakes[(EntityType.SSN, "536221234")])
    assert re.fullmatch(r"\d{3}-\d{2}-\d{4}", fakes[(EntityType.SSN, "536-22-1234")])
    assert re.fullmatch(r"\d{9}", fakes[(EntityType.SSN, "536221234")])
    assert re.fullmatch(r"\d{2}-\d{7}", fakes[(EntityType.EIN, "12-3456789")])
    assert re.fullmatch(r"\(\d{3}\) 555-01\d{2}", fakes[(EntityType.PHONE, "(415) 555-0198")])
    assert fakes[(EntityType.EMAIL, "john.public@example.com")].endswith(("@example.com", "@example.org", "@example.net"))
    assert re.fullmatch(r"\d{4} \d{4} \d{4} \d{4}", fakes[(EntityType.CARD, "4111 1111 1111 1111")])
    assert re.fullmatch(r"\d{2}/\d{2}/2024", fakes[(EntityType.DATE, "01/15/2024")])     # year kept for plain dates
    assert re.fullmatch(r"[A-Z][a-z]+ \d{1,2}, (19|20)\d{2}", fakes[(EntityType.DOB, "March 3, 1980")])
    assert fakes[(EntityType.IP, "10.1.2.3")].startswith(("192.0.2.", "198.51.100.", "203.0.113."))
    assert fakes[(EntityType.MAC, "00:1A:2B:3C:4D:5E")].startswith("02:")
    assert "example.com" in fakes[(EntityType.URL, "https://acme.example/x")]
    assert len(set(fakes.values())) == len(fakes)              # fakes are unique within the map


def test_fake_numbers_can_never_be_real():
    m = PseudonymMap(seed="unit-test-seed-2")
    for i in range(40):
        ssn = m.fake(EntityType.SSN, f"5{i:02d}-4{i % 9 + 1}-{1000 + i}")
        d = digits_only(ssn)
        assert d[0] == "9" and not ck.ssn_structurally_valid(d) and not ck.itin_valid(d), ssn
        ein = m.fake(EntityType.EIN, f"{10 + i}-{2000000 + i}")
        assert not ck.ein_prefix_valid(digits_only(ein)), ein
        rt = m.fake(EntityType.ROUTING, f"0{21000021 + i * 10}")
        assert digits_only(rt).startswith("99") and len(digits_only(rt)) == 9, rt
        # checksum digit is valid even though the prefix is outside the Federal Reserve ranges
        n = [int(c) for c in digits_only(rt)]
        assert (3 * (n[0] + n[3] + n[6]) + 7 * (n[1] + n[4] + n[7]) + (n[2] + n[5] + n[8])) % 10 == 0
        card = m.fake(EntityType.CARD, f"4111 1111 1111 {1000 + i:04d}")
        assert ck.luhn_valid(card) and digits_only(card)[0] == "0", card
        phone = m.fake(EntityType.PHONE, f"415-555-{100 + i:04d}")
        assert digits_only(phone)[3:8] == "55501", phone
    for v, meta in m.fake_meta.items():
        assert meta["generated"] is True and meta["type"]


def test_fake_shapes_pass_the_detectors_but_verifier_ignores_them():
    m = PseudonymMap(seed="unit-test-seed-3")
    det = PatternDetector()
    for etype in (EntityType.EMAIL, EntityType.PHONE, EntityType.SSN, EntityType.EIN, EntityType.CARD, EntityType.IBAN):
        text = next(s for t, s in SAMPLES if t == etype)
        fake = m.fake(etype, text)
        hits = det.detect(f"value: {fake} end", DetectContext())
        assert any(h.type == etype for h in hits), (etype, fake, hits)
    out = "Contact " + m.fake(EntityType.EMAIL, "john.public@example.com") + " card " + m.fake(EntityType.CARD, "4111 1111 1111 1111")
    assert leftover_scan(out) != []                                   # looks like PII…
    assert leftover_scan(out, ignore_values=m.replacement_values()) == []   # …but the job wrote it on purpose


def test_fake_deterministic_per_seed_and_never_collides_with_reserved():
    a = PseudonymMap(seed="same")
    b = PseudonymMap(seed="same")
    c = PseudonymMap(seed="other")
    assert a.fake(EntityType.PERSON, "John Q. Public") == b.fake(EntityType.PERSON, "John Q. Public")
    assert a.fake(EntityType.SSN, "536-22-1234") == b.fake(EntityType.SSN, "536-22-1234")
    assert a.fake(EntityType.SSN, "536-22-1234") != c.fake(EntityType.SSN, "536-22-1234")
    # a value that is also an original in the job is never produced as a fake
    m = PseudonymMap(seed="same")
    first = PseudonymMap(seed="same").fake(EntityType.PHONE, "415-555-0198")
    m.reserve([first, "Burton"])
    assert m.fake(EntityType.PHONE, "415-555-0198") != first
    # and a one-word surname follows the fake of the full name
    full = m.fake(EntityType.PERSON, "John Q. Public")
    assert m.fake(EntityType.PERSON, "Public") == full.split()[-1]


def test_fake_restore_round_trip_and_map_persistence(tmp_path):
    m = PseudonymMap(seed="rt")
    name = m.fake(EntityType.PERSON, "John Q. Public")
    ssn = m.fake(EntityType.SSN, "536-22-1234")
    email = m.fake(EntityType.EMAIL, "john.public@example.com")
    answer = f"Dear {name}, your SSN {ssn} and mail {email} were checked. Regards, {name}."
    restored = m.restore(answer)
    assert restored == "Dear John Q. Public, your SSN 536-22-1234 and mail john.public@example.com were checked. Regards, John Q. Public."
    m.save(tmp_path)
    loaded = PseudonymMap.load(m.map_id, tmp_path)
    assert loaded.restore(answer) == restored
    assert loaded.seed == m.seed and loaded.fakes == m.fakes and loaded.fake_meta[ssn]["generated"]
    assert loaded.fake(EntityType.SSN, "536-22-1234") == ssn          # reloaded map keeps producing the same fakes
    listed = PseudonymMap.list_maps(tmp_path)[0]
    assert listed["count"] == 3 and listed["fakes"] == 3


def test_scrub_string_fake_and_mask_end_to_end():
    text = "Call John Q. Public at 415-555-0198, SSN 536-22-1234, card 4111 1111 1111 1111, mail john.public@example.com."
    pm = PseudonymMap(seed="scrub")
    out, findings = scrub_string(text, JobOptions(use_ml=False, replacement_style="fake"), pm)
    for secret in ("415-555-0198", "536-22-1234", "4111 1111 1111 1111", "john.public@example.com"):
        assert secret not in out
    assert "[" not in out                                       # everything got a realistic value
    res = verify_text_output(out, findings, ignore_values=pm.replacement_values())
    assert res.status == "verified", (res.errors, res.leftovers)
    assert pm.restore(out).count("536-22-1234") == 1 and "john.public@example.com" in pm.restore(out)

    pm2 = PseudonymMap(seed="scrub")
    out2, findings2 = scrub_string(text, JobOptions(use_ml=False, replacement_style="mask"), pm2)
    assert "***-**-1234" in out2 and "**** **** **** 1111" in out2 and "***-***-0198" in out2
    assert "[EMAIL]" in out2
    res2 = verify_text_output(out2, findings2, ignore_values=pm2.replacement_values())
    assert res2.status == "verified", (res2.errors, res2.leftovers)
    assert pm2.restore(out2) == out2                              # masks are not restorable


@pytest.mark.parametrize("etype,text,expected", [
    (EntityType.SSN, "536-22-1234", "***-**-1234"),
    (EntityType.SSN, "536221234", "*****1234"),
    (EntityType.CARD, "4111 1111 1111 1111", "**** **** **** 1111"),
    (EntityType.ACCOUNT, "000123456789", "********6789"),
    (EntityType.PHONE, "(415) 555-0198", "(***) ***-0198"),
    (EntityType.EIN, "12-3456789", "**-***6789"),
    (EntityType.ID_NUMBER, "AB123456", "****3456"),
    (EntityType.SSN, "1234", None),            # nothing left to hide → caller falls back to a label
    (EntityType.PERSON, "John Q. Public", None),
])
def test_mask_shapes(etype, text, expected):
    assert mask_value(etype, text) == expected


def test_mask_falls_back_to_labels():
    m = PseudonymMap()
    assert m.replacement(finding(EntityType.PERSON, "John Q. Public"), "mask") == "[PERSON]"
    assert m.replacement(finding(EntityType.ADDRESS, "123 Main St"), "mask") == "[ADDRESS]"
    assert m.replacement(finding(EntityType.SSN, "1234"), "mask") == "[SSN]"
    assert m.replacement(finding(EntityType.SSN, "536-22-1234"), "mask") == "***-**-1234"
    assert "***-**-1234" in m.replacement_values()
    for t in NUMERIC_TYPES:
        v = m.replacement(finding(t, "987654321"), "mask")
        assert v == "*****4321", t


def test_fake_in_pdf_text_layer(fixtures, tmp_path):
    """The fake is drawn inside the black box like a token, the real value is gone, the verifier is happy."""
    from redactyourdocs.extract.pdf_text import page_text_from_layer
    from redactyourdocs.pipeline.runner import run_detectors_on_page
    from redactyourdocs.redact import pdf as pdfr
    from redactyourdocs.redact.verify import verify_pdf

    d, _ = fixtures
    out = tmp_path / "w2.fake.pdf"
    doc, warnings = pdfr.open_and_sanitize(d / "w2.pdf")
    findings = []
    for pno, page in enumerate(doc):
        findings += run_detectors_on_page(page_text_from_layer(page, pno), [PatternDetector()], DetectContext(profile="tax"), "f1")
    pmap = PseudonymMap(seed="pdf")
    pmap.reserve(findings)
    pdfr.mark_and_apply(doc, findings, style="fake", pmap=pmap, warnings=warnings)
    pdfr.scrub(doc)
    pdfr.save(doc, out)
    doc.close()
    res = verify_pdf(out, findings, profile="tax", ignore_values=pmap.replacement_values())
    assert res.ok, res.errors
    text = pymupdf.open(out)[0].get_text()
    assert "536-22-1234" not in text and "12-3456789" not in text
    fake_ssn = pmap.fakes["SSN|536221234"]
    assert fake_ssn in text and fake_ssn.startswith("9")
    assert "[SSN_1]" not in text
    assert pmap.restore(text).count("536-22-1234") >= 1
