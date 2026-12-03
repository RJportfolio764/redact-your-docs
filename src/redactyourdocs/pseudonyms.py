"""Consistent per-job replacements and the local map that restores them.

Styles: ``pseudonym`` ([PERSON_1], [SSN_1]), ``label`` ([PERSON]), ``black`` (█), ``fake`` (invented values that look
real, see fake_values.py) and ``mask`` (last four characters kept: ***-**-6789). Pseudonyms and fakes are stored in the
map as replacement → original so Restore can put the real values back; masks are not restorable.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import time
from pathlib import Path

from . import fake_values
from .config import MAPS_DIR
from .models import EntityType, Finding, NUMERIC_TYPES, digits_only, norm_text

TOKEN_NAMES: dict[EntityType, str] = {
    EntityType.PERSON: "PERSON",
    EntityType.ORG: "ORG",
    EntityType.ADDRESS: "ADDRESS",
    EntityType.EMAIL: "EMAIL",
    EntityType.PHONE: "PHONE",
    EntityType.SSN: "SSN",
    EntityType.EIN: "EIN",
    EntityType.ITIN: "ITIN",
    EntityType.PTIN: "PTIN",
    EntityType.TAX_ID: "TAX_ID",
    EntityType.ROUTING: "ROUTING",
    EntityType.ACCOUNT: "ACCOUNT",
    EntityType.CARD: "CARD",
    EntityType.IBAN: "IBAN",
    EntityType.DATE: "DATE",
    EntityType.DOB: "DOB",
    EntityType.ID_NUMBER: "ID",
    EntityType.CREDENTIAL: "SECRET",
    EntityType.IP: "IP",
    EntityType.MAC: "MAC",
    EntityType.URL: "URL",
    EntityType.FACE: "FACE",
    EntityType.CUSTOM: "REDACTED",
}

STYLES = ("pseudonym", "label", "black", "fake", "mask")
TOKEN_RE = re.compile(r"\[(?:[A-Z_]+)_\d+\]")
_MAX_FAKE_ATTEMPTS = 25


def label_for(etype: EntityType, finding: Finding | None = None) -> str:
    return f"[{token_name(etype, finding)}]"


def token_name(etype: EntityType, finding: Finding | None = None) -> str:
    """Token family: the type name, or the custom pattern's own name for custom-pattern hits (CASE_NUMBER)."""
    if etype == EntityType.CUSTOM and finding is not None:
        for s in finding.sources:
            if s.startswith("custom:"):
                name = re.sub(r"[^A-Za-z0-9]+", "_", s[len("custom:"):]).strip("_").upper()
                if name:
                    return name[:30]
    return TOKEN_NAMES[etype]


def pseudonym_key(etype: EntityType, text: str) -> str:
    if etype in NUMERIC_TYPES:
        key = digits_only(text) or norm_text(text)
    else:
        key = norm_text(text)
    return f"{etype.value}|{key}"


def mask_value(etype: EntityType, text: str) -> str | None:
    """Partial mask for numeric types: every letter/digit but the last four becomes '*', punctuation stays.
    None when there is nothing to hide (fewer than five letters/digits) — the caller falls back to a label."""
    if etype not in NUMERIC_TYPES:
        return None
    alnum = [i for i, ch in enumerate(text) if ch.isalnum()]
    if len(alnum) < 5:
        return None
    keep = set(alnum[-4:])
    return "".join(ch if (not ch.isalnum() or i in keep) else "*" for i, ch in enumerate(text))


class PseudonymMap:
    def __init__(self, map_id: str | None = None, name: str = "", seed: str | None = None) -> None:
        self.map_id = map_id or secrets.token_hex(8)
        self.name = name
        self.seed = seed or secrets.token_hex(16)
        self.created = time.time()
        self.tokens: dict[str, str] = {}      # key -> token
        self.originals: dict[str, str] = {}   # token or fake -> first surface form seen (the restore table)
        self.counters: dict[str, int] = {}
        self.fakes: dict[str, str] = {}       # key -> fake value
        self.fake_meta: dict[str, dict] = {}  # fake value -> {"type", "generated"}
        self.masks: set[str] = set()          # masked strings emitted (so the verifier does not flag them)
        self._reserved: set[str] = set()      # every original value known for this job (collision avoidance)

    # ------------------------------------------------------------------ originals
    def reserve(self, texts) -> None:
        """Tell the map about every value that will be redacted so no fake can collide with any of them."""
        for t in texts:
            t = (t.text if isinstance(t, Finding) else t).strip()
            if t:
                self._reserved.add(t)

    def _known_originals(self) -> set[str]:
        return self._reserved | {v.strip() for v in self.originals.values()}

    # ------------------------------------------------------------------ styles
    def token(self, etype: EntityType, text: str, finding: Finding | None = None) -> str:
        key = pseudonym_key(etype, text)
        tok = self.tokens.get(key)
        if tok is None:
            name = token_name(etype, finding)
            self.counters[name] = self.counters.get(name, 0) + 1
            tok = f"[{name}_{self.counters[name]}]"
            self.tokens[key] = tok
            self.originals[tok] = text.strip()
        return tok

    def _collides(self, etype: EntityType, cand: str) -> bool:
        c = cand.strip()
        if not c or c in self.originals or c in self.fake_meta:
            return True
        cn = norm_text(c)
        cd = digits_only(c)
        for o in self._known_originals():
            if norm_text(o) == cn:
                return True
            od = digits_only(o)
            if len(od) >= 6 and len(cd) >= 6 and od in cd:
                return True
            on = norm_text(o)
            if etype not in NUMERIC_TYPES and len(on) >= 4 and re.search(r"(?<!\w)" + re.escape(on) + r"(?!\w)", cn):
                return True
        return False

    def _surname_hint(self, text: str) -> str | None:
        """A one-word PERSON that is the surname of an already-faked full name gets that fake's surname."""
        parts = [p for p in re.split(r"[\s,]+", text.strip()) if p.strip(".")]
        if len(parts) != 1:
            return None
        word = parts[0].casefold()
        for key, fake in self.fakes.items():
            if not key.startswith("PERSON|"):
                continue
            orig = self.originals.get(fake, "")
            oparts = [p for p in re.split(r"[\s,]+", orig) if p.strip(".")]
            if len(oparts) >= 2 and oparts[-1].strip(".,").casefold() == word:
                fparts = [p for p in re.split(r"[\s,]+", fake) if p.strip(".")]
                return fparts[0].rstrip(",") if "," in fake else fparts[-1]
        return None

    def _reshaped(self, etype: EntityType, text: str, canonical: str) -> str:
        """The same fake digits laid over this surface form (536-22-1234 and 536221234 share one fake)."""
        t = text.strip()
        if etype not in NUMERIC_TYPES or self.originals.get(canonical) == t or any(ch.isalpha() for ch in t):
            return canonical          # same surface form, or letters that must not be copied over (IBAN bank code)
        cd, td = digits_only(canonical), digits_only(t)
        if not td or len(td) != len(cd):
            return canonical
        form = fake_values.refill(t, cd, fake_values.rng_for(self.seed, canonical))
        if form != canonical and form not in self.originals:
            self.originals[form] = text.strip()
            self.fake_meta[form] = dict(self.fake_meta.get(canonical, {"type": etype.value, "generated": True}))
        return form

    def fake(self, etype: EntityType, text: str, finding: Finding | None = None) -> str:
        key = pseudonym_key(etype, text)
        val = self.fakes.get(key)
        if val is not None:
            return self._reshaped(etype, text, val)
        hint = self._surname_hint(text) if etype == EntityType.PERSON else None
        for attempt in range(_MAX_FAKE_ATTEMPTS):
            cand = fake_values.generate(etype, text, seed=self.seed, key=key, attempt=attempt, surname_hint=hint)
            if cand is None:
                return self.token(etype, text, finding)      # secrets, faces, custom terms: no realistic fake
            if attempt > 0:
                hint = None
            if not self._collides(etype, cand):
                break
        else:
            return self.token(etype, text, finding)
        self.fakes[key] = cand
        self.originals[cand] = text.strip()
        self.fake_meta[cand] = {"type": etype.value, "generated": True,
                                "reserved_range": etype not in fake_values.UNRESERVED_TYPES}
        return cand

    def mask(self, etype: EntityType, text: str, finding: Finding | None = None) -> str:
        val = mask_value(etype, text)
        if val is None or val.strip() == text.strip():
            return label_for(etype, finding)
        self.masks.add(val)
        return val

    def replacement(self, finding: Finding, style: str) -> str:
        if style == "pseudonym":
            return self.token(finding.type, finding.text, finding)
        if style == "label":
            return label_for(finding.type, finding)
        if style == "fake":
            return self.fake(finding.type, finding.text, finding)
        if style == "mask":
            return self.mask(finding.type, finding.text, finding)
        return "█" * max(1, min(len(finding.text), 40))

    def replacement_values(self) -> set[str]:
        """Strings this map wrote into outputs that are not bracket tokens (fakes and masks)."""
        return set(self.fake_meta) | set(self.masks)

    def restore(self, text: str) -> str:
        for tok in sorted(self.originals, key=len, reverse=True):
            text = text.replace(tok, self.originals[tok])
        return text

    # persistence (local only, never shipped with outputs)
    def to_dict(self) -> dict:
        return {"map_id": self.map_id, "name": self.name, "created": self.created, "seed": self.seed,
                "tokens": self.tokens, "originals": self.originals, "counters": self.counters,
                "fakes": self.fakes, "fake_meta": self.fake_meta, "masks": sorted(self.masks)}

    @classmethod
    def from_dict(cls, d: dict) -> "PseudonymMap":
        m = cls(d["map_id"], d.get("name", ""), seed=d.get("seed"))
        m.created = d.get("created", time.time())
        m.tokens = dict(d.get("tokens", {}))
        m.originals = dict(d.get("originals", {}))
        m.counters = dict(d.get("counters", {}))
        m.fakes = dict(d.get("fakes", {}))
        m.fake_meta = dict(d.get("fake_meta", {}))
        m.masks = set(d.get("masks", []))
        return m

    def save(self, directory: Path = MAPS_DIR) -> Path:
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{self.map_id}.json"
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(self.to_dict(), fh, ensure_ascii=False, indent=1)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        return path

    @classmethod
    def load(cls, map_id: str, directory: Path = MAPS_DIR) -> "PseudonymMap":
        if not re.fullmatch(r"[0-9a-f]{16}", map_id):
            raise FileNotFoundError(map_id)
        with open(directory / f"{map_id}.json", encoding="utf-8") as fh:
            return cls.from_dict(json.load(fh))

    @staticmethod
    def list_maps(directory: Path = MAPS_DIR) -> list[dict]:
        out = []
        if not directory.exists():
            return out
        for p in sorted(directory.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
            try:
                with open(p, encoding="utf-8") as fh:
                    d = json.load(fh)
                out.append({"map_id": d["map_id"], "name": d.get("name", ""), "created": d.get("created"),
                            "count": len(d.get("originals", {})), "fakes": len(d.get("fakes", {}))})
            except Exception:
                continue
        return out

    @staticmethod
    def delete(map_id: str, directory: Path = MAPS_DIR) -> bool:
        if not re.fullmatch(r"[0-9a-f]{16}", map_id):
            return False
        p = directory / f"{map_id}.json"
        if p.exists():
            p.unlink()
            return True
        return False
