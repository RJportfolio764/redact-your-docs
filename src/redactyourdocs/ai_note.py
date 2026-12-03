"""The note for the AI (PASTE-INTO-YOUR-AI.md) that "Copy text for AI" puts in front of a redacted document.

The file has a short explanation for people, a line with only ``---``, then the note itself; only the part below the
line is meant for the AI. It is read from disk on every request, so an edited note is used without a rebuild.

Where it lives: next to ``ui/`` in the source checkout, and next to ``ui/dist`` in the Mac app's engine folder
(``Contents/Resources/engine``; packaging/mac/build_app.sh copies it there). ``config.UI_DIST`` points at that
``ui/dist`` in both cases, so the note is looked up two folders above it first, then in the checkout.
"""

from __future__ import annotations

from pathlib import Path

from . import config

FILE_NAME = "PASTE-INTO-YOUR-AI.md"


def candidates() -> list[Path]:
    return [config.UI_DIST.parent.parent / FILE_NAME, Path(__file__).resolve().parent.parent.parent / FILE_NAME]


def note_from_markdown(text: str) -> str:
    """The part of the file below its first line that is exactly ``---`` (the whole text if there is none)."""
    lines = text.replace("\r\n", "\n").split("\n")
    for i, line in enumerate(lines):
        if line.strip() == "---":
            return "\n".join(lines[i + 1:]).strip()
    return text.strip()


def load() -> str | None:
    """The note for the AI, or None when the file cannot be found or read."""
    for path in candidates():
        try:
            note = note_from_markdown(path.read_text(encoding="utf-8"))
        except OSError:
            continue
        if note:
            return note
    return None


def with_note(document: str, note: str | None) -> str:
    """What "Copy text for AI" puts on the clipboard: the note, a blank line, then the document."""
    if not note:
        return document
    return note.rstrip() + "\n\n" + document
