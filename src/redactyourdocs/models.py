"""Shared data model: findings, boxes, plans and job options (pydantic v2)."""

from __future__ import annotations

import hashlib
import re
from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field


class EntityType(str, Enum):
    PERSON = "PERSON"
    ORG = "ORG"
    ADDRESS = "ADDRESS"
    EMAIL = "EMAIL"
    PHONE = "PHONE"
    SSN = "SSN"
    EIN = "EIN"
    ITIN = "ITIN"
    PTIN = "PTIN"
    TAX_ID = "TAX_ID"
    ROUTING = "ROUTING"
    ACCOUNT = "ACCOUNT"
    CARD = "CARD"
    IBAN = "IBAN"
    DATE = "DATE"
    DOB = "DOB"
    ID_NUMBER = "ID_NUMBER"
    CREDENTIAL = "CREDENTIAL"
    IP = "IP"
    MAC = "MAC"
    URL = "URL"
    FACE = "FACE"
    CUSTOM = "CUSTOM"


class Category(str, Enum):
    names = "names"
    emails = "emails"
    phones = "phones"
    ids = "ids"
    addresses = "addresses"
    dates = "dates"
    financial = "financial"
    credentials = "credentials"
    network = "network"
    faces = "faces"
    custom = "custom"


TYPE_TO_CATEGORY: dict[EntityType, Category] = {
    EntityType.PERSON: Category.names,
    EntityType.ORG: Category.names,
    EntityType.ADDRESS: Category.addresses,
    EntityType.EMAIL: Category.emails,
    EntityType.PHONE: Category.phones,
    EntityType.SSN: Category.ids,
    EntityType.EIN: Category.ids,
    EntityType.ITIN: Category.ids,
    EntityType.PTIN: Category.ids,
    EntityType.TAX_ID: Category.ids,
    EntityType.ID_NUMBER: Category.ids,
    EntityType.ROUTING: Category.financial,
    EntityType.ACCOUNT: Category.financial,
    EntityType.CARD: Category.financial,
    EntityType.IBAN: Category.financial,
    EntityType.DATE: Category.dates,
    EntityType.DOB: Category.dates,
    EntityType.CREDENTIAL: Category.credentials,
    EntityType.IP: Category.network,
    EntityType.MAC: Category.network,
    EntityType.URL: Category.network,
    EntityType.FACE: Category.faces,
    EntityType.CUSTOM: Category.custom,
}

NUMERIC_TYPES = {
    EntityType.SSN, EntityType.EIN, EntityType.ITIN, EntityType.PTIN, EntityType.TAX_ID,
    EntityType.ROUTING, EntityType.ACCOUNT, EntityType.CARD, EntityType.IBAN, EntityType.ID_NUMBER,
    EntityType.PHONE,
}

# Higher wins when two findings overlap.
SPECIFICITY: dict[str, int] = {
    "tax:label": 10,
    "deny": 10,
    "manual": 10,
    "custom": 9,
    "checksum": 8,
    "structural": 7,
    "numeric": 5,
    "gliner": 4,
    "llm": 4,
    "propagate": 3,
    "date": 2,
}


def digits_only(s: str) -> str:
    return re.sub(r"\D", "", s)


def norm_text(s: str) -> str:
    """Normalization used for ids, pseudonym keys and verification: casefold, collapse whitespace, strip punctuation edges."""
    s = re.sub(r"\s+", " ", s).strip().casefold()
    return s.strip(" .,;:'\"()[]")


class Box(BaseModel):
    page: int = 0
    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def width(self) -> float:
        return self.x1 - self.x0

    @property
    def height(self) -> float:
        return self.y1 - self.y0

    @property
    def area(self) -> float:
        return max(0.0, self.width) * max(0.0, self.height)

    def union(self, other: "Box") -> "Box":
        return Box(page=self.page, x0=min(self.x0, other.x0), y0=min(self.y0, other.y0),
                   x1=max(self.x1, other.x1), y1=max(self.y1, other.y1))

    def iou(self, other: "Box") -> float:
        if self.page != other.page:
            return 0.0
        ix0, iy0 = max(self.x0, other.x0), max(self.y0, other.y0)
        ix1, iy1 = min(self.x1, other.x1), min(self.y1, other.y1)
        inter = max(0.0, ix1 - ix0) * max(0.0, iy1 - iy0)
        if inter <= 0:
            return 0.0
        return inter / (self.area + other.area - inter)

    def intersects(self, other: "Box") -> bool:
        return self.page == other.page and self.x0 < other.x1 and other.x0 < self.x1 and self.y0 < other.y1 and other.y0 < self.y1

    def padded(self, dx: float, dy: float) -> "Box":
        return Box(page=self.page, x0=self.x0 - dx, y0=self.y0 - dy, x1=self.x1 + dx, y1=self.y1 + dy)


class Finding(BaseModel):
    id: str
    type: EntityType
    category: Category
    text: str
    score: float
    sources: list[str] = Field(default_factory=list)
    page: int | None = None
    boxes: list[Box] = Field(default_factory=list)
    span: tuple[int, int] | None = None
    location: str | None = None
    enabled: bool = True
    reasons: list[str] = Field(default_factory=list)

    @staticmethod
    def make_id(file_id: str, etype: EntityType, text: str, page: int | None, boxes: list[Box], span: tuple[int, int] | None,
                location: str | None) -> str:
        key = norm_text(text)
        if etype in NUMERIC_TYPES:
            key = digits_only(text) or key
        geo = ";".join(f"{b.page}:{round(b.x0)}:{round(b.y0)}:{round(b.x1)}:{round(b.y1)}" for b in boxes)
        raw = f"{file_id}|{etype.value}|{key}|{page}|{geo}|{span}|{location}"
        return hashlib.sha1(raw.encode()).hexdigest()[:16]

    @classmethod
    def create(cls, file_id: str, etype: EntityType, text: str, score: float, source: str, *, page: int | None = None,
               boxes: list[Box] | None = None, span: tuple[int, int] | None = None, location: str | None = None,
               reason: str = "", category: "Category | None" = None) -> "Finding":
        boxes = boxes or []
        return cls(
            id=cls.make_id(file_id, etype, text, page, boxes, span, location),
            type=etype,
            category=category or TYPE_TO_CATEGORY[etype],
            text=text,
            score=round(min(1.0, max(0.0, score)), 3),
            sources=[source],
            page=page,
            boxes=boxes,
            span=span,
            location=location,
            reasons=[reason] if reason else [],
        )

    def specificity(self) -> int:
        best = 0
        for s in self.sources:
            for prefix, rank in SPECIFICITY.items():
                if s.startswith(prefix):
                    best = max(best, rank)
        return best

    def normalized(self) -> str:
        if self.type in NUMERIC_TYPES:
            return digits_only(self.text) or norm_text(self.text)
        return norm_text(self.text)


class PageInfo(BaseModel):
    index: int
    width_pt: float
    height_pt: float
    is_scanned: bool = False
    ocr_engine: str | None = None
    preview_url: str | None = None


FileKind = Literal["pdf", "image", "text", "csv", "json", "docx", "xlsx", "pptx"]


class FilePlan(BaseModel):
    file_id: str
    name: str
    kind: FileKind
    pages: list[PageInfo] = Field(default_factory=list)
    findings: list[Finding] = Field(default_factory=list)
    is_tax_form: bool = False
    tax_form_kinds: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    status: str = "analyzed"           # analyzed | applied | verified | needs_review | failed
    output_name: str | None = None
    verify: "VerifyResult | None" = None
    text_preview: str | None = None    # text formats: the extracted text shown in Review
    text_withheld: str | None = None   # why "Copy text for AI" is not offered (its text failed the leak check)


class JobOptions(BaseModel):
    categories: list[Category] = Field(default_factory=lambda: list(Category))
    profile: Literal["auto", "tax", "general"] = "auto"
    replacement_style: Literal["pseudonym", "label", "black", "fake", "mask"] = "pseudonym"
    allow_terms: list[str] = Field(default_factory=list)
    deny_terms: list[str] = Field(default_factory=list)
    propagate: bool = True
    faces: bool = True
    use_ml: bool = True
    use_llm: bool = False          # opt-in "deep scan" via a local Ollama model
    image_format: Literal["same", "png", "jpeg"] = "same"
    flatten_pdf: bool = False
    remove_hidden_text: bool = True
    export_markdown: bool = True
    ocr_languages: list[str] = Field(default_factory=lambda: ["en-US"])


class VerifyResult(BaseModel):
    ok: bool
    status: Literal["verified", "needs_review", "failed"]
    checks: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    leftovers: list[Finding] = Field(default_factory=list)


class Plan(BaseModel):
    job_id: str
    status: str
    files: list[FilePlan] = Field(default_factory=list)
    options: JobOptions = Field(default_factory=JobOptions)
    pseudonyms: dict[str, str] = Field(default_factory=dict)   # token or fake value -> original (shown in UI only)
    progress: dict = Field(default_factory=dict)
    error: str | None = None


FilePlan.model_rebuild()
