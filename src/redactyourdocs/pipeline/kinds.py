"""File-kind sniffing by extension and magic bytes."""

from __future__ import annotations

from pathlib import Path

from ..models import FileKind
from ..redact.image import IMAGE_EXTS
from .office_flow import OFFICE_EXTS
from .text_flow import TEXT_EXTS

SUPPORTED_EXTS = {".pdf"} | IMAGE_EXTS | set(OFFICE_EXTS) | set(TEXT_EXTS)


def sniff_kind(path: Path) -> FileKind | None:
    ext = path.suffix.lower()
    head = b""
    try:
        with open(path, "rb") as fh:
            head = fh.read(16)
    except OSError:
        return None
    if head.startswith(b"%PDF") or ext == ".pdf":
        return "pdf"
    if ext in OFFICE_EXTS and head.startswith(b"PK"):
        return OFFICE_EXTS[ext]  # type: ignore[return-value]
    if ext in IMAGE_EXTS:
        return "image"
    if ext in TEXT_EXTS:
        return TEXT_EXTS[ext]  # type: ignore[return-value]
    if head.startswith(b"\x89PNG") or head[:3] == b"\xff\xd8\xff" or head[:4] == b"RIFF":
        return "image"
    return None
