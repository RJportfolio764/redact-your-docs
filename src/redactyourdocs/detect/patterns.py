"""Regex + checksum detectors. Deterministic, language-independent, run on every text."""

from __future__ import annotations

import re

import phonenumbers

from ..models import EntityType
from . import checksums as ck
from .base import DetectContext, RawMatch, fold_digits

# ---------------------------------------------------------------------------
# Dollar amounts / numbers that must never be treated as identifiers
# ---------------------------------------------------------------------------
_AMOUNT_RES = [
    re.compile(r"\(?-?\$\s?\d[\d,]*(?:\.\d+)?\)?"),                 # $1,234.56  $ 12
    re.compile(r"(?<![\w.-])\(?-?\d{1,3}(?:,\d{3})+(?:\.\d+)?\)?(?![\w-])"),   # 52,345 or 52,345.67
    re.compile(r"(?<![\w.-])\(?-?\d+\.\d{2}\)?(?![\w.-])"),           # 1234.56
    re.compile(r"(?<![\w-])1545-\d{4}(?![\w-])"),                      # OMB No. 1545-0008
    re.compile(r"(?i)\bcat\.?\s*no\.?\s*\d+[A-Z]?\b"),
    re.compile(r"(?i)\bpage\s+\d+\s+of\s+\d+\b"),
    re.compile(r"(?i)\bform\s+(?:w-?2|w-?3|w-?4|w-?9|1040(?:-?[A-Z]{1,2})?|1099-?[A-Z]{1,4}|1098(?:-?[A-Z]{1,2})?|1095-?[A-C]|940|941|4868|8879)\b"),
    re.compile(r"(?i)\b(?:schedule|sch\.?)\s+[A-Z0-9-]{1,4}\b"),
]


def amount_spans(text: str) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    for rx in _AMOUNT_RES:
        for m in rx.finditer(text):
            spans.append((m.start(), m.end()))
    return spans


# ---------------------------------------------------------------------------
# Patterns
# ---------------------------------------------------------------------------
EMAIL_RE = re.compile(r"(?<![\w.+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}(?![\w-])")
URL_RE = re.compile(r"(?i)\b(?:https?://|www\.)[^\s<>\"')\]]+")
IPV4_RE = re.compile(r"(?<![\d.])(?:25[0-5]|2[0-4]\d|1?\d?\d)(?:\.(?:25[0-5]|2[0-4]\d|1?\d?\d)){3}(?![\d.])")
IPV6_RE = re.compile(r"(?<![:\w])(?:[0-9a-fA-F]{1,4}:){2,7}[0-9a-fA-F]{1,4}(?![:\w])")
MAC_RE = re.compile(r"(?<![\w:])(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}(?![\w:])")

SSN_DASHED_RE = re.compile(r"(?<![\dA-Za-z-])([0-9OoIlSB]{3})[-‐-― .]([0-9OoIlSB]{2})[-‐-― .]([0-9OoIlSB]{4})(?![\dA-Za-z-])")
SSN_MASKED_RE = re.compile(r"(?i)(?<![\w-])(?:x{3}|\*{3}|●{3}|•{3})[-\s]?(?:x{2}|\*{2}|●{2}|•{2})[-\s]?(\d{4})(?![\w-])")
SSN_PARTIAL_RE = re.compile(r"(?i)(?<![\w-])\d{3}[-\s]?(?:x{2}|\*{2})[-\s]?\d{4}(?![\w-])")
NINE_DIGITS_RE = re.compile(r"(?<![\dA-Za-z.,$-])[0-9OoIlSB]{9}(?![\dA-Za-z.,-])")
EIN_RE = re.compile(r"(?<![\dA-Za-z-])(\d{2})-(\d{7})(?![\dA-Za-z-])")
PTIN_RE = re.compile(r"(?<![\w-])P\d{8}(?![\w-])")
CARD_RE = re.compile(r"(?<![\d-])(?:\d[ -]?){12,18}\d(?![\d-])")
IBAN_RE = re.compile(r"(?<![A-Z0-9])[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{4}){2,7}(?:[ ]?[A-Z0-9]{1,4})?(?![A-Z0-9])")
PHONE_RE = re.compile(
    r"(?<![\w.-])(?:\+?\d{1,3}[ .-]?)?(?:\(\d{2,4}\)|\d{2,4})[ .-]?\d{3,4}[ .-]?\d{3,5}(?![\w-])"
)
# context-anchored numbers
ROUTING_CTX_RE = re.compile(r"(?i)\b(?:routing|aba|rtn|transit)\b[\s\w#.:()-]{0,40}?(?<![\d-])(\d{9})(?![\d-])")
ACCOUNT_CTX_RE = re.compile(
    r"(?i)\b(?:account|acct|acc)\.?\s*(?:number|num|no|#)?\s*[:#.-]?\s*(?<![\d])([\d][\d -]{3,20}\d)(?![\d-])"
)
PASSPORT_CTX_RE = re.compile(r"(?i)\bpassport\s*(?:number|no\.?|#)?\s*[:#]?\s*([A-Z0-9]{6,9})\b")
DL_CTX_RE = re.compile(r"(?i)\b(?:driver'?s?\s*licen[cs]e|dl|license)\s*(?:number|no\.?|#)?\s*[:#]?\s*([A-Z0-9-]{5,15})\b")
MEMBER_ID_CTX_RE = re.compile(r"(?i)\b(?:member|policy|claim|patient|employee|customer|case|control|reference|ref|id)\s*(?:number|num|no|id|#)\s*[:#.-]?\s*([A-Z0-9][A-Z0-9-]{4,20})\b")

MONTHS = r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
DATE_RES = [
    re.compile(r"(?<![\d/-])(?:0?[1-9]|1[0-2])[/-](?:0?[1-9]|[12]\d|3[01])[/-](?:19|20)\d{2}(?![\d/-])"),
    re.compile(r"(?<![\d-])(?:19|20)\d{2}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])(?![\d-])"),
    re.compile(rf"\b{MONTHS}\.?\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+(?:19|20)\d{{2}}\b", re.I),
    re.compile(rf"\b\d{{1,2}}(?:st|nd|rd|th)?\s+{MONTHS}\.?,?\s+(?:19|20)\d{{2}}\b", re.I),
]
DOB_CTX_RE = re.compile(r"(?i)\b(?:date\s+of\s+birth|birth\s*date|dob|born|birthday)\b")

CREDENTIAL_RES = [
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "aws access key"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"), "jwt"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b"), "github token"),
    (re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"), "slack token"),
    (re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{20,}\b"), "api key"),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"), "google api key"),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"), "private key"),
    (re.compile(r"(?i)\b(?:api[_-]?key|secret[_-]?key|access[_-]?token|auth[_-]?token|password|passwd|pwd|secret|token)\b\s*[:=]\s*[\"']?([^\s\"',;]{6,})"), "credential assignment"),
]

STREET_SUFFIX = (r"(?:St|Street|Ave|Avenue|Rd|Road|Blvd|Boulevard|Dr|Drive|Ln|Lane|Ct|Court|Way|Pl|Place|Pkwy|Parkway|"
                 r"Hwy|Highway|Cir|Circle|Ter|Terrace|Trl|Trail|Loop|Run|Sq|Square|Plaza|Row|Path|Pike|Aly|Alley)")
# NOTE: only horizontal whitespace inside these — page text joins lines with "\n" and an address must not
# swallow the numbers on the line above it.
ADDRESS_RES = [
    re.compile(rf"(?<![\w#-])\d{{1,6}}[A-Z]?[ \t]+(?:[NSEW]\.?[ \t]+|North[ \t]+|South[ \t]+|East[ \t]+|West[ \t]+)?(?:[A-Z0-9][\w.'-]*[ \t]+){{0,5}}?{STREET_SUFFIX}\b\.?(?:[, \t]+(?:Apt|Apartment|Suite|Ste|Unit|Bldg|Floor|Fl|#)\.?[ \t]*[\w-]+)?", re.I),
    re.compile(r"(?i)\bP\.?[ \t]?O\.?[ \t]+Box[ \t]+\d+[A-Z]?\b"),
    re.compile(r"\b[A-Z][A-Za-z.'-]+(?:[ \t][A-Z][A-Za-z.'-]+){0,3},?[ \t]+[A-Z]{2}[ \t]+\d{5}(?:-\d{4})?\b"),   # City, ST 12345
]
US_ZIP_LINE_RE = re.compile(r"(?<![\d-])\d{5}(?:-\d{4})?(?![\d-])")

STATE_NAMES = {
    "alabama", "alaska", "arizona", "arkansas", "california", "colorado", "connecticut", "delaware", "florida",
    "georgia", "hawaii", "idaho", "illinois", "indiana", "iowa", "kansas", "kentucky", "louisiana", "maine",
    "maryland", "massachusetts", "michigan", "minnesota", "mississippi", "missouri", "montana", "nebraska", "nevada",
    "new hampshire", "new jersey", "new mexico", "new york", "north carolina", "north dakota", "ohio", "oklahoma",
    "oregon", "pennsylvania", "rhode island", "south carolina", "south dakota", "tennessee", "texas", "utah", "vermont",
    "virginia", "washington", "west virginia", "wisconsin", "wyoming", "district of columbia",
}


def _overlaps(spans: list[tuple[int, int]], s: int, e: int) -> bool:
    return any(s < xe and xs < e for xs, xe in spans)


class PatternDetector:
    name = "patterns"

    def detect(self, text: str, ctx: DetectContext) -> list[RawMatch]:
        out: list[RawMatch] = []
        excluded = list(ctx.excluded_spans) + amount_spans(text)
        taken: list[tuple[int, int]] = []  # spans already claimed by a higher-specificity match in this detector

        def add(s: int, e: int, t: EntityType, score: float, source: str, reason: str = "", *, numeric: bool = True) -> bool:
            if e <= s:
                return False
            if numeric and _overlaps(excluded, s, e):
                return False
            if _overlaps(taken, s, e):
                return False
            out.append(RawMatch(s, e, t, score, source, text[s:e], reason))
            taken.append((s, e))
            return True

        # --- credentials first (they contain everything) ---
        for rx, label in CREDENTIAL_RES:
            for m in rx.finditer(text):
                s, e = (m.start(1), m.end(1)) if m.lastindex else (m.start(), m.end())
                add(s, e, EntityType.CREDENTIAL, 0.95, "structural:credential", label, numeric=False)

        # --- structural, unambiguous ---
        for m in EMAIL_RE.finditer(text):
            add(m.start(), m.end(), EntityType.EMAIL, 0.99, "structural:email", numeric=False)
        for m in URL_RE.finditer(text):
            add(m.start(), m.end(), EntityType.URL, 0.7, "structural:url", numeric=False)
        for m in IBAN_RE.finditer(text):
            if ck.iban_valid(m.group(0)):
                add(m.start(), m.end(), EntityType.IBAN, 0.97, "checksum:iban", "IBAN mod-97 valid")
        for m in MAC_RE.finditer(text):
            add(m.start(), m.end(), EntityType.MAC, 0.9, "structural:mac")
        for m in IPV4_RE.finditer(text):
            add(m.start(), m.end(), EntityType.IP, 0.85, "structural:ipv4")
        for m in IPV6_RE.finditer(text):
            if m.group(0).count(":") >= 3:
                add(m.start(), m.end(), EntityType.IP, 0.8, "structural:ipv6")

        # --- tax / government ids ---
        for m in PTIN_RE.finditer(text):
            add(m.start(), m.end(), EntityType.PTIN, 0.95, "structural:ptin")
        for m in SSN_MASKED_RE.finditer(text):
            add(m.start(), m.end(), EntityType.SSN, 0.9, "structural:ssn-masked", "masked SSN (last 4 digits)")
        for m in SSN_PARTIAL_RE.finditer(text):
            add(m.start(), m.end(), EntityType.SSN, 0.9, "structural:ssn-masked", "partially masked SSN")
        for m in EIN_RE.finditer(text):
            d = m.group(1) + m.group(2)
            if ck.ein_prefix_valid(d):
                add(m.start(), m.end(), EntityType.EIN, 0.92, "checksum:ein", "EIN shape with valid prefix")
            else:
                add(m.start(), m.end(), EntityType.EIN, 0.6, "numeric:ein", "EIN shape, unusual prefix")
        for m in SSN_DASHED_RE.finditer(text):
            raw = m.group(0)
            d = fold_digits(raw)
            digits = re.sub(r"\D", "", d)
            if len(digits) != 9:
                continue
            if ck.itin_valid(digits):
                add(m.start(), m.end(), EntityType.ITIN, 0.95, "checksum:itin", "ITIN range")
            elif ck.ssn_structurally_valid(digits):
                sc = 0.95 if raw == d else 0.8
                add(m.start(), m.end(), EntityType.SSN, sc, "checksum:ssn", "SSN structure valid")
            elif ck.ssn_structurally_valid(digits, allow_known_invalid=True):
                add(m.start(), m.end(), EntityType.SSN, 0.7, "numeric:ssn", "SSN-shaped (known test number)")
            else:
                add(m.start(), m.end(), EntityType.SSN, 0.55, "numeric:ssn", "SSN-shaped, fails structure rules")

        # context-anchored numbers before bare numbers
        for m in ROUTING_CTX_RE.finditer(text):
            d = m.group(1)
            if ck.aba_routing_valid(d):
                add(m.start(1), m.end(1), EntityType.ROUTING, 0.95, "checksum:routing", "ABA checksum valid, routing context")
            else:
                add(m.start(1), m.end(1), EntityType.ROUTING, 0.7, "numeric:routing", "routing context")
        for m in ACCOUNT_CTX_RE.finditer(text):
            val = m.group(1)
            if len(re.sub(r"\D", "", val)) >= 4:
                add(m.start(1), m.end(1), EntityType.ACCOUNT, 0.85, "structural:account", "account-number context")
        for m in PASSPORT_CTX_RE.finditer(text):
            add(m.start(1), m.end(1), EntityType.ID_NUMBER, 0.85, "structural:passport", "passport context")
        for m in DL_CTX_RE.finditer(text):
            add(m.start(1), m.end(1), EntityType.ID_NUMBER, 0.8, "structural:dl", "driver's license context")
        for m in MEMBER_ID_CTX_RE.finditer(text):
            val = m.group(1)
            if any(ch.isdigit() for ch in val):
                add(m.start(1), m.end(1), EntityType.ID_NUMBER, 0.6, "numeric:id", "id-number context")

        for m in CARD_RE.finditer(text):
            if ck.luhn_valid(m.group(0)):
                add(m.start(), m.end(), EntityType.CARD, 0.95, "checksum:card", "Luhn valid")

        # bare 9-digit numbers: SSN by structure (recall over precision; score reflects doubt)
        for m in NINE_DIGITS_RE.finditer(text):
            raw = m.group(0)
            digits = re.sub(r"\D", "", fold_digits(raw))
            if len(digits) != 9:
                continue
            base = 0.5 if ctx.profile == "tax" else 0.4
            if raw != fold_digits(raw):
                base -= 0.1
            if ck.aba_routing_valid(digits) and re.search(r"(?i)rout|aba|bank|deposit", text[max(0, m.start() - 80):m.start()]):
                add(m.start(), m.end(), EntityType.ROUTING, 0.8, "checksum:routing", "ABA checksum valid near bank context")
            elif ck.itin_valid(digits):
                add(m.start(), m.end(), EntityType.ITIN, base + 0.2, "numeric:itin", "9 digits in ITIN range")
            elif ck.ssn_structurally_valid(digits):
                add(m.start(), m.end(), EntityType.SSN, base, "numeric:ssn", "9 digits, SSN structure valid")
            elif ck.ein_prefix_valid(digits):
                add(m.start(), m.end(), EntityType.TAX_ID, base - 0.1, "numeric:taxid", "9 digits, EIN-like prefix")

        # phones (validated) — after ids so SSNs/EINs are not mistaken for phone numbers
        for m in PHONE_RE.finditer(text):
            raw = m.group(0)
            digits = re.sub(r"\D", "", raw)
            if not 7 <= len(digits) <= 15 or _overlaps(taken, m.start(), m.end()):
                continue
            score = 0.0
            formatted = bool(re.search(r"[()\s.-]", raw.strip())) and len(digits) >= 10
            for cand in ({raw, "+" + raw.lstrip("+")} if raw.strip().startswith("+") or len(digits) > 10 else {raw}):
                try:
                    num = phonenumbers.parse(cand, "US")
                except phonenumbers.NumberParseException:
                    continue
                if phonenumbers.is_valid_number(num):
                    score = 0.92
                    break
                if formatted and phonenumbers.is_possible_number(num):
                    score = max(score, 0.7)
            if score:
                add(m.start(), m.end(), EntityType.PHONE, score, "structural:phone",
                    "valid phone number" if score > 0.9 else "phone-shaped number")

        # dates (full dates only, never bare years); DOB if context nearby
        date_hits = sorted({(m.start(), m.end()) for rx in DATE_RES for m in rx.finditer(text)})
        prev_end = 0
        for s_, e_ in date_hits:
            before = text[max(0, s_ - 30, prev_end):s_]
            prev_end = e_
            if DOB_CTX_RE.search(before):
                add(s_, e_, EntityType.DOB, 0.95, "structural:dob", "date near 'date of birth'", numeric=False)
            else:
                add(s_, e_, EntityType.DATE, 0.55, "date", "full date", numeric=False)

        # addresses
        for rx in ADDRESS_RES:
            for m in rx.finditer(text):
                val = m.group(0)
                if val.casefold().strip() in STATE_NAMES:
                    continue
                add(m.start(), m.end(), EntityType.ADDRESS, 0.8, "structural:address", "address shape", numeric=False)

        out.sort(key=lambda r: (r.start, -r.end))
        return out


# Column headers in spreadsheets/CSVs that tell us what every cell below them is.
_HEADER_TYPES: list[tuple[re.Pattern, EntityType]] = [
    (re.compile(r"(?i)\b(ssn|social\s*security|tin)\b"), EntityType.SSN),
    (re.compile(r"(?i)\b(ein|employer\s*id)\b"), EntityType.EIN),
    (re.compile(r"(?i)\b(e-?mail)\b"), EntityType.EMAIL),
    (re.compile(r"(?i)\b(phone|mobile|cell|telephone|tel|fax)\b"), EntityType.PHONE),
    (re.compile(r"(?i)\b(routing|aba)\b"), EntityType.ROUTING),
    (re.compile(r"(?i)\b(account\s*(no|num|number|#)?|acct|iban)\b"), EntityType.ACCOUNT),
    (re.compile(r"(?i)\b(card\s*(no|num|number)?|credit\s*card|pan)\b"), EntityType.CARD),
    (re.compile(r"(?i)\b(dob|date\s*of\s*birth|birth\s*date|birthday)\b"), EntityType.DOB),
    (re.compile(r"(?i)\b(passport|licen[cs]e|driver|dl\s*no|member\s*id|patient\s*id|employee\s*id|customer\s*id)\b"), EntityType.ID_NUMBER),
    (re.compile(r"(?i)\b(address|street|city|town|zip|postal|postcode|state|county)\b"), EntityType.ADDRESS),
    (re.compile(r"(?i)\b(company|employer|organi[sz]ation|vendor|business)\b"), EntityType.ORG),
    (re.compile(r"(?i)\b(first|given|last|surname|family|middle|full|name|employee|customer|patient|client|contact|owner|spouse|dependent|applicant|borrower|payee|recipient)\b"), EntityType.PERSON),
    (re.compile(r"(?i)\b(ip)\b"), EntityType.IP),
    (re.compile(r"(?i)\b(password|secret|token|api\s*key)\b"), EntityType.CREDENTIAL),
]
_HEADER_NOT = re.compile(r"(?i)\b(file|product|item|project|column|field|table|sheet|type|status|category|amount|total|balance|price|cost|wage|salary|tax|id)\b$")


def header_entity(header: str) -> EntityType | None:
    """Entity type implied by a column header ('Last name' → PERSON, 'SSN' → SSN), or None."""
    h = (header or "").strip()
    if not h or len(h) > 40:
        return None
    for rx, et in _HEADER_TYPES:
        if rx.search(h):
            if et == EntityType.PERSON and re.search(r"(?i)\b(file|product|item|project|company|user\s*name|username|login)\b", h):
                return None
            return et
    return None


def column_value_ok(etype: EntityType, value: str) -> bool:
    v = value.strip()
    if not v or len(v) > 120:
        return False
    if etype in (EntityType.PERSON, EntityType.ORG, EntityType.ADDRESS):
        return bool(re.search(r"[A-Za-z]", v)) and not re.fullmatch(r"(?i)(n/?a|none|null|-|unknown|same|yes|no|true|false)", v)
    if etype in (EntityType.SSN, EntityType.EIN, EntityType.PHONE, EntityType.ROUTING, EntityType.ACCOUNT, EntityType.CARD):
        return sum(ch.isdigit() for ch in v) >= 4
    return True
