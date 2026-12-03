"""GLiNER2-PII named-entity detector (local, Apache-2.0 model). Lazy singleton, chunked inference."""

from __future__ import annotations

import os
import re
import threading

from .. import config
from ..models import EntityType
from .base import DetectContext, RawMatch

# label text given to the model -> our entity type. GLiNER2 is label-conditioned (zero-shot), so plain-English
# labels work with any checkpoint; the PII fine-tune simply scores them better.
LABEL_MAP: dict[str, EntityType] = {
    "person name": EntityType.PERSON,
    "organization name": EntityType.ORG,
    "street address": EntityType.ADDRESS,
    "city or postal code": EntityType.ADDRESS,
    "email address": EntityType.EMAIL,
    "phone number": EntityType.PHONE,
    "social security number": EntityType.SSN,
    "tax identification number": EntityType.TAX_ID,
    "bank account number": EntityType.ACCOUNT,
    "bank routing number": EntityType.ROUTING,
    "credit card number": EntityType.CARD,
    "date of birth": EntityType.DOB,
    "passport number": EntityType.ID_NUMBER,
    "driver license number": EntityType.ID_NUMBER,
    "medical record number": EntityType.ID_NUMBER,
    "username": EntityType.CREDENTIAL,
    "password": EntityType.CREDENTIAL,
    "ip address": EntityType.IP,
}

# scores the model gives are not calibrated per label; these thresholds bias toward recall for identifiers
THRESHOLDS: dict[EntityType, float] = {
    EntityType.PERSON: 0.40, EntityType.ORG: 0.55, EntityType.ADDRESS: 0.45, EntityType.EMAIL: 0.5,
    EntityType.PHONE: 0.5, EntityType.SSN: 0.35, EntityType.TAX_ID: 0.4, EntityType.ACCOUNT: 0.45,
    EntityType.ROUTING: 0.45, EntityType.CARD: 0.45, EntityType.DOB: 0.45, EntityType.ID_NUMBER: 0.5,
    EntityType.CREDENTIAL: 0.6, EntityType.IP: 0.6,
}

CHUNK_CHARS = 1800
OVERLAP_CHARS = 250

_LABEL_WORDS = re.compile(r"\b(wages|tips|withheld|tax|income|number|address|name|code|statement|form|box|total|amount|"
                          r"employer|employee|payer|recipient|identification|social security|department|service)\b", re.I)
_MIN_DIGITS = {EntityType.SSN: 7, EntityType.TAX_ID: 7, EntityType.ROUTING: 9, EntityType.ACCOUNT: 4, EntityType.CARD: 12,
               EntityType.PHONE: 7, EntityType.IP: 4}


def _plausible(etype: EntityType, val: str) -> bool:
    """Sanity rules on model output (the model is label-conditioned and will happily tag a lone '1' as an SSN)."""
    digits = sum(ch.isdigit() for ch in val)
    if etype in _MIN_DIGITS:
        letters = sum(ch.isalpha() for ch in val)
        return digits >= _MIN_DIGITS[etype] and letters <= 2 and not re.fullmatch(r"[\d,]+\.\d{2}", val.strip("$ "))
    if etype in (EntityType.PERSON, EntityType.ORG):
        if not re.search(r"[A-Za-z]{2}", val) or len(val) < 3:
            return False
        if _LABEL_WORDS.search(val) and etype == EntityType.ORG:
            return False
        return not (etype == EntityType.PERSON and digits > 0)
    if etype == EntityType.CREDENTIAL:
        return len(val) >= 6 and bool(re.search(r"[\d_@#$%^&*!-]", val)) and not val.isalpha()
    if etype == EntityType.ADDRESS:
        return len(val) >= 3
    return True


class GlinerDetector:
    name = "gliner"

    def __init__(self, model_id: str = config.GLINER_MODEL, device: str | None = None) -> None:
        self.model_id = model_id
        self.device = device or os.environ.get("REDACTYOURDOCS_DEVICE", "cpu")
        self._model = None
        self._lock = threading.Lock()
        self.error: str | None = None

    # ------------------------------------------------------------------ loading
    def load(self) -> bool:
        with self._lock:
            if self._model is not None:
                return True
            if self.error:
                return False
            os.environ.setdefault("HF_HOME", str(config.HF_CACHE))
            os.environ.setdefault("HF_HUB_OFFLINE", "1")
            os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
            try:
                import torch
                from gliner2 import GLiNER2
                from huggingface_hub import snapshot_download

                torch.set_num_threads(max(1, min(8, os.cpu_count() or 4)))
                # resolve the local snapshot (downloaded by setup_models) and load from the directory: no network
                revision = config.GLINER_REVISION if self.model_id == config.GLINER_MODEL else None
                local = snapshot_download(self.model_id, revision=revision, cache_dir=str(config.HF_CACHE),
                                          local_files_only=True)
                model = GLiNER2.from_pretrained(local)
                if self.device == "mps":
                    try:
                        model = model.to("mps")
                    except Exception:
                        pass
                self._model = model
                return True
            except Exception as exc:  # noqa: BLE001
                self.error = f"GLiNER unavailable: {exc}"
                return False

    @property
    def loaded(self) -> bool:
        return self._model is not None

    # ------------------------------------------------------------------ inference
    def _chunks(self, text: str):
        n = len(text)
        if n <= CHUNK_CHARS:
            yield 0, text
            return
        start = 0
        while start < n:
            end = min(n, start + CHUNK_CHARS)
            if end < n:
                cut = text.rfind("\n", start + CHUNK_CHARS // 2, end)
                if cut == -1:
                    cut = text.rfind(" ", start + CHUNK_CHARS // 2, end)
                if cut != -1:
                    end = cut + 1
            yield start, text[start:end]
            if end >= n:
                break
            start = max(start + 1, end - OVERLAP_CHARS)

    def _extract(self, chunk: str) -> list[tuple[str, int, int, str, float]]:
        """(label, start, end, text, score) from one chunk, tolerant to gliner2 output formats."""
        model = self._model
        labels = list(LABEL_MAP)
        res = model.extract_entities(chunk, labels, threshold=0.3, include_spans=True, include_confidence=True,
                                     format_results=True)
        ents = res.get("entities", res) if isinstance(res, dict) else res
        out = []
        if isinstance(ents, dict):
            for label, items in ents.items():
                for it in items or []:
                    rec = self._norm_item(it, chunk)
                    if rec:
                        out.append((label, *rec))
        elif isinstance(ents, list):
            for it in ents:
                if isinstance(it, dict):
                    label = it.get("label") or it.get("type") or it.get("entity")
                    rec = self._norm_item(it, chunk)
                    if label and rec:
                        out.append((label, *rec))
        return out

    @staticmethod
    def _norm_item(it, chunk: str):
        if isinstance(it, dict):
            txt = it.get("text") or it.get("span") or ""
            s = it.get("start", it.get("start_idx"))
            e = it.get("end", it.get("end_idx"))
            score = it.get("confidence", it.get("score", it.get("prob", 0.5)))
            if s is None or e is None:
                if not txt:
                    return None
                i = chunk.find(txt)
                if i < 0:
                    return None
                s, e = i, i + len(txt)
            return int(s), int(e), txt or chunk[int(s):int(e)], float(score)
        if isinstance(it, str):
            i = chunk.find(it)
            return (i, i + len(it), it, 0.5) if i >= 0 else None
        if isinstance(it, (list, tuple)) and len(it) >= 3:
            try:
                s, e = int(it[0]), int(it[1])
                score = float(it[-1]) if isinstance(it[-1], (int, float)) else 0.5
                return s, e, chunk[s:e], score
            except Exception:
                return None
        return None

    def detect(self, text: str, ctx: DetectContext) -> list[RawMatch]:
        if not self.load():
            return []
        out: list[RawMatch] = []
        seen: set[tuple[int, int, str]] = set()
        with self._lock:
            for offset, chunk in self._chunks(text):
                for label, s, e, txt, score in self._extract(chunk):
                    etype = LABEL_MAP.get(label)
                    if etype is None:
                        continue
                    if score < THRESHOLDS.get(etype, 0.5):
                        continue
                    gs, ge = offset + s, offset + e
                    # trim whitespace/punctuation the model sometimes includes
                    while gs < ge and text[gs].isspace():
                        gs += 1
                    while ge > gs and (text[ge - 1].isspace() or text[ge - 1] in ",;:"):
                        ge -= 1
                    if ge <= gs:
                        continue
                    val = text[gs:ge]
                    if "\n" in val:
                        if etype in _MIN_DIGITS:
                            ge = gs + val.index("\n")          # identifiers live on one line
                        else:
                            lines = val.split("\n")
                            while len(lines) > 1 and len(lines[-1].strip()) <= 2:
                                lines.pop()                    # drop a stray box code / label letter
                            ge = gs + len("\n".join(lines))
                        while ge > gs and text[ge - 1].isspace():
                            ge -= 1
                        val = text[gs:ge]
                        if ge <= gs:
                            continue
                    if not _plausible(etype, val):
                        continue
                    key = (gs, ge, etype.value)
                    if key in seen:
                        continue
                    seen.add(key)
                    if etype not in (EntityType.PERSON, EntityType.ORG, EntityType.ADDRESS) and ctx.overlaps_excluded(gs, ge):
                        continue
                    out.append(RawMatch(gs, ge, etype, round(min(0.95, 0.5 + score / 2), 3), "gliner", val, f"ML: {label} ({score:.2f})"))
        out.sort(key=lambda r: (r.start, -r.end))
        return out


_singleton: GlinerDetector | None = None
_singleton_lock = threading.Lock()


def get_ner(model_id: str | None = None) -> GlinerDetector:
    global _singleton
    with _singleton_lock:
        if _singleton is None:
            _singleton = GlinerDetector(model_id or config.GLINER_MODEL)
        return _singleton
