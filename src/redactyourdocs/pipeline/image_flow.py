"""Image analyze/apply flow (JPG/PNG/WEBP/HEIC): OCR → detect → merge; draw boxes → clean re-encode → verify."""

from __future__ import annotations

import json
from pathlib import Path

from PIL import Image

from ..detect.merge import merge_all
from ..extract import ocr as ocrmod
from ..models import FilePlan, JobOptions, PageInfo
from ..pseudonyms import PseudonymMap
from ..redact import image as imgr
from ..redact.verify import verify_image
from ..textmap import PageText, build_page
from .pdf_flow import detect_pages


def analyze_image(path: str | Path, file_id: str, name: str, options: JobOptions, *, ner=None, llm=None, face_detector=None,
                  preview_dir: Path | None = None, progress=None) -> tuple[FilePlan, list[PageText]]:
    warnings: list[str] = []
    img = imgr.load_image(path)
    W, H = img.size
    engine = ocrmod.get_engine("auto", options.ocr_languages)
    words = []
    engine_name = "none"
    if engine is None:
        warnings.append(f"no OCR engine available ({ocrmod.engine_status()['error']}); only faces can be detected")
    else:
        ocr_img = img
        if max(W, H) < 1500:
            ocr_img = img.resize((W * 2, H * 2), Image.LANCZOS)
        words = ocrmod.to_words(engine.recognize_image(ocr_img), 0, W, H, engine.name)   # normalized → original pixels
        engine_name = engine.name
    pt = build_page(0, W, H, words, is_scanned=True, engine=engine_name)
    findings, is_tax, kinds, excluded = detect_pages([pt], [[]], options, file_id, ner=ner, llm=llm, progress=progress,
                                                     warnings=warnings)
    if face_detector is not None and options.faces:
        try:
            findings.extend(face_detector.detect_pil(img, file_id, 0))
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"face detection failed: {exc}")
    findings = merge_all(findings, pages=[pt], text_units={}, file_id=file_id, allow_terms=options.allow_terms,
                         categories=options.categories, propagate_enabled=options.propagate, warnings=warnings,
                         excluded_by_page=excluded)
    info = PageInfo(index=0, width_pt=W, height_pt=H, is_scanned=True, ocr_engine=engine_name)
    if preview_dir is not None:
        preview_dir.mkdir(parents=True, exist_ok=True)
        prev = img.copy()
        prev.thumbnail((1600, 1600))
        prev.save(str(preview_dir / "p0.png"), format="PNG")
        info.preview_url = "pages/0.png"
        # the preview may be downscaled; the UI scales boxes by width_pt/height_pt so keep original dims
    plan = FilePlan(file_id=file_id, name=name, kind="image", pages=[info], findings=findings, is_tax_form=is_tax,
                    tax_form_kinds=kinds, warnings=warnings)
    return plan, [pt]


def apply_image(path: str | Path, out_dir: Path, plan: FilePlan, options: JobOptions, pmap: PseudonymMap,
                pages: list[PageText] | None = None, *, verify: bool = True, out_stem: str | None = None
                ) -> tuple[FilePlan, str, Path]:
    src = Path(path)
    img = imgr.load_image(src)
    imgr.draw_redactions(img, plan.findings, options.replacement_style, pmap)
    fmt, ext = imgr.output_format(src, options.image_format)
    out_path = out_dir / f"{out_stem or src.stem}.redacted{ext}"
    imgr.save_clean(img, out_path, fmt)
    md = imgr.text_with_tokens(pages[0], plan.findings, options.replacement_style, pmap) if pages else ""
    plan.output_name = out_path.name
    if verify:
        ocr = ocrmod.verifier_ocr("auto")
        res = verify_image(out_path, plan.findings, ocr=ocr, profile="tax" if plan.is_tax_form else "general",
                           ignore_values=pmap.replacement_values())
        plan.verify = res
        plan.status = res.status
        if not res.ok:
            out_path.unlink(missing_ok=True)
            plan.output_name = None
    else:
        plan.status = "applied"
    return plan, md, out_path


def pages_to_json(pages: list[PageText]) -> str:
    return json.dumps([{"page": p.page, "width": p.width, "height": p.height, "is_scanned": p.is_scanned,
                        "engine": p.engine,
                        "lines": [[{"t": w.text, "b": [w.box.x0, w.box.y0, w.box.x1, w.box.y1], "c": w.conf, "s": w.source}
                                   for w in ln.words] for ln in p.lines]} for p in pages])


def pages_from_json(data: str) -> list[PageText]:
    from ..models import Box
    from ..textmap import Line, Word

    out = []
    for p in json.loads(data):
        lines = [Line(words=[Word(text=w["t"], box=Box(page=p["page"], x0=w["b"][0], y0=w["b"][1], x1=w["b"][2], y1=w["b"][3]),
                                  conf=w["c"], source=w["s"]) for w in ln]) for ln in p["lines"] if ln]
        out.append(PageText(page=p["page"], width=p["width"], height=p["height"], lines=lines, is_scanned=p["is_scanned"],
                            engine=p["engine"]))
    return out
