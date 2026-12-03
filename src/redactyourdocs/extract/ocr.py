"""OCR engines with one output shape: words with normalized top-left boxes.

Primary: Apple Vision (on-device, word-level boxes via boundingBoxForRange, language correction OFF so digit
strings are not "fixed" into words). Fallback: RapidOCR (ONNX, cross-platform).
"""

from __future__ import annotations

import io
import re
import sys
import threading
from dataclasses import dataclass

from PIL import Image

from ..models import Box
from ..textmap import Word


@dataclass
class OCRWord:
    text: str
    conf: float
    x0: float  # normalized 0..1, origin top-left
    y0: float
    x1: float
    y1: float


class OCRUnavailable(Exception):
    pass


# ---------------------------------------------------------------------------
# Apple Vision
# ---------------------------------------------------------------------------
class VisionOCR:
    name = "vision"

    def __init__(self, languages: list[str] | None = None) -> None:
        if sys.platform != "darwin":
            raise OCRUnavailable("Apple Vision is macOS-only")
        try:
            import Foundation  # noqa: F401
            import Vision  # noqa: F401
        except Exception as exc:  # noqa: BLE001
            raise OCRUnavailable(f"pyobjc Vision not importable: {exc}") from exc
        self.languages = languages or ["en-US"]
        self._lock = threading.Lock()

    def recognize_png(self, png_bytes: bytes) -> list[OCRWord]:
        import Foundation
        import Vision

        with self._lock:
            data = Foundation.NSData.dataWithBytes_length_(png_bytes, len(png_bytes))
            handler = Vision.VNImageRequestHandler.alloc().initWithData_options_(data, None)
            req = Vision.VNRecognizeTextRequest.alloc().init()
            req.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
            req.setUsesLanguageCorrection_(False)
            try:
                req.setRecognitionLanguages_(self.languages)
            except Exception:
                pass
            ok, err = handler.performRequests_error_([req], None)
            if not ok:
                raise OCRUnavailable(f"Vision request failed: {err}")
            out: list[OCRWord] = []
            for obs in req.results() or []:
                cands = obs.topCandidates_(1)
                if not cands:
                    continue
                cand = cands[0]
                s = str(cand.string())
                conf = float(cand.confidence())
                line_box = obs.boundingBox()
                got_words = False
                for m in re.finditer(r"\S+", s):
                    try:
                        rng = Foundation.NSMakeRange(m.start(), m.end() - m.start())
                        rect_obs, _e = cand.boundingBoxForRange_error_(rng, None)
                        bb = rect_obs.boundingBox() if rect_obs is not None else None
                    except Exception:
                        bb = None
                    if bb is None:
                        break
                    x, y, w, h = bb.origin.x, bb.origin.y, bb.size.width, bb.size.height
                    if w <= 0 or h <= 0:
                        continue
                    out.append(OCRWord(m.group(0), conf, x, 1 - y - h, x + w, 1 - y))
                    got_words = True
                if not got_words:
                    x, y, w, h = line_box.origin.x, line_box.origin.y, line_box.size.width, line_box.size.height
                    out.extend(_split_line_proportionally(s, conf, x, 1 - y - h, x + w, 1 - y))
            return out

    def recognize_image(self, img: Image.Image) -> list[OCRWord]:
        buf = io.BytesIO()
        img.convert("RGB").save(buf, format="PNG")
        return self.recognize_png(buf.getvalue())


# ---------------------------------------------------------------------------
# RapidOCR fallback
# ---------------------------------------------------------------------------
class RapidOCREngine:
    name = "rapidocr"

    def __init__(self) -> None:
        try:
            from rapidocr import RapidOCR
        except Exception as exc:  # noqa: BLE001
            raise OCRUnavailable(f"rapidocr not importable: {exc}") from exc
        self._engine = RapidOCR()
        self._lock = threading.Lock()

    def recognize_image(self, img: Image.Image) -> list[OCRWord]:
        import numpy as np

        arr = np.asarray(img.convert("RGB"))
        H, W = arr.shape[:2]
        with self._lock:
            try:
                res = self._engine(arr, return_word_box=True)
            except TypeError:
                res = self._engine(arr)
        out: list[OCRWord] = []
        boxes = getattr(res, "boxes", None)
        txts = getattr(res, "txts", None)
        scores = getattr(res, "scores", None)
        if boxes is None or txts is None:
            return out
        word_results = getattr(res, "word_results", None)
        for i, (quad, txt) in enumerate(zip(boxes, txts)):
            conf = float(scores[i]) if scores is not None and i < len(scores) else 0.9
            xs = [p[0] for p in quad]
            ys = [p[1] for p in quad]
            x0, x1, y0, y1 = min(xs) / W, max(xs) / W, min(ys) / H, max(ys) / H
            used = False
            if word_results is not None and i < len(word_results):
                try:
                    for wr in word_results[i]:
                        wtxt, wconf, wbox = wr[0], float(wr[1]), wr[2]
                        if wbox is None:
                            raise ValueError
                        wxs = [p[0] for p in wbox]
                        wys = [p[1] for p in wbox]
                        out.append(OCRWord(str(wtxt), wconf, min(wxs) / W, min(wys) / H, max(wxs) / W, max(wys) / H))
                        used = True
                except Exception:
                    used = False
            if not used:
                out.extend(_split_line_proportionally(str(txt), conf, x0, y0, x1, y1))
        return out


def _split_line_proportionally(s: str, conf: float, x0: float, y0: float, x1: float, y1: float) -> list[OCRWord]:
    out = []
    n = max(1, len(s))
    fx = (x1 - x0) / n
    for m in re.finditer(r"\S+", s):
        out.append(OCRWord(m.group(0), conf, x0 + m.start() * fx, y0, x0 + m.end() * fx, y1))
    return out


# ---------------------------------------------------------------------------
# selection + conversion
# ---------------------------------------------------------------------------
_engine_lock = threading.Lock()
_engine = None
_engine_error: str | None = None


def _self_test(engine) -> bool:
    from PIL import ImageDraw

    img = Image.new("RGB", (420, 80), "white")
    ImageDraw.Draw(img).text((10, 20), "SSN 536-22-1234", fill="black")
    try:
        words = engine.recognize_image(img.resize((1260, 240)))
    except Exception:
        return False
    digits = re.sub(r"\D", "", " ".join(w.text for w in words))
    return "536221234" in digits


def get_engine(prefer: str = "auto", languages: list[str] | None = None):
    """Cached OCR engine. prefer: auto | vision | rapidocr | none."""
    global _engine, _engine_error
    if prefer == "none":
        return None
    with _engine_lock:
        if _engine is not None:
            return _engine
        errors = []
        order = {"auto": ["vision", "rapidocr"], "vision": ["vision"], "rapidocr": ["rapidocr"]}[prefer]
        for name in order:
            try:
                eng = VisionOCR(languages) if name == "vision" else RapidOCREngine()
                if _self_test(eng):
                    _engine = eng
                    return eng
                errors.append(f"{name}: self-test failed")
            except OCRUnavailable as exc:
                errors.append(str(exc))
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{name}: {exc}")
        _engine_error = "; ".join(errors)
        return None


def engine_status() -> dict:
    return {"engine": _engine.name if _engine else None, "error": _engine_error}


def to_words(ocr_words: list[OCRWord], pno: int, width: float, height: float, source: str) -> list[Word]:
    words = []
    for w in ocr_words:
        b = Box(page=pno, x0=w.x0 * width, y0=w.y0 * height, x1=w.x1 * width, y1=w.y1 * height)
        if b.width <= 0 or b.height <= 0 or not w.text.strip():
            continue
        words.append(Word(text=w.text, box=b, conf=w.conf, source=source))
    return words


def ocr_pixmap(engine, pix, pno: int, width_pt: float, height_pt: float) -> list[Word]:
    img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    return to_words(engine.recognize_image(img), pno, width_pt, height_pt, engine.name)


class _EngineWrapper:
    """Small adapter used by verify: recognize_pixmap(pix, pno, W, H) -> Words."""

    def __init__(self, engine) -> None:
        self.engine = engine

    def recognize_pixmap(self, pix, pno, W, H):
        return ocr_pixmap(self.engine, pix, pno, W, H)


def verifier_ocr(prefer: str = "auto"):
    eng = get_engine(prefer)
    return _EngineWrapper(eng) if eng else None
