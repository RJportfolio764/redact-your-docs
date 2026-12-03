"""Image redaction: opaque boxes (never blur), labels, clean re-encode without EXIF/XMP/ICC."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

from ..models import Finding
from ..pseudonyms import PseudonymMap
from ..textmap import PageText

try:
    import pillow_heif

    pillow_heif.register_heif_opener()
except Exception:  # noqa: BLE001
    pass

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif", ".tif", ".tiff", ".bmp", ".gif"}


def load_image(path: str | Path) -> Image.Image:
    img = Image.open(str(path))
    img.load()
    try:
        img = ImageOps.exif_transpose(img) or img
    except Exception:
        pass
    if img.mode in ("RGBA", "LA", "P"):
        rgba = img.convert("RGBA")
        bg = Image.new("RGB", rgba.size, (255, 255, 255))
        bg.paste(rgba, mask=rgba.split()[-1])
        return bg
    return img.convert("RGB")


def output_format(src: Path, choice: str) -> tuple[str, str]:
    """(PIL format, extension) for the output."""
    ext = src.suffix.lower()
    if choice == "png":
        return "PNG", ".png"
    if choice == "jpeg":
        return "JPEG", ".jpg"
    if ext in (".jpg", ".jpeg"):
        return "JPEG", ".jpg"
    return "PNG", ".png"


def _font(size: int):
    try:
        return ImageFont.load_default(size=size)
    except Exception:
        return ImageFont.load_default()


def draw_redactions(img: Image.Image, findings: list[Finding], style: str, pmap: PseudonymMap, pad: int = 2) -> int:
    draw = ImageDraw.Draw(img)
    n = 0
    W, H = img.size
    for f in findings:
        if not f.enabled:
            continue
        for b in f.boxes:
            x0, y0 = max(0, int(b.x0) - pad), max(0, int(b.y0) - pad)
            x1, y1 = min(W, int(b.x1) + pad + 1), min(H, int(b.y1) + pad + 1)
            if x1 <= x0 or y1 <= y0:
                continue
            draw.rectangle([x0, y0, x1, y1], fill=(0, 0, 0))
            n += 1
            if style != "black":
                label = pmap.replacement(f, style)
                if label.startswith("█"):
                    continue
                h = y1 - y0
                size = max(8, min(int(h * 0.7), 40))
                font = _font(size)
                try:
                    tw = draw.textlength(label, font=font)
                except Exception:
                    tw = len(label) * size * 0.55
                while tw > (x1 - x0) - 4 and size > 8:
                    size -= 1
                    font = _font(size)
                    tw = draw.textlength(label, font=font)
                if tw <= (x1 - x0) - 2:
                    draw.text((x0 + ((x1 - x0) - tw) / 2, y0 + (h - size) / 2 - 1), label, fill=(255, 255, 255), font=font)
    return n


def save_clean(img: Image.Image, out_path: Path, fmt: str) -> None:
    """Re-encode from raw pixels so no EXIF/XMP/ICC/comment chunks survive."""
    clean = Image.frombytes(img.mode, img.size, img.tobytes())
    if fmt == "JPEG":
        clean.save(str(out_path), format="JPEG", quality=92, subsampling=0, optimize=True)
    else:
        clean.save(str(out_path), format="PNG", optimize=True)


def text_with_tokens(pt: PageText, findings: list[Finding], style: str, pmap: PseudonymMap) -> str:
    """OCR text of an image page with every redacted word replaced by its token (the 'copy for LLM' text)."""
    enabled = [f for f in findings if f.enabled and f.boxes]
    out_lines: list[str] = []
    for line in pt.lines:
        parts: list[str] = []
        last_token = None
        for w in line.words:
            hit = None
            for f in enabled:
                for b in f.boxes:
                    if b.page != w.box.page:
                        continue
                    ix = max(0.0, min(b.x1, w.box.x1) - max(b.x0, w.box.x0))
                    iy = max(0.0, min(b.y1, w.box.y1) - max(b.y0, w.box.y0))
                    if ix * iy > 0.5 * w.box.area:
                        hit = f
                        break
                if hit:
                    break
            if hit is None:
                parts.append(w.text)
                last_token = None
            else:
                tok = pmap.replacement(hit, style) if style != "black" else "[REDACTED]"
                if tok != last_token:
                    parts.append(tok)
                last_token = tok
        out_lines.append(" ".join(parts))
    return "\n".join(out_lines)
