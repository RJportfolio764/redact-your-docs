"""US tax-form profile: form classification, label-anchored field redaction, wage-box amount exclusion.

Works on the geometry of a page (lines + boxes), so it handles both text-layer and OCR'd pages. On text-layer
pages the drawn box borders (page.get_drawings) are used as containers: the smallest drawn rectangle around a
label is the field, and everything inside it that is not a label is the value.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..models import Box, EntityType, Finding
from ..textmap import Line, PageText
from . import checksums as ck
from .base import DetectContext, fold_digits

# --- form classification -----------------------------------------------------
_FORM_KEYWORDS: list[tuple[re.Pattern, int, str]] = [
    (re.compile(r"form\s*w-?2\b|wage and tax statement"), 3, "W-2"),
    (re.compile(r"form\s*1040(?:-?[a-z]{1,2})?\b|u\.?s\.? individual income tax return"), 3, "1040"),
    (re.compile(r"1099-?(?:nec|misc|int|div|r|k|g|b|s|q|sa|c|oid|patr)\b"), 3, "1099"),
    (re.compile(r"form\s*1098(?:-?[a-z])?\b|mortgage interest statement"), 3, "1098"),
    (re.compile(r"schedule\s*k-?1\b|partner'?s share of income"), 3, "K-1"),
    (re.compile(r"form\s*w-?9\b|request for taxpayer identification"), 3, "W-9"),
    (re.compile(r"form\s*w-?4\b|employee'?s withholding certificate"), 3, "W-4"),
    (re.compile(r"form\s*1095-?[abc]\b"), 3, "1095"),
    (re.compile(r"omb no\.?\s*1545"), 2, ""),
    (re.compile(r"department of the treasury|internal revenue service"), 1, ""),
    (re.compile(r"employer identification number|employee'?s social security number|payer'?s tin|recipient'?s tin"), 1, ""),
]


def classify_tax_form(texts: list[str]) -> tuple[bool, list[str], int]:
    blob = "\n".join(texts[:3]).casefold()
    blob = re.sub(r"[‘’]", "'", blob)
    score = 0
    kinds: list[str] = []
    for rx, w, kind in _FORM_KEYWORDS:
        if rx.search(blob):
            score += w
            if kind and kind not in kinds:
                kinds.append(kind)
    return score >= 3, kinds, score


# --- label lexicon -----------------------------------------------------------
@dataclass(frozen=True)
class LabelSpec:
    pattern: str
    value: str                 # SSN | EIN | TAX_ID | ROUTING | ACCOUNT | ID_NUMBER | PTIN | NAME | ADDRESS | PERSON_OR_ADDRESS
    directions: tuple[str, ...]
    max_dist: float
    forms: tuple[str, ...] = ()

    @property
    def regex(self) -> re.Pattern:
        return re.compile(self.pattern, re.I)


LABELS: list[LabelSpec] = [
    LabelSpec(r"\bemployee'?s?\s+social\s+security\s+(?:number|no\.?)", "SSN", ("below", "right"), 60),
    LabelSpec(r"\b(?:your|spouse'?s?|taxpayer'?s?|recipient'?s?|borrower'?s?|student'?s?|partner'?s?|shareholder'?s?)\s+social\s+security\s+(?:number|no\.?)", "SSN", ("right", "below"), 260),
    LabelSpec(r"\bsocial\s+security\s+(?:number|no\.?)\b", "SSN", ("right", "below"), 200),
    LabelSpec(r"(?<![a-z])ssn\b", "SSN", ("right", "below"), 200),
    LabelSpec(r"\bemployer\s+identification\s+(?:number|no\.?)|\(ein\)|(?<![a-z])ein\b", "EIN", ("below", "right"), 120),
    LabelSpec(r"\bpartnership'?s?\s+(?:employer\s+)?identification\s+number", "EIN", ("below", "right"), 60),
    LabelSpec(r"\b(?:payer|recipient|lender|borrower|filer|issuer|trustee|partner|shareholder|beneficiary|student|insurer|provider|employee)'?s?\s+(?:tin|taxpayer\s+identification\s+(?:number|no\.?)|identification\s+(?:number|no\.?)|identifying\s+number)", "TAX_ID", ("below", "right"), 120),
    LabelSpec(r"\btaxpayer\s+identification\s+(?:number|no\.?)|(?<![a-z])tin\b", "TAX_ID", ("right", "below"), 200),
    LabelSpec(r"\b(?:firm'?s?\s+)?ein\b", "EIN", ("right", "below"), 150),
    LabelSpec(r"\bptin\b", "PTIN", ("right", "below"), 150),
    LabelSpec(r"\brouting\s+(?:number|no\.?|#)", "ROUTING", ("right", "below"), 260),
    LabelSpec(r"\b(?:account|acct\.?)\s+(?:number|no\.?|#)", "ACCOUNT", ("right", "below"), 260),
    LabelSpec(r"\bcontrol\s+(?:number|no\.?)", "ID_NUMBER", ("below", "right"), 60),
    LabelSpec(r"\b(?:driver'?s?\s+licen[cs]e|dl)\s+(?:number|no\.?)", "ID_NUMBER", ("right", "below"), 200),
    LabelSpec(r"\bemployer'?s?\s+name,?\s+address,?\s+and\s+zip\s+code", "NAME_ADDRESS_BLOCK", ("below",), 110),
    LabelSpec(r"\bemployee'?s?\s+(?:first\s+)?name(?:\s+and\s+initial)?(?:\s+last\s+name)?", "NAME_BLOCK", ("below", "right"), 110),
    LabelSpec(r"\bemployee'?s?\s+address\s+and\s+zip\s+code", "ADDRESS_BLOCK", ("below",), 110),
    LabelSpec(r"\b(?:payer|recipient|lender|borrower|filer|partner|partnership|shareholder|corporation|beneficiary|student|employer)'?s?\s+name(?:,?\s+(?:street\s+)?address[\w ,]*)?", "NAME_ADDRESS_BLOCK", ("below", "right"), 120),
    LabelSpec(r"\byour\s+first\s+name\s+and\s+(?:middle\s+)?initial|\bfirst\s+name\s+and\s+(?:middle\s+)?initial", "NAME", ("below", "right"), 120),
    LabelSpec(r"(?<![a-z])last\s+name\b", "NAME", ("below", "right"), 120),
    LabelSpec(r"\bif\s+joint\s+return,?\s+spouse'?s?\s+first\s+name", "NAME", ("below", "right"), 120),
    LabelSpec(r"\bhome\s+address\s*\(number\s+and\s+street\)|\bhome\s+address\b|\bstreet\s+address\b", "ADDRESS", ("below", "right"), 160),
    LabelSpec(r"\bcity,?\s+town,?\s+or\s+post\s+office\b|\bcity\s+or\s+town\b", "ADDRESS", ("below", "right"), 220),
    LabelSpec(r"\bapt\.?\s+no\.?\b", "ADDRESS", ("below", "right"), 60),
    LabelSpec(r"\bzip\s+code\b|\bforeign\s+postal\s+code\b|\bforeign\s+province/state/county\b|\bforeign\s+country\s+name\b", "ADDRESS", ("below", "right"), 60),
    LabelSpec(r"(?<![a-z])state(?![a-z])(?!\s+(?:wages|income|tax|and|of|or))", "ADDRESS", ("below",), 40),
    LabelSpec(r"\bdependents?\b.*\bsocial\s+security\s+number|\(2\)\s*social\s+security\s+number", "SSN_COLUMN", ("below",), 300),
    LabelSpec(r"\bdate\s+of\s+birth\b|\bbirth\s*date\b|(?<![a-z])dob\b", "DOB", ("right", "below"), 160),
]

# W-2 / 1099 / 1098 money boxes: a bare number next to these labels is an amount, never an id.
_AMOUNT_LABEL_RE = re.compile(
    r"\b(?:wages|tips|compensation|comp\.?|tax\s+withheld|withheld|medicare|social\s+security\s+(?:wages|tax|tips)|"
    r"allocated\s+tips|dependent\s+care\s+benefits|nonqualified\s+plans|state\s+wages|state\s+income\s+tax|"
    r"local\s+wages|local\s+income\s+tax|nonemployee\s+compensation|rents|royalties|other\s+income|"
    r"interest\s+income|dividends|distributions|gross\s+proceeds|mortgage\s+interest|points|premiums|"
    r"taxable\s+amount|capital\s+gain|federal\s+income\s+tax|state\s+tax|box\s+\d{1,2}|"
    r"refund|amount\s+you\s+owe|adjusted\s+gross\s+income|total\s+income|taxable\s+income|"
    r"standard\s+deduction|payments|credit|credits|gross\s+distribution|employee\s+contributions)\b",
    re.I,
)
_BOX_CODE_RE = re.compile(r"^(?:[a-f]|\d{1,2}[a-d]?)\s+[A-Za-z]")
_AMOUNT_TOKEN_RE = re.compile(r"^\(?-?\$?\d[\d,]*(?:\.\d+)?\)?$")
_DIGITY_RE = re.compile(r"[0-9OoIlSB|]")

_NAME_WORD_RE = re.compile(r"^[A-Z][A-Za-z'.-]*,?$")
_KNOWN_LABEL_WORDS = {"name", "address", "zip", "code", "number", "and", "or", "first", "last", "initial", "middle", "no", "no.",
                      "spouse", "spouse's", "spouse’s", "your", "if", "joint", "return,", "return"}


def _norm_line(text: str) -> str:
    return re.sub(r"[‘’]", "'", text)


def _is_label_line(text: str) -> bool:
    t = _norm_line(text)
    return any(spec.regex.search(t) for spec in LABELS) or bool(_AMOUNT_LABEL_RE.search(t)) or bool(_BOX_CODE_RE.match(t))


def _encloses(b: Box, lbox: Box, slack: float = 2.0) -> bool:
    return b.x0 - slack <= lbox.x0 and b.x1 + slack >= lbox.x1 and b.y0 - slack <= lbox.y0 and b.y1 + slack >= lbox.y1


def _digits(tok: str) -> str:
    return re.sub(r"\D", "", fold_digits(tok))


def _is_amount_token(tok: str) -> bool:
    return bool(_AMOUNT_TOKEN_RE.match(tok)) and ("," in tok or "." in tok or "$" in tok)


class TaxFormDetector:
    name = "tax_forms"

    # ------------------------------------------------------------------ geometry helpers
    @staticmethod
    def _container(label_box: Box, drawings: list[Box] | None) -> Box | None:
        if not drawings:
            return None
        best = None
        for d in drawings:
            if d.x0 - 2 <= label_box.x0 and d.y0 - 2 <= label_box.y0 and d.x1 + 2 >= label_box.x1 and d.y1 + 2 >= label_box.y1:
                if d.area < 0.6 * (label_box.page and 1 or 1) * 612 * 792 and (best is None or d.area < best.area):
                    best = d
        return best

    @staticmethod
    def _in_box(b: Box, c: Box, slack: float = 1.5) -> bool:
        return b.x0 >= c.x0 - slack and b.x1 <= c.x1 + slack and b.y0 >= c.y0 - slack and b.y1 <= c.y1 + slack

    def _find_labels(self, pt: PageText) -> list[tuple[LabelSpec, int, int, int, Box]]:
        """(spec, line_idx, start, end, label_box) for every label occurrence, also catching labels wrapped over two lines."""
        hits = []
        for li, line in enumerate(pt.lines):
            text = _norm_line(line.text)
            for spec in LABELS:
                for m in spec.regex.finditer(text):
                    boxes = line.span_to_boxes(m.start(), m.end())
                    if boxes:
                        hits.append((spec, li, m.start(), m.end(), boxes[0]))
            # wrapped label: this line + the next one directly below
            if li + 1 < len(pt.lines):
                nxt = pt.lines[li + 1]
                if line.box and nxt.box and 0 <= nxt.box.y0 - line.box.y1 <= 1.2 * line.height and nxt.box.x0 < line.box.x1:
                    joined = text + " " + _norm_line(nxt.text)
                    for spec in LABELS:
                        for m in spec.regex.finditer(joined):
                            if m.start() < len(text) < m.end():
                                b1 = line.span_to_boxes(m.start(), len(text))
                                b2 = nxt.span_to_boxes(0, m.end() - len(text) - 1)
                                if b1 and b2:
                                    hits.append((spec, li, m.start(), len(text), b1[0].union(b2[0])))
        return hits

    # ------------------------------------------------------------------ amount zones
    def amount_zones(self, pt: PageText, drawings: list[Box] | None) -> list[tuple[int, int]]:
        """Page-text spans of numbers that sit in money boxes (so numeric detectors ignore them)."""
        spans: list[tuple[int, int]] = []
        for li, line in enumerate(pt.lines):
            m = _AMOUNT_LABEL_RE.search(_norm_line(line.text))
            if not m or not line.box:
                continue
            lb = line.span_to_boxes(m.start(), m.end())
            if not lb:
                continue
            lbox = lb[0]
            container = self._container(lbox, drawings)
            for lj, other in enumerate(pt.lines):
                if not other.box:
                    continue
                for wi, w in enumerate(other.words):
                    if not (re.fullmatch(r"\(?-?\$?[\d,]+(?:\.\d+)?\)?", w.text) and sum(ch.isdigit() for ch in w.text) >= 3):
                        continue
                    b = w.box
                    if container is not None:
                        inside = self._in_box(b, container)
                    else:
                        below = b.y0 > lbox.y0 + 0.5 * lbox.height and b.y0 - lbox.y1 <= 40 and b.x0 < lbox.x1 + 60 and b.x1 > lbox.x0 - 10
                        right = abs((b.y0 + b.y1) / 2 - (lbox.y0 + lbox.y1) / 2) < lbox.height and 0 <= b.x0 - lbox.x1 <= 200
                        inside = below or right
                    if inside:
                        spans.append(pt.word_span(lj, wi))
        return spans

    # ------------------------------------------------------------------ detection
    def detect_page(self, pt: PageText, drawings: list[Box] | None, ctx: DetectContext, file_id: str) -> list[Finding]:
        findings: list[Finding] = []
        labels = self._find_labels(pt)
        label_lines = {li for _, li, _, _, _ in labels}
        for spec, li, s, e, lbox in labels:
            container = self._container(lbox, drawings)
            if spec.value in ("SSN", "EIN", "TAX_ID", "ROUTING", "ACCOUNT", "ID_NUMBER", "PTIN", "DOB"):
                findings.extend(self._numeric_value(pt, spec, li, s, e, lbox, container, file_id))
            elif spec.value == "SSN_COLUMN":
                findings.extend(self._column_values(pt, spec, li, lbox, file_id))
            else:
                findings.extend(self._block_value(pt, spec, li, s, e, lbox, container, label_lines, file_id))
        return findings

    def _candidates(self, pt: PageText, spec: LabelSpec, li: int, lbox: Box, container: Box | None):
        """Yield (line_idx, word_idx, word, distance) for words in the search window."""
        for lj, line in enumerate(pt.lines):
            if not line.box:
                continue
            for wi, w in enumerate(line.words):
                b = w.box
                if container is not None:
                    if not self._in_box(b, container):
                        continue
                    if lj == li and b.x0 < lbox.x1 - 1:
                        continue   # the label's own words and the box code left of it
                    dist = max(0.0, b.y0 - lbox.y1) + 0.2 * abs(b.x0 - lbox.x0)
                    yield lj, wi, w, dist
                    continue
                for d in spec.directions:
                    if d == "right":
                        same_band = abs((b.y0 + b.y1) / 2 - (lbox.y0 + lbox.y1) / 2) < 0.9 * max(lbox.height, b.height)
                        if same_band and -1 <= b.x0 - lbox.x1 <= spec.max_dist:
                            yield lj, wi, w, (b.x0 - lbox.x1)
                            break
                    elif d == "below":
                        gap = b.y0 - lbox.y1
                        hor = b.x0 < lbox.x0 + max(lbox.width, 160) and b.x1 > lbox.x0 - 10
                        starts_below = b.y0 > lbox.y0 + 0.5 * lbox.height
                        if w.source == "widget" and _encloses(b, lbox):
                            starts_below, gap = True, 0.0   # field box contains its own label: the value is inside
                        if starts_below and gap <= spec.max_dist and hor:
                            yield lj, wi, w, max(0.0, gap) + 0.2 * abs(b.x0 - lbox.x0)
                            break

    def _numeric_value(self, pt, spec, li, s, e, lbox, container, file_id) -> list[Finding]:
        etype = EntityType[spec.value] if spec.value != "DOB" else EntityType.DOB
        cands = sorted(self._candidates(pt, spec, li, lbox, container), key=lambda c: c[3])
        if not cands:
            return []
        # group consecutive words on the same line so "536 22 1234" is one value
        by_line: dict[int, list[tuple[int, object]]] = {}
        for lj, wi, w, _ in cands:
            by_line.setdefault(lj, []).append((wi, w))
        best: tuple[float, list[Finding]] | None = None
        line_order = sorted(by_line, key=lambda lj: min(c[3] for c in cands if c[0] == lj))
        for lj in line_order:
            items = by_line[lj]
            if spec.value == "ID_NUMBER" and best is not None:
                break   # free-form ids: only the nearest line with a value qualifies
            items.sort()
            line = pt.lines[lj]
            n = len(items)
            for a in range(n):
                for b in range(a, min(n, a + 4)):
                    wis = [items[k][0] for k in range(a, b + 1)]
                    if wis != list(range(wis[0], wis[0] + len(wis))):
                        break
                    toks = [items[k][1].text for k in range(a, b + 1)]
                    joined = " ".join(toks)
                    if any(_is_amount_token(t) for t in toks):
                        continue
                    val = self._match_value(joined, spec.value)
                    if val is None:
                        continue
                    score, reason = val
                    s0, _ = line.word_span(wis[0])
                    _, e0 = line.word_span(wis[-1])
                    boxes = line.span_to_boxes(s0, e0)
                    dist = min(c[3] for c in cands if c[0] == lj and c[1] in wis)
                    f = Finding.create(file_id, etype, joined, score, "tax:label:" + spec.value.lower(), page=pt.page,
                                       boxes=boxes, reason=f"{reason}; label '{pt.lines[li].text[s:e].strip()}'")
                    key = dist - (2 if score >= 0.9 else 0)
                    if best is None or key < best[0]:
                        best = (key, [f])
        return best[1] if best else []

    @staticmethod
    def _match_value(joined: str, vtype: str) -> tuple[float, str] | None:
        if vtype == "DOB":
            if re.search(r"\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{4}-\d{2}-\d{2}", joined):
                return 0.95, "date under DOB label"
            return None
        if vtype == "PTIN":
            if re.fullmatch(r"P\s?\d{8}", joined.replace("-", "")):
                return 0.95, "PTIN shape"
            return None
        masked = re.fullmatch(r"(?i)(?:x{3}|\*{3}|●{3}|•{3})[-\s]?(?:x{2}|\*{2}|●{2}|•{2})[-\s]?\d{4}", joined)
        if masked and vtype in ("SSN", "TAX_ID"):
            return 0.95, "masked SSN"
        d = _digits(joined)
        if vtype == "ID_NUMBER" and not re.fullmatch(r"[\dOoIlSB|\s.\-–—()/]+", joined):
            d = re.sub(r"\D", "", joined)
        elif not d or not re.fullmatch(r"[\dOoIlSB|\s.\-–—()/]+", joined):
            return None
        if vtype in ("SSN", "TAX_ID"):
            if len(d) == 9:
                if ck.ssn_structurally_valid(d, allow_known_invalid=True):
                    return 0.97, "9 digits, SSN structure valid"
                if ck.ein_prefix_valid(d):
                    return 0.9, "9 digits, EIN-like"
                return 0.7, "9 digits, fails checksum (possible OCR error)"
            if 7 <= len(d) <= 11:
                return 0.6, f"{len(d)} digits under id label (possible OCR error)"
            return None
        if vtype == "EIN":
            if len(d) == 9:
                return (0.95, "EIN shape with valid prefix") if ck.ein_prefix_valid(d) else (0.8, "9 digits under EIN label")
            if 7 <= len(d) <= 11:
                return 0.6, f"{len(d)} digits under EIN label"
            return None
        if vtype == "ROUTING":
            if len(d) == 9:
                return (0.97, "ABA checksum valid") if ck.aba_routing_valid(d) else (0.8, "9 digits under routing label")
            return None
        if vtype == "ACCOUNT":
            if 5 <= len(d) <= 17 and not re.fullmatch(r"(19|20)\d{2}", d):
                return 0.9, "digits under account label"
            return None
        if vtype == "ID_NUMBER":
            if len(d) >= 2 and len(joined) <= 24 and not _is_label_line(joined):
                return 0.85, "value under id label"
            return None
        return None

    def _column_values(self, pt, spec, li, lbox, file_id) -> list[Finding]:
        out = []
        for lj in range(li + 1, len(pt.lines)):
            line = pt.lines[lj]
            if not line.box or line.box.y0 - lbox.y1 > spec.max_dist:
                break
            if _is_label_line(line.text) and not re.search(r"\d{3}[-\s]?\d{2}[-\s]?\d{4}", line.text):
                continue
            for wi, w in enumerate(line.words):
                if w.box.x1 < lbox.x0 - 20 or w.box.x0 > lbox.x1 + 60:
                    continue
                d = _digits(w.text)
                if len(d) == 9:
                    s, e = line.word_span(wi)
                    out.append(Finding.create(file_id, EntityType.SSN, w.text, 0.9, "tax:label:ssn_column", page=pt.page,
                                              boxes=line.span_to_boxes(s, e), reason="SSN column"))
        return out

    def _block_value(self, pt, spec, li, s, e, lbox, container, label_lines, file_id) -> list[Finding]:
        """Name / address block under a label: all non-label lines in the container (or below the label)."""
        out: list[Finding] = []
        etype_default = {"NAME": EntityType.PERSON, "NAME_BLOCK": EntityType.PERSON, "ADDRESS": EntityType.ADDRESS,
                         "ADDRESS_BLOCK": EntityType.ADDRESS, "NAME_ADDRESS_BLOCK": EntityType.PERSON}[spec.value]
        # value words on the label line itself, to the right of the label (1040 style "Last name  Public")
        line = pt.lines[li]
        right_words = [(wi, w) for wi, w in enumerate(line.words)
                       if w.box.x0 >= lbox.x1 - 1 and w.box.x0 - lbox.x1 <= spec.max_dist and (container is None or self._in_box(w.box, container))]
        right_words = [(wi, w) for wi, w in right_words if not _is_label_line(w.text) and w.text.strip(".,").casefold() not in _KNOWN_LABEL_WORDS]
        if right_words and _is_label_line(" ".join(w.text for _, w in right_words)):
            right_words = []
        if right_words:
            joined_r = " ".join(w.text for _, w in right_words)
            n_words = len(right_words)
            lower = sum(1 for _, w in right_words if w.text[:1].islower())
            if (n_words >= 5 and lower >= n_words // 2) or (n_words == 1 and joined_r.islower()):
                right_words = []   # instruction text ("If you have a P.O. box, see…") or a stray label word
        if right_words and "right" in spec.directions:
            wis = [wi for wi, _ in right_words]
            s0, _ = line.word_span(wis[0])
            _, e0 = line.word_span(wis[-1])
            txt = line.text[s0:e0]
            if not _is_amount_token(txt):
                out.append(Finding.create(file_id, etype_default, txt, 0.85, "tax:label:" + spec.value.lower(), page=pt.page,
                                          boxes=line.span_to_boxes(s0, e0), reason=f"right of label '{line.text[s:e].strip()}'"))
        if "below" not in spec.directions:
            return out
        # lines below
        current_type = etype_default
        n_values = 0
        for lj in range(li + 1, len(pt.lines)):
            other = pt.lines[lj]
            if not other.box:
                continue
            if container is not None:
                # fields on one row share a line: keep only the words inside this label's box
                idx = [wi for wi, wd in enumerate(other.words) if self._in_box(wd.box, container)]
                if not idx:
                    if other.box.y0 > container.y1 + 2:
                        break
                    continue
            else:
                gap = other.box.y0 - lbox.y1
                if gap > spec.max_dist:
                    break
                starts_below = other.box.y0 > lbox.y0 + 0.5 * lbox.height
                if any(wd.source == "widget" and _encloses(wd.box, lbox) for wd in other.words):
                    starts_below = True   # form field whose box contains its own label
                if not starts_below:
                    continue
                col_x0, col_x1 = lbox.x0 - 10, lbox.x0 + max(lbox.width, 200)
                idx = [wi for wi, wd in enumerate(other.words) if wd.box.x0 < col_x1 and wd.box.x1 > col_x0]
                if not idx:
                    continue
            if spec.value in ("NAME", "NAME_BLOCK", "NAME_ADDRESS_BLOCK"):
                # a name field never holds a 7+ digit number: cut before the SSN/ID column that shares the row
                cut = next((k for k, wi in enumerate(idx) if sum(ch.isdigit() for ch in other.words[wi].text) >= 7), None)
                if cut == 0:
                    continue
                if cut is not None:
                    idx = idx[:cut]
            s0, _ = other.word_span(idx[0])
            _, e0 = other.word_span(idx[-1])
            txt = _norm_line(other.text[s0:e0])
            if lj in label_lines or _is_label_line(txt):
                # a nested label switches the type of the following lines (box e name → box f address)
                if re.search(r"address|zip|city|street", txt, re.I):
                    current_type = EntityType.ADDRESS
                elif re.search(r"name", txt, re.I):
                    current_type = EntityType.PERSON
                if container is None:
                    break
                continue
            if not txt.strip() or _is_amount_token(txt.strip()) or re.fullmatch(r"[a-f]|\d{1,2}[a-d]?", txt.strip()):
                continue   # empty, money, or a lone box code the OCR split off its label
            etype = current_type
            n_values += 1
            if spec.value == "NAME_ADDRESS_BLOCK":
                if n_values == 1 and not re.search(r"\d", txt):
                    label_txt = line.text[s:e]
                    org_label = re.search(r"employer|payer|lender|partnership|corporation|filer|issuer|trustee|insurer|provider", label_txt, re.I)
                    etype = EntityType.ORG if org_label or re.search(r"\b(inc|llc|corp|co\.|ltd|company|bank|group|partners)\b", txt, re.I) else EntityType.PERSON
                else:
                    etype = EntityType.ADDRESS
            elif etype == EntityType.PERSON and re.search(r"\d{2,}", txt) and re.search(r"\b(st|street|ave|rd|road|dr|ln|blvd|suite|apt|box)\b", txt, re.I):
                etype = EntityType.ADDRESS
            if spec.value in ("NAME", "NAME_BLOCK") and etype == EntityType.PERSON and re.search(r"\b(inc|llc|corp|co\.|ltd|company)\b", txt, re.I):
                etype = EntityType.ORG
            out.append(Finding.create(file_id, etype, other.text[s0:e0], 0.9, "tax:label:" + spec.value.lower(), page=pt.page,
                                      boxes=other.span_to_boxes(s0, e0), reason=f"under label '{line.text[s:e].strip()}'"))
        return out


def drawings_as_boxes(page, pno: int) -> list[Box]:
    """Rectangles from vector drawings (box borders) in display space."""
    import pymupdf

    out: list[Box] = []
    try:
        for d in page.get_drawings():
            r = d.get("rect")
            if r is None:
                continue
            r = pymupdf.Rect(r) * page.rotation_matrix
            r.normalize()
            if r.width < 15 or r.height < 8 or r.width * r.height > 0.5 * page.rect.width * page.rect.height:
                continue
            out.append(Box(page=pno, x0=r.x0, y0=r.y0, x1=r.x1, y1=r.y1))
    except Exception:
        pass
    return out
