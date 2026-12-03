"""One-time model setup: GLiNER2-PII weights, YuNet face model, RapidOCR warm-up, Vision self-test. Run via setup.sh."""

from __future__ import annotations

import hashlib
import os
import sys
import urllib.request

from . import config


def _hf_env() -> None:
    os.environ.setdefault("HF_HOME", str(config.HF_CACHE))
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")


def download_gliner(model_id: str = config.GLINER_MODEL, revision: str | None = config.GLINER_REVISION) -> str:
    _hf_env()
    from huggingface_hub import snapshot_download

    path = snapshot_download(model_id, revision=revision, cache_dir=str(config.HF_CACHE))
    print(f"GLiNER model ready: {model_id}@{revision or 'latest'} -> {path}")
    return path


def _sha256(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def download_yunet() -> str:
    config.MODELS_DIR.mkdir(parents=True, exist_ok=True)
    dest = config.YUNET_FILE
    expected = config.YUNET_SHA256
    if dest.exists() and expected and _sha256(dest) != expected:
        # e.g. the 131-byte Git LFS pointer an older setup saved from raw.githubusercontent.com
        print("existing YuNet file does not match the pinned checksum; downloading it again")
        dest.unlink()
    if not dest.exists():
        print(f"downloading YuNet face model from {config.YUNET_URL}")
        tmp = dest.with_suffix(".part")
        urllib.request.urlretrieve(config.YUNET_URL, tmp)
        digest = _sha256(tmp)
        if expected and digest != expected:
            tmp.unlink(missing_ok=True)
            raise SystemExit(f"YuNet checksum mismatch: got {digest}, expected {expected}. Nothing was installed.")
        tmp.replace(dest)
    digest = _sha256(dest)
    print(f"YuNet ready: {dest} sha256={digest}")
    return str(dest)


def warm_rapidocr() -> None:
    try:
        from rapidocr import RapidOCR

        RapidOCR()
        print("RapidOCR ready")
    except Exception as exc:  # noqa: BLE001
        print(f"RapidOCR not available: {exc}")


def vision_check() -> None:
    from .extract.ocr import engine_status, get_engine

    eng = get_engine("auto")
    print(f"OCR engine: {eng.name if eng else None} {engine_status()}")


def main(argv: list[str] | None = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    config.ensure_dirs()
    steps = set(argv) or {"gliner", "yunet", "rapidocr", "vision"}
    if "yunet" in steps:
        download_yunet()
    if "rapidocr" in steps:
        warm_rapidocr()
    if "vision" in steps:
        vision_check()
    if "gliner" in steps:
        download_gliner()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
