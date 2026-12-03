"""Face detection with OpenCV YuNet (local ONNX model)."""

from __future__ import annotations

import threading

import numpy as np
from PIL import Image

from .. import config
from ..models import Box, EntityType, Finding


class FaceDetector:
    name = "faces"

    def __init__(self, model_path: str | None = None, score_threshold: float = 0.8) -> None:
        self.model_path = model_path or str(config.YUNET_FILE)
        self.score_threshold = score_threshold
        self._det = None
        self._lock = threading.Lock()
        self.error: str | None = None

    def load(self) -> bool:
        with self._lock:
            if self._det is not None:
                return True
            if self.error:
                return False
            try:
                import cv2

                if not config.YUNET_FILE.exists():
                    raise FileNotFoundError(f"face model missing: {config.YUNET_FILE} (run setup_models)")
                self._det = cv2.FaceDetectorYN.create(self.model_path, "", (320, 320), self.score_threshold, 0.3, 5000)
                return True
            except Exception as exc:  # noqa: BLE001
                self.error = f"face detection unavailable: {exc}"
                return False

    def detect_image(self, img: Image.Image) -> list[tuple[float, float, float, float, float]]:
        """Face boxes in pixel coordinates of `img`: (x0, y0, x1, y1, score)."""
        if not self.load():
            return []
        import cv2

        rgb = img.convert("RGB")
        W, H = rgb.size
        scale = 1.0
        long_edge = max(W, H)
        if long_edge > 1280:
            scale = 1280 / long_edge
            rgb = rgb.resize((max(1, int(W * scale)), max(1, int(H * scale))))
        arr = cv2.cvtColor(np.asarray(rgb), cv2.COLOR_RGB2BGR)
        h, w = arr.shape[:2]
        with self._lock:
            self._det.setInputSize((w, h))
            _, faces = self._det.detect(arr)
        out = []
        if faces is None:
            return out
        for f in faces:
            x, y, fw, fh, score = float(f[0]), float(f[1]), float(f[2]), float(f[3]), float(f[-1])
            pad_x, pad_y = 0.15 * fw, 0.2 * fh
            x0, y0 = max(0.0, x - pad_x), max(0.0, y - pad_y)
            x1, y1 = min(w, x + fw + pad_x), min(h, y + fh + pad_y)
            out.append((x0 / scale, y0 / scale, x1 / scale, y1 / scale, score))
        return out

    def detect_pil(self, img: Image.Image, file_id: str, page: int = 0) -> list[Finding]:
        out = []
        for i, (x0, y0, x1, y1, score) in enumerate(self.detect_image(img)):
            out.append(Finding.create(file_id, EntityType.FACE, f"face {i + 1}", round(score, 3), "face", page=page,
                                      boxes=[Box(page=page, x0=x0, y0=y0, x1=x1, y1=y1)], reason="detected face"))
        return out

    def detect_pdf_page(self, page, pno: int, file_id: str, dpi: int = 150) -> list[Finding]:
        import pymupdf

        zoom = dpi / 72.0
        pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), colorspace=pymupdf.csRGB, alpha=False)
        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        out = []
        for i, (x0, y0, x1, y1, score) in enumerate(self.detect_image(img)):
            out.append(Finding.create(file_id, EntityType.FACE, f"face {i + 1}", round(score, 3), "face", page=pno,
                                      boxes=[Box(page=pno, x0=x0 / zoom, y0=y0 / zoom, x1=x1 / zoom, y1=y1 / zoom)],
                                      reason="detected face"))
        return out


_singleton: FaceDetector | None = None


def get_face_detector() -> FaceDetector:
    global _singleton
    if _singleton is None:
        _singleton = FaceDetector()
    return _singleton
