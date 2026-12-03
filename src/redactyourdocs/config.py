"""Paths, thresholds and model identifiers. Everything lives under the user's home; nothing is network-bound at runtime."""

from __future__ import annotations

import os
import shutil
import sys
from collections.abc import Mapping
from pathlib import Path

APP_NAME = "Redact Your Docs"
VERSION = "0.2.0"

CACHE_DIR = Path(os.environ.get("REDACTYOURDOCS_CACHE", str(Path.home() / "Library" / "Caches" / "redactyourdocs")))
DATA_DIR = Path(os.environ.get("REDACTYOURDOCS_DATA", str(Path.home() / "Library" / "Application Support" / APP_NAME)))
MAPS_DIR = DATA_DIR / "maps"
PRESETS_FILE = DATA_DIR / "presets.json"
CUSTOM_PATTERNS_FILE = DATA_DIR / "custom_patterns.yaml"
HF_CACHE = CACHE_DIR / "hf"
MODELS_DIR = CACHE_DIR / "models"
JOBS_DIR = Path(os.environ.get("REDACTYOURDOCS_JOBS", str(CACHE_DIR / "jobs")))
# Written by `redactyourdocs serve` while it runs ({"pid", "url", ...}, mode 600) and removed on exit, so the Mac app's
# launcher can open the running instance instead of starting a second one.
RUNTIME_FILE = DATA_DIR / "server.json"

_DEFAULT_GLINER_MODEL = "fastino/gliner2-privacy-filter-PII-multi"
GLINER_MODEL = os.environ.get("REDACTYOURDOCS_GLINER_MODEL", _DEFAULT_GLINER_MODEL)
# The default model is pinned to one Hugging Face commit so a later push to the repo cannot change what gets installed.
# A custom REDACTYOURDOCS_GLINER_MODEL is unpinned unless REDACTYOURDOCS_GLINER_REVISION is set too.
GLINER_REVISION = os.environ.get(
    "REDACTYOURDOCS_GLINER_REVISION",
    "1cb4166094dc58fa8d836429f060d6c95f62b495" if GLINER_MODEL == _DEFAULT_GLINER_MODEL else "",
) or None

# YuNet is stored with Git LFS: raw.githubusercontent.com serves only the 131-byte LFS pointer, so download from
# media.githubusercontent.com at a fixed commit. The hash is the LFS object id from that pointer (verified 2026-12-03).
YUNET_URL = (
    "https://media.githubusercontent.com/media/opencv/opencv_zoo/f12e12798e8314f7c074a6656816c048dcc95b7a/"
    "models/face_detection_yunet/face_detection_yunet_2023mar.onnx"
)
YUNET_FILE = MODELS_DIR / "face_detection_yunet_2023mar.onnx"
YUNET_SHA256 = os.environ.get("REDACTYOURDOCS_YUNET_SHA256",
                              "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4")

OCR_DPI = 300
PREVIEW_DPI = 110
FLATTEN_DPI = 200
VERIFY_DPI = 150

SCANNED_MIN_CHARS = 50       # fewer non-space chars than this → treat the page as a scan
IMAGE_COVER_THRESHOLD = 0.5  # images covering more than this fraction of the page → OCR it too

JOB_TTL_SECONDS = 30 * 60
MAX_UPLOAD_BYTES = 500 * 1024 * 1024
MAX_JOB_BYTES = 1024 * 1024 * 1024   # all files of one job together
MAX_FILES_PER_JOB = 50
PORT_RANGE = range(8731, 8800)

ASSETS_DIR = Path(__file__).parent / "assets"
# The built UI. Default: ui/dist of the source checkout (developer flow). The Mac app installs the package
# non-editably into a venv outside the bundle, so its launcher points this at the bundle's copy instead.
UI_DIST = Path(os.environ.get("REDACTYOURDOCS_UI_DIST") or str(Path(__file__).parent.parent.parent / "ui" / "dist"))


# The product used to be called RedactLocal. Its per-user folders are moved once to the new names (see
# migrate_legacy_dirs); packaging/mac/launcher.sh does the same before it creates any folder.
_LEGACY_DATA = ("Library", "Application Support", "RedactLocal")
_LEGACY_CACHE = ("Library", "Caches", "redactlocal")
# Mac-app install state inside the old data folder (old package name): dropped after the move so the launcher installs
# the current engine from scratch instead of trusting a venv/stamp written for the old package. models.stamp is
# overwritten instead of deleted: it still forces a model check, but the launcher then says "Updating" rather than
# announcing a 2 GB first-time setup (the model cache moved along).
_LEGACY_APP_STATE = ("venv", "python", "engine.stamp", "launch.lock")
_legacy_migration_done = False


def _legacy_server_running(data_dir: Path) -> bool:
    """True if the old app's server.json names a live process (moving its folders under it would break it)."""
    import json

    try:
        pid = int(json.loads((data_dir / "server.json").read_text(encoding="utf-8"))["pid"])
        os.kill(pid, 0)
    except (OSError, ValueError, KeyError, TypeError):
        return False
    return True


def migrate_legacy_dirs(home: Path | None = None, environ: Mapping[str, str] | None = None, *,
                        stop_if_running: bool = False) -> list[Path]:
    """Move the RedactLocal-era data and cache folders to the current names, once. Returns the folders created.

    Only when the new folder does not exist yet and the matching REDACTYOURDOCS_DATA / REDACTYOURDOCS_CACHE override is
    unset. Never overwrites or deletes user files; on any error it warns on stderr and leaves things as they are.
    If the old app's server is still running the data folder is left alone (stop_if_running: exit with a message, so
    the caller does not create an empty new folder that would block the move for good).
    """
    home = Path.home() if home is None else home
    environ = os.environ if environ is None else environ
    lib = home / "Library"
    pairs = (
        ("REDACTYOURDOCS_DATA", home.joinpath(*_LEGACY_DATA), lib / "Application Support" / APP_NAME, True),
        ("REDACTYOURDOCS_CACHE", home.joinpath(*_LEGACY_CACHE), lib / "Caches" / "redactyourdocs", False),
    )
    moved: list[Path] = []
    for env_name, old, new, is_data in pairs:
        if environ.get(env_name) or not old.is_dir() or new.exists() or new.is_symlink():
            continue
        if is_data and _legacy_server_running(old):
            msg = f"not moving {old} to {new}: the old RedactLocal app is still running (click Quit on its page first)"
            if stop_if_running:
                raise SystemExit(f"error: {msg}")
            print(f"warning: {msg}", file=sys.stderr)
            continue
        try:
            new.parent.mkdir(parents=True, exist_ok=True)
            os.rename(old, new)
        except OSError as e:
            print(f"warning: could not move {old} to {new}: {e.strerror or e}", file=sys.stderr)
            continue
        moved.append(new)
        if is_data:
            for name in _LEGACY_APP_STATE:
                p = new / name
                try:
                    if p.is_dir() and not p.is_symlink():
                        shutil.rmtree(p)
                    elif p.exists() or p.is_symlink():
                        p.unlink()
                except OSError as e:
                    print(f"warning: could not remove the old app's {p}: {e.strerror or e}", file=sys.stderr)
            stamp = new / "models.stamp"
            if stamp.is_file():
                try:
                    stamp.write_text("migrated\n", encoding="utf-8")
                except OSError as e:
                    print(f"warning: could not reset {stamp}: {e.strerror or e}", file=sys.stderr)
    return moved


def migrate_legacy_dirs_once(stop_if_running: bool = False) -> None:
    global _legacy_migration_done
    if not _legacy_migration_done:
        _legacy_migration_done = True
        migrate_legacy_dirs(stop_if_running=stop_if_running)


def ensure_dirs() -> None:
    migrate_legacy_dirs_once()
    for d in (CACHE_DIR, DATA_DIR, MAPS_DIR, HF_CACHE, MODELS_DIR, JOBS_DIR):
        d.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(MAPS_DIR, 0o700)
        os.chmod(JOBS_DIR, 0o700)
    except OSError:
        pass
