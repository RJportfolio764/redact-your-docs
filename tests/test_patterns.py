from redactyourdocs.detect import checksums as ck
from redactyourdocs.detect.base import DetectContext
from redactyourdocs.detect.patterns import PatternDetector, amount_spans
from redactyourdocs.models import EntityType

det = PatternDetector()


def types(text, profile="general"):
    ms = det.detect(text, DetectContext(profile=profile))
    return [(m.type, m.text) for m in ms]


def test_checksums():
    assert ck.luhn_valid("4111 1111 1111 1111")
    assert not ck.luhn_valid("4111 1111 1111 1112")
    assert ck.iban_valid("GB82 WEST 1234 5698 7654 32")
    assert not ck.iban_valid("GB82 WEST 1234 5698 7654 33")
    assert ck.aba_routing_valid("021000021")
    assert not ck.aba_routing_valid("123456789")
    assert ck.ssn_structurally_valid("536-22-1234")
    assert not ck.ssn_structurally_valid("666-22-1234")
    assert not ck.ssn_structurally_valid("900-22-1234")
    assert not ck.ssn_structurally_valid("536-00-1234")
    assert not ck.ssn_structurally_valid("536-22-0000")
    assert ck.itin_valid("912-70-1234")
    assert ck.ein_prefix_valid("12-3456789")
    assert not ck.ein_prefix_valid("07-3456789")


def test_ssn_variants():
    assert (EntityType.SSN, "536-22-1234") in types("SSN: 536-22-1234 ok")
    assert (EntityType.SSN, "536 22 1234") in types("SSN 536 22 1234")
    assert (EntityType.SSN, "536221234") in types("a Employee's social security number 536221234", "tax")
    assert (EntityType.SSN, "XXX-XX-1234") in types("SSN XXX-XX-1234")
    assert (EntityType.SSN, "***-**-1234") in types("SSN ***-**-1234")
    assert (EntityType.ITIN, "912-70-1234") in types("ITIN 912-70-1234")
    # OCR confusion: O for 0
    assert any(t == EntityType.SSN for t, _ in types("536-22-12O4"))


def test_ein_and_routing():
    assert (EntityType.EIN, "12-3456789") in types("EIN 12-3456789")
    assert (EntityType.ROUTING, "021000021") in types("Routing number 021000021 Account number 000123456789")
    assert (EntityType.ACCOUNT, "000123456789") in types("Routing number 021000021 Account number 000123456789")


def test_amounts_not_ids():
    t = "Wages $123,456,789.00 and 123456789.00 and 52,345.67 and 1545-0008"
    assert not any(t_ in (EntityType.SSN, EntityType.TAX_ID, EntityType.ROUTING) for t_, _ in types(t, "tax"))
    spans = amount_spans("$1,234.56 and 123456789")
    assert spans and spans[0] == (0, 9)


def test_contact():
    r = types("Mail john.doe@example.com or call (555) 010-1234 or +44 20 7946 0958, web https://example.com/x")
    assert (EntityType.EMAIL, "john.doe@example.com") in r
    assert any(t == EntityType.PHONE and "555" in v for t, v in r)
    assert any(t == EntityType.PHONE and "7946" in v for t, v in r)
    assert any(t == EntityType.URL for t, _ in r)


def test_card_iban_ip():
    r = types("Card 4111 1111 1111 1111, IBAN GB82 WEST 1234 5698 7654 32, ip 192.168.1.10 mac 00:1A:2B:3C:4D:5E")
    assert any(t == EntityType.CARD for t, _ in r)
    assert any(t == EntityType.IBAN for t, _ in r)
    assert any(t == EntityType.IP for t, _ in r)
    assert any(t == EntityType.MAC for t, _ in r)


def test_dates_and_dob():
    r = types("Date of birth: 04/12/1985. Signed March 3, 2024. Year 2024 alone.")
    assert (EntityType.DOB, "04/12/1985") in r
    assert (EntityType.DATE, "March 3, 2024") in r
    assert not any(v == "2024" for _, v in r)


def test_credentials():
    r = types("key AKIAIOSFODNN7EXAMPLE and password: hunter2secret and ghp_" + "a" * 36)
    assert (EntityType.CREDENTIAL, "AKIAIOSFODNN7EXAMPLE") in r
    assert (EntityType.CREDENTIAL, "hunter2secret") in r


def test_addresses():
    r = types("Lives at 1234 Elm Street, Apt 5B, Springfield, IL 62704 and P.O. Box 77")
    assert any(t == EntityType.ADDRESS and v.startswith("1234 Elm") for t, v in r)
    assert any(t == EntityType.ADDRESS and "62704" in v for t, v in r)
    assert any(t == EntityType.ADDRESS and "Box" in v for t, v in r)


def test_prefix_kept():
    ms = det.detect("SSN:536-22-1234", DetectContext())
    m = [x for x in ms if x.type == EntityType.SSN][0]
    assert m.start == 4 and m.text == "536-22-1234"
