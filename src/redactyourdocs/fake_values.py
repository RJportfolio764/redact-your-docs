"""Realistic invented replacement values for the ``fake`` style.

Every value is derived from (map seed, entity key, attempt) through SHA-256, so the same real value always gets the
same fake inside one job and a job can be reproduced from its map. Nothing here is looked up anywhere: Faker's word
lists run offline. Numbers are built so they can never be a real identifier:

* SSN / ITIN / bare tax ids: area 900-999 (never issued as SSN) with a group outside every ITIN range.
* EIN: a prefix the IRS has never assigned.
* Routing numbers: prefix 99 (outside the Federal Reserve ranges) but with a valid ABA check digit.
* Cards: Luhn-valid but starting with 0, which no payment network uses.
* Phones: NXX 555-01xx, the block reserved for fiction.
* Emails / URLs: example.com and friends; IPs: the TEST-NET and documentation ranges.

Accounts, IBAN bodies and id numbers are random digits of the original's shape; the map marks them as generated.
"""

from __future__ import annotations

import hashlib
import random
import re
import threading
from faker import Faker

from .models import EntityType

_faker = Faker("en_US")
_lock = threading.Lock()

# prefixes the IRS has never assigned to an EIN (see detect/checksums.py)
_UNASSIGNED_EIN_PREFIXES = ["07", "08", "09", "17", "18", "19", "28", "29", "49", "69", "70", "78", "79", "89", "96", "97"]
_AREA_CODES = ["202", "206", "212", "303", "305", "312", "404", "415", "503", "512", "602", "617", "702", "713", "773",
               "808", "904", "917"]
_TEST_NETS = ["192.0.2", "198.51.100", "203.0.113"]
_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
           "November", "December"]
_MONTH_RE = re.compile(r"(?i)\b(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|"
                       r"Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?")
_CITY_STATE_ZIP_RE = re.compile(r"^[A-Za-z][A-Za-z.'\- ]*,?\s+[A-Z]{2}\s+\d{5}(?:-\d{4})?$")
_PO_BOX_RE = re.compile(r"(?i)^P\.?\s?O\.?\s+Box\s+\d+")
_STREET_SUFFIXES = ["St", "Ave", "Rd", "Blvd", "Dr", "Ln", "Ct", "Way", "Pl", "Pkwy"]
_UNIT_RE = re.compile(r"(?i)\b(Apt|Apartment|Suite|Ste|Unit|Bldg|Floor|Fl|#)\.?\s*[\w-]+\s*$")
_ORG_SUFFIX_RE = re.compile(r"(?i)\b(Inc\.?|LLC|L\.L\.C\.|Corp\.?|Corporation|Co\.?|Ltd\.?|LLP|PLLC|PC|Group|Company)$")


def rng_for(seed: str, key: str, attempt: int = 0) -> random.Random:
    h = hashlib.sha256(f"{seed}|{key}|{attempt}".encode("utf-8")).digest()
    return random.Random(int.from_bytes(h[:8], "big"))


def _digits(rng: random.Random, n: int) -> str:
    return "".join(str(rng.randint(0, 9)) for _ in range(n))


def refill(original: str, digits: str, rng: random.Random, letters: str | None = None) -> str:
    """Replace every digit of *original* positionally with *digits* (extra positions get random digits); letters are
    replaced from *letters* when given, otherwise kept (so "XXX-XX-1234" keeps its X's)."""
    out: list[str] = []
    di = li = 0
    for ch in original:
        if ch.isdigit():
            out.append(digits[di] if di < len(digits) else str(rng.randint(0, 9)))
            di += 1
        elif ch.isalpha() and letters is not None:
            new = letters[li] if li < len(letters) else chr(rng.randint(65, 90))
            out.append(new.lower() if ch.islower() else new.upper())
            li += 1
        else:
            out.append(ch)
    return "".join(out)


def _luhn_check_digit(partial: str) -> str:
    total = 0
    for i, ch in enumerate(reversed(partial)):
        n = int(ch)
        if i % 2 == 0:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return str((10 - total % 10) % 10)


def _aba_check_digit(first8: str) -> str:
    n = [int(c) for c in first8]
    partial = 3 * (n[0] + n[3] + n[6]) + 7 * (n[1] + n[4] + n[7]) + (n[2] + n[5])
    return str((10 - partial % 10) % 10)


def fake_ssn_digits(rng: random.Random) -> str:
    """9 digits that are neither a valid SSN (area 9xx) nor an ITIN (group outside 50-65, 70-88, 90-99)."""
    return f"9{rng.randint(0, 99):02d}{rng.randint(1, 49):02d}{rng.randint(1, 9999):04d}"


def _iban_check(country: str, bban: str) -> str:
    rearranged = bban + country + "00"
    num = "".join(str(ord(c) - 55) if c.isalpha() else c for c in rearranged.upper())
    return f"{98 - int(num) % 97:02d}"


def _case_like(original: str, value: str) -> str:
    letters = [c for c in original if c.isalpha()]
    if letters and all(c.isupper() for c in letters):
        return value.upper()
    return value


def _fake_person(rng: random.Random, original: str, surname_hint: str | None) -> str:
    with _lock:
        _faker.seed_instance(rng.getrandbits(63))
        first, last, middle = _faker.first_name(), _faker.last_name(), _faker.first_name()[0]
    if surname_hint:
        last = surname_hint
    parts = [p for p in re.split(r"[\s,]+", original.strip()) if p.strip(".")]
    if len(parts) <= 1:
        return _case_like(original, last)
    if "," in original:
        return _case_like(original, f"{last}, {first}")
    if len(parts) >= 3:
        return _case_like(original, f"{first} {middle}. {last}")
    return _case_like(original, f"{first} {last}")


def _fake_org(rng: random.Random, original: str) -> str:
    with _lock:
        _faker.seed_instance(rng.getrandbits(63))
        name = _faker.company()
    m = _ORG_SUFFIX_RE.search(original.strip())
    if m and not _ORG_SUFFIX_RE.search(name):
        name = f"{name} {m.group(1)}"
    return _case_like(original, name)


def _fake_address(rng: random.Random, original: str) -> str:
    o = original.strip()
    with _lock:
        _faker.seed_instance(rng.getrandbits(63))
        if _PO_BOX_RE.match(o):
            value = f"P.O. Box {rng.randint(100, 9999)}"
        elif _CITY_STATE_ZIP_RE.match(o):
            value = f"{_faker.city()}, {_faker.state_abbr(include_territories=False)} {_faker.postcode()}"
        else:
            value = f"{rng.randint(10, 9899)} {_faker.last_name()} {rng.choice(_STREET_SUFFIXES)}"
            unit = _UNIT_RE.search(o)
            if unit:
                value += f", {unit.group(1)} {rng.randint(1, 999)}"
    return _case_like(original, value)


def _fake_email(rng: random.Random) -> str:
    with _lock:
        _faker.seed_instance(rng.getrandbits(63))
        first, last = _faker.first_name().lower(), _faker.last_name().lower()
    domain = rng.choice(["example.com", "example.org", "example.net"])
    sep = rng.choice([".", "_", ""])
    return f"{first}{sep}{last}{rng.randint(1, 99)}@{domain}"


def _fake_phone(rng: random.Random, original: str) -> str:
    n = sum(ch.isdigit() for ch in original)
    core = f"{rng.choice(_AREA_CODES)}55501{rng.randint(0, 99):02d}"   # NXX 555-01xx: reserved for fiction
    if n == 10:
        return refill(original, core, rng)
    if n == 11 and original.strip().lstrip("+").startswith("1"):
        return refill(original, "1" + core, rng)
    if n == 7:
        return refill(original, core[3:], rng)
    return refill(original, _digits(rng, n), rng)


def _fake_card(rng: random.Random, original: str) -> str:
    n = sum(ch.isdigit() for ch in original)
    n = n if 13 <= n <= 19 else 16
    body = "0" + _digits(rng, n - 2)
    return refill(original, body + _luhn_check_digit(body), rng)


def _fake_routing(rng: random.Random, original: str) -> str:
    first8 = "99" + _digits(rng, 6)
    return refill(original, first8 + _aba_check_digit(first8), rng)


def _fake_iban(rng: random.Random, original: str) -> str:
    compact = re.sub(r"\s", "", original)
    country = compact[:2].upper() if compact[:2].isalpha() else "GB"
    body = compact[4:]
    bban = "".join(chr(rng.randint(65, 90)) if c.isalpha() else str(rng.randint(0, 9)) for c in body)
    full = country + _iban_check(country, bban) + bban
    # lay the new characters over the original's grouping
    out, i = [], 0
    for ch in original:
        if ch.isspace():
            out.append(ch)
        else:
            out.append(full[i] if i < len(full) else "")
            i += 1
    return "".join(out)


def _ordinal(day: int) -> str:
    if 11 <= day % 100 <= 13:
        return "th"
    return {1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th")


def _fake_date(rng: random.Random, original: str, *, dob: bool) -> str:
    o = original.strip()
    ym = re.search(r"(?<!\d)(?:19|20)\d{2}(?!\d)", o)
    year = rng.randint(1945, 2005) if dob else (int(ym.group(0)) if ym else 2020)
    month, day = rng.randint(1, 12), rng.randint(1, 28)
    mm = _MONTH_RE.search(o)
    if mm and ym:
        # month-name form: swap the month, day and year tokens in place, keeping the original's style
        name = _MONTHS[month - 1]
        tok = mm.group(0)
        core = tok.rstrip(".")
        if core.lower() not in {m_.lower() for m_ in _MONTHS} and name != "May":   # keep abbreviations abbreviated
            name = name[: 4 if len(core) == 4 else 3] + ("." if tok.endswith(".") else "")
        if core.isupper():
            name = name.upper()
        repl = [(mm.start(), mm.end(), name), (ym.start(), ym.end(), str(year))]
        for m in re.finditer(r"(?<!\d)(\d{1,2})(st|nd|rd|th)?(?!\d)", o):
            if ym.start() <= m.start() < ym.end():
                continue
            d = f"{day:02d}" if len(m.group(1)) == 2 else str(day)
            if m.group(2):
                d += _ordinal(day)
            repl.append((m.start(), m.end(), d))
            break
        for s_, e_, t in sorted(repl, reverse=True):
            o = o[:s_] + t + o[e_:]
        return o
    m = re.fullmatch(r"(\d{4})([-/.])(\d{2})\2(\d{2})", o)
    if m:
        return f"{year}{m.group(2)}{month:02d}{m.group(2)}{day:02d}"
    m = re.fullmatch(r"(\d{1,2})([-/.])(\d{1,2})\2(\d{4})", o)
    if m:
        pad = len(m.group(1)) == 2 or len(m.group(3)) == 2
        a = f"{month:02d}" if pad else str(month)
        b = f"{day:02d}" if pad else str(day)
        return f"{a}{m.group(2)}{b}{m.group(2)}{year}"
    return f"{month:02d}/{day:02d}/{year}"


def _fake_ip(rng: random.Random, original: str) -> str:
    if ":" in original:
        return "2001:db8:" + ":".join(f"{rng.randint(0, 0xFFFF):x}" for _ in range(4))
    return f"{rng.choice(_TEST_NETS)}.{rng.randint(1, 254)}"


def _fake_mac(rng: random.Random, original: str) -> str:
    sep = "-" if "-" in original else ":"
    octets = ["02"] + [f"{rng.randint(0, 255):02x}" for _ in range(5)]
    value = sep.join(octets)
    return value.upper() if any(c.isupper() for c in original) else value


def _fake_url(rng: random.Random, original: str) -> str:
    with _lock:
        _faker.seed_instance(rng.getrandbits(63))
        slug = _faker.slug()
    scheme = "http://" if original.lower().startswith("http://") else "https://" if "://" in original else "www."
    host = "example.com" if scheme != "www." else "example.com"
    return f"{scheme}{host}/{slug}"


def generate(etype: EntityType, original: str, *, seed: str, key: str, attempt: int = 0,
             surname_hint: str | None = None) -> str | None:
    """A fake for *original*, or None when the type has no sensible fake (secrets, faces, custom terms)."""
    rng = rng_for(seed, key, attempt)
    if etype == EntityType.PERSON:
        return _fake_person(rng, original, surname_hint)
    if etype == EntityType.ORG:
        return _fake_org(rng, original)
    if etype == EntityType.ADDRESS:
        return _fake_address(rng, original)
    if etype == EntityType.EMAIL:
        return _fake_email(rng)
    if etype == EntityType.PHONE:
        return _fake_phone(rng, original)
    if etype in (EntityType.SSN, EntityType.ITIN, EntityType.TAX_ID):
        return refill(original, fake_ssn_digits(rng), rng)
    if etype == EntityType.EIN:
        return refill(original, rng.choice(_UNASSIGNED_EIN_PREFIXES) + _digits(rng, 7), rng)
    if etype == EntityType.PTIN:
        return refill(original, _digits(rng, 8), rng)
    if etype == EntityType.ROUTING:
        return _fake_routing(rng, original)
    if etype == EntityType.ACCOUNT:
        n = sum(ch.isdigit() for ch in original)
        return refill(original, str(rng.randint(1, 9)) + _digits(rng, max(0, n - 1)), rng)
    if etype == EntityType.CARD:
        return _fake_card(rng, original)
    if etype == EntityType.IBAN:
        return _fake_iban(rng, original)
    if etype == EntityType.ID_NUMBER:
        n = sum(ch.isdigit() for ch in original)
        letters = "".join(chr(rng.randint(65, 90)) for _ in range(sum(ch.isalpha() for ch in original)))
        return refill(original, _digits(rng, n), rng, letters=letters)
    if etype == EntityType.DOB:
        return _fake_date(rng, original, dob=True)
    if etype == EntityType.DATE:
        return _fake_date(rng, original, dob=False)
    if etype == EntityType.IP:
        return _fake_ip(rng, original)
    if etype == EntityType.MAC:
        return _fake_mac(rng, original)
    if etype == EntityType.URL:
        return _fake_url(rng, original)
    return None


# Types whose fakes are random digits/letters of the right shape rather than values from a reserved range.
UNRESERVED_TYPES = {EntityType.ACCOUNT, EntityType.IBAN, EntityType.ID_NUMBER, EntityType.PTIN}
