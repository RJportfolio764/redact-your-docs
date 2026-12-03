"""Named JobOptions presets, stored locally in ~/Library/Application Support/Redact Your Docs/presets.json (mode 600)."""

from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path

from . import config
from .models import Category, JobOptions

MAX_NAME = 60
_lock = threading.Lock()

BUILTIN_PRESETS: dict[str, JobOptions] = {
    "Tax return for AI": JobOptions(categories=list(Category), profile="tax", replacement_style="pseudonym",
                                    propagate=True, faces=True, use_ml=True, export_markdown=True),
}

# Old names of built-in presets, so scripts that still pass `--preset "Tax return for LLM"` keep working.
# Not listed anywhere; only resolved by get_preset() and reserved against save/delete.
BUILTIN_ALIASES: dict[str, str] = {
    "Tax return for LLM": "Tax return for AI",
}


def _builtin_name(name: str) -> str | None:
    """The canonical built-in preset name for `name` (case-insensitive, old names included), or None."""
    key = (name or "").strip().casefold()
    for n in BUILTIN_PRESETS:
        if n.casefold() == key:
            return n
    for old, new in BUILTIN_ALIASES.items():
        if old.casefold() == key:
            return new
    return None


def _path() -> Path:
    return config.PRESETS_FILE


def valid_name(name: str) -> str:
    n = re.sub(r"\s+", " ", (name or "")).strip()
    if not n or len(n) > MAX_NAME:
        raise ValueError(f"preset name must be 1-{MAX_NAME} characters")
    return n


def _read(path: Path) -> dict[str, dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, json.JSONDecodeError):
        return {}
    presets = data.get("presets") if isinstance(data, dict) else None
    return dict(presets) if isinstance(presets, dict) else {}


def _write(path: Path, presets: dict[str, dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"version": 1, "presets": presets}, indent=1, ensure_ascii=False), encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def list_presets(path: Path | None = None) -> list[dict]:
    out = [{"name": n, "options": o.model_dump(), "builtin": True} for n, o in BUILTIN_PRESETS.items()]
    with _lock:
        saved = _read(path or _path())
    for name, raw in sorted(saved.items(), key=lambda kv: kv[0].casefold()):
        try:
            opts = JobOptions.model_validate(raw)
        except Exception:  # noqa: BLE001 - a hand-edited broken entry must not hide the others
            continue
        out.append({"name": name, "options": opts.model_dump(), "builtin": False})
    return out


def get_preset(name: str, path: Path | None = None) -> JobOptions | None:
    builtin = _builtin_name(name)
    if builtin is not None:
        return BUILTIN_PRESETS[builtin].model_copy(deep=True)
    with _lock:
        saved = _read(path or _path())
    for n, raw in saved.items():
        if n.casefold() == (name or "").strip().casefold():
            try:
                return JobOptions.model_validate(raw)
            except Exception:  # noqa: BLE001
                return None
    return None


def save_preset(name: str, options: JobOptions, path: Path | None = None) -> dict:
    n = valid_name(name)
    if _builtin_name(n) is not None:
        raise ValueError(f"'{n}' is a built-in preset and cannot be changed")
    p = path or _path()
    with _lock:
        saved = _read(p)
        # case-insensitive overwrite keeps one entry per name
        for existing in [k for k in saved if k.casefold() == n.casefold()]:
            del saved[existing]
        saved[n] = options.model_dump()
        _write(p, saved)
    return {"name": n, "options": options.model_dump(), "builtin": False}


def delete_preset(name: str, path: Path | None = None) -> bool:
    n = (name or "").strip()
    if _builtin_name(n) is not None:
        raise ValueError(f"'{n}' is a built-in preset and cannot be deleted")
    p = path or _path()
    with _lock:
        saved = _read(p)
        keys = [k for k in saved if k.casefold() == n.casefold()]
        if not keys:
            return False
        for k in keys:
            del saved[k]
        _write(p, saved)
    return True
