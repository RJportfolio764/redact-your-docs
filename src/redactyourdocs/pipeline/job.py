"""Jobs: upload → analyze → (review) → apply → download. In-memory registry, per-job temp dirs, single worker."""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from .. import config
from ..detect.merge import DenyDetector, merge_all
from ..models import Box, Category, EntityType, FilePlan, Finding, JobOptions, Plan
from ..pseudonyms import PseudonymMap
from ..redact.verify import verify_text_output
from ..textmap import PageText
from . import image_flow, office_flow, pdf_flow, text_flow
from .kinds import sniff_kind
from .runner import matches_to_page_findings, matches_to_text_findings


JOB_DIR_NAME = re.compile(r"[0-9a-f]{32}")   # secrets.token_hex(16), see JobManager.create
ORPHAN_GRACE_SECONDS = 10 * 60


def _newest_mtime(path: Path) -> float:
    """Latest modification time of a folder and everything below it (symlinks are not followed)."""
    newest = path.lstat().st_mtime
    for root, dirs, files in os.walk(path, followlinks=False):
        for name in dirs + files:
            try:
                newest = max(newest, os.lstat(os.path.join(root, name)).st_mtime)
            except OSError:
                continue
    return newest


def purge_orphan_job_dirs(jobs_dir: Path | None = None, *, keep: set[str] | frozenset[str] = frozenset(),
                          min_age: float = ORPHAN_GRACE_SECONDS, now: float | None = None) -> list[str]:
    """Delete job folders left behind by a server that crashed or was force-quit (they hold copies of the uploaded
    documents). Only real folders directly inside JOBS_DIR whose name is a job id are touched, never symlinks; folders
    in `keep` or changed within `min_age` seconds (a batch run may be using them) stay. Returns the removed ids."""
    jobs_dir = jobs_dir or config.JOBS_DIR
    now = time.time() if now is None else now
    removed: list[str] = []
    try:
        entries = list(jobs_dir.iterdir())
    except OSError:
        return removed
    for p in entries:
        if not JOB_DIR_NAME.fullmatch(p.name) or p.name in keep or p.is_symlink() or not p.is_dir():
            continue
        try:
            if now - _newest_mtime(p) < min_age:
                continue
        except OSError:
            continue
        shutil.rmtree(p, ignore_errors=True)
        if not p.exists():
            removed.append(p.name)
    return removed


def _report_verification(verify) -> dict | None:
    """Verification result for report.json (part of the download): the error messages quote the removed values
    ("'536-22-1234' still present"), so the report keeps only how many there were."""
    if verify is None:
        return None
    d = verify.model_dump()
    d["errors"] = len(d.get("errors") or [])
    return d


def safe_name(name: str) -> str:
    base = Path(name).name
    base = re.sub(r"[^\w.\- ()\[\]]", "_", base).strip() or "file"
    return base[:150]


_UNSUPPORTED_HINTS = {
    ".zip": "Unzip it first, then drop the files inside.",
    ".doc": "Open it in Word and save it as .docx (or PDF) first.",
    ".xls": "Open it in Excel and save it as .xlsx (or PDF) first.",
    ".ppt": "Open it in PowerPoint and save it as .pptx (or PDF) first.",
    ".pages": "Export it as PDF or Word (.docx) first.",
    ".numbers": "Export it as PDF or Excel (.xlsx) first.",
    ".key": "Export it as PDF or PowerPoint (.pptx) first.",
    ".rtf": "Save it as .docx, PDF or plain text first.",
}


def unsupported_message(suffix: str) -> str:
    """Plain-English reason shown on the file card when a dropped file cannot be read."""
    ext = suffix.lower()
    what = f"{ext} files" if ext else "files without an extension"
    hint = _UNSUPPORTED_HINTS.get(ext, "Save or export it as PDF first.")
    return (f"Redact Your Docs cannot read {what}. {hint} Supported: PDF, images (JPG, PNG, HEIC, WEBP, TIFF), "
            "Word, Excel and PowerPoint (.docx, .xlsx, .pptx) and text files (TXT, MD, CSV, JSON).")


@dataclass
class JobFile:
    file_id: str
    name: str
    src: Path
    kind: str
    plan: FilePlan | None = None
    pages: list[PageText] = field(default_factory=list)
    text_doc: object = None
    raw_findings: list[Finding] = field(default_factory=list)
    excluded_by_page: dict = field(default_factory=dict)
    manual: list[Finding] = field(default_factory=list)
    overrides: dict[str, bool] = field(default_factory=dict)
    removed: set[str] = field(default_factory=set)
    output: Path | None = None
    markdown: str = ""


@dataclass
class Job:
    job_id: str
    dir: Path
    options: JobOptions
    files: list[JobFile] = field(default_factory=list)
    status: str = "queued"
    progress: dict = field(default_factory=dict)
    error: str | None = None
    created: float = field(default_factory=time.time)
    touched: float = field(default_factory=time.time)
    pmap: PseudonymMap = field(default_factory=PseudonymMap)
    lock: threading.Lock = field(default_factory=threading.Lock)
    report: dict = field(default_factory=dict)

    def touch(self) -> None:
        self.touched = time.time()

    def to_plan(self) -> Plan:
        return Plan(job_id=self.job_id, status=self.status, files=[f.plan for f in self.files if f.plan],
                    options=self.options, pseudonyms=dict(self.pmap.originals), progress=self.progress, error=self.error)


class JobManager:
    def __init__(self, *, ner=None, face_detector=None, llm=None, workers: int = 1) -> None:
        config.ensure_dirs()
        self.jobs: dict[str, Job] = {}
        self.lock = threading.Lock()
        self.pool = ThreadPoolExecutor(max_workers=workers)
        self.ner = ner
        self.face_detector = face_detector
        self.llm = llm
        self._stop = threading.Event()
        self._purger = threading.Thread(target=self._purge_loop, daemon=True)
        self._purger.start()

    # ------------------------------------------------------------------ lifecycle
    def create(self, uploads: list[tuple[str, bytes]], options: JobOptions) -> Job:
        job_id = secrets.token_hex(16)
        jdir = config.JOBS_DIR / job_id
        (jdir / "in").mkdir(parents=True)
        (jdir / "out").mkdir()
        try:
            os.chmod(jdir, 0o700)
        except OSError:
            pass
        job = Job(job_id=job_id, dir=jdir, options=options)
        job.pmap.name = ", ".join(safe_name(n) for n, _ in uploads[:3]) + (" …" if len(uploads) > 3 else "")
        for i, (name, data) in enumerate(uploads):
            sname = safe_name(name)
            fid = f"f{i}_{secrets.token_hex(4)}"
            src = jdir / "in" / f"{fid}__{sname}"
            src.write_bytes(data)
            kind = sniff_kind(src)
            jf = JobFile(file_id=fid, name=sname, src=src, kind=kind or "unknown")
            if kind is None:
                jf.plan = FilePlan(file_id=fid, name=sname, kind="text", status="failed",
                                   warnings=[unsupported_message(src.suffix)])
            job.files.append(jf)
        with self.lock:
            self.jobs[job_id] = job
        self.pool.submit(self._run_analyze, job)
        return job

    def get(self, job_id: str) -> Job | None:
        with self.lock:
            job = self.jobs.get(job_id)
        if job:
            job.touch()
        return job

    def delete(self, job_id: str) -> bool:
        with self.lock:
            job = self.jobs.pop(job_id, None)
        if not job:
            return False
        shutil.rmtree(job.dir, ignore_errors=True)
        return True

    def shutdown(self) -> None:
        self._stop.set()
        with self.lock:
            ids = list(self.jobs)
        for jid in ids:
            self.delete(jid)
        self.pool.shutdown(wait=False, cancel_futures=True)

    def _purge_loop(self) -> None:
        while not self._stop.wait(60):
            now = time.time()
            with self.lock:
                stale = [j for j, job in self.jobs.items() if now - job.touched > config.JOB_TTL_SECONDS
                         and job.status not in ("analyzing", "applying")]
            for jid in stale:
                self.delete(jid)

    # ------------------------------------------------------------------ analyze
    def _progress(self, job: Job, jf: JobFile, idx: int):
        def cb(stage: str, i: int, n: int) -> None:
            job.progress = {"stage": stage, "file": jf.name, "file_idx": idx, "files": len(job.files), "page": i + 1, "pages": n}

        return cb

    def _run_analyze(self, job: Job) -> None:
        job.status = "analyzing"
        try:
            for idx, jf in enumerate(job.files):
                if jf.plan is not None and jf.plan.status == "failed":
                    continue
                self._analyze_file(job, jf, idx)
            job.status = "ready"
            job.progress = {}
        except Exception as exc:  # noqa: BLE001
            job.status = "error"
            job.error = f"{type(exc).__name__}: {exc}"
        job.touch()

    def _analyze_file(self, job: Job, jf: JobFile, idx: int) -> None:
        opts = job.options
        preview_dir = job.dir / jf.file_id / "pages"
        cb = self._progress(job, jf, idx)
        ner = self.ner if opts.use_ml else None
        llm = self.llm if opts.use_llm else None
        try:
            if jf.kind == "pdf":
                plan, pages = pdf_flow.analyze_pdf(jf.src, jf.file_id, jf.name, opts, ner=ner, llm=llm,
                                                   face_detector=self.face_detector, preview_dir=preview_dir, progress=cb)
                jf.pages = pages
            elif jf.kind == "image":
                plan, pages = image_flow.analyze_image(jf.src, jf.file_id, jf.name, opts, ner=ner, llm=llm,
                                                       face_detector=self.face_detector, preview_dir=preview_dir, progress=cb)
                jf.pages = pages
            elif jf.kind in ("text", "csv", "json"):
                plan, doc = text_flow.analyze_text(jf.src, jf.file_id, jf.name, jf.kind, opts, ner=ner, llm=llm, progress=cb)
                jf.text_doc = doc
            elif jf.kind == "docx":
                plan, _ = office_flow.analyze_docx(jf.src, jf.file_id, jf.name, opts, ner=ner, llm=llm, face_detector=self.face_detector)
            elif jf.kind == "xlsx":
                plan, _ = office_flow.analyze_xlsx(jf.src, jf.file_id, jf.name, opts, ner=ner, llm=llm, face_detector=self.face_detector)
            elif jf.kind == "pptx":
                plan, _ = office_flow.analyze_pptx(jf.src, jf.file_id, jf.name, opts, ner=ner, llm=llm, face_detector=self.face_detector)
            else:
                raise ValueError(f"unsupported kind {jf.kind}")
        except Exception as exc:  # noqa: BLE001
            jf.plan = FilePlan(file_id=jf.file_id, name=jf.name, kind=jf.kind if jf.kind != "unknown" else "text",
                               status="failed", warnings=[f"analysis failed: {type(exc).__name__}: {exc}"])
            return
        for p in plan.pages:
            if p.preview_url:
                p.preview_url = f"/api/jobs/{job.job_id}/files/{jf.file_id}/pages/{p.index}.png"
        jf.raw_findings = list(plan.findings)
        jf.plan = plan
        self._apply_overrides(jf)

    # ------------------------------------------------------------------ review edits
    def _apply_overrides(self, jf: JobFile) -> None:
        plan = jf.plan
        if plan is None:
            return
        findings = [f for f in plan.findings if f.id not in jf.removed]
        ids = {f.id for f in findings}
        findings += [m for m in jf.manual if m.id not in ids]
        for f in findings:
            if f.id in jf.overrides:
                f.enabled = jf.overrides[f.id]
        plan.findings = findings

    def patch(self, job: Job, *, set_items: list[dict] | None = None, add: list[dict] | None = None,
              remove: list[str] | None = None, categories: list[str] | None = None, allow_terms: list[str] | None = None,
              deny_terms: list[str] | None = None, replacement_style: str | None = None, propagate: bool | None = None,
              flatten_pdf: bool | None = None) -> None:
        with job.lock:
            opt_changed = False
            if categories is not None:
                job.options.categories = [Category(c) for c in categories]
                opt_changed = True
            if allow_terms is not None:
                job.options.allow_terms = allow_terms
                opt_changed = True
            if deny_terms is not None:
                job.options.deny_terms = deny_terms
                opt_changed = True
            if replacement_style is not None:
                from ..pseudonyms import STYLES

                if replacement_style not in STYLES:
                    raise ValueError(f"unknown replacement style {replacement_style!r}")
                job.options.replacement_style = replacement_style  # type: ignore[assignment]
            if propagate is not None:
                job.options.propagate = propagate
                opt_changed = True
            if flatten_pdf is not None:
                job.options.flatten_pdf = flatten_pdf
            for jf in job.files:
                if jf.plan is None or jf.plan.status == "failed":
                    continue
                for item in set_items or []:
                    jf.overrides[item["id"]] = bool(item.get("enabled", True))
                for rid in remove or []:
                    jf.removed.add(rid)
                for item in add or []:
                    if item.get("file_id") != jf.file_id:
                        continue
                    etype = EntityType(item.get("type", "CUSTOM"))
                    if item.get("boxes"):
                        boxes = [Box(**b) for b in item["boxes"]]
                        m = Finding.create(jf.file_id, etype, item.get("text") or "manual box", 1.0, "manual",
                                           page=boxes[0].page, boxes=boxes, reason="added in review")
                    elif item.get("span") and item.get("location"):
                        m = Finding.create(jf.file_id, etype, item.get("text") or "manual", 1.0, "manual",
                                           span=tuple(item["span"]), location=item["location"], reason="added in review")
                    else:
                        continue
                    jf.manual.append(m)
                if opt_changed:
                    self._remerge(job, jf)
                else:
                    self._apply_overrides(jf)
            job.touch()

    def _remerge(self, job: Job, jf: JobFile) -> None:
        """Re-run deny-list detection and the merge step with the new options (no re-OCR / re-NER)."""
        plan = jf.plan
        opts = job.options
        # drop findings that exist *only* because of propagation / deny terms; they are recomputed below
        base = [f.model_copy(deep=True) for f in jf.raw_findings
                if not all(s in ("propagate", "deny") or s.startswith("custom:") for s in f.sources)]
        for f in base:
            f.enabled = True
        deny = DenyDetector(opts.deny_terms) if opts.deny_terms else None
        text_units: dict[str, str] = {}
        if jf.text_doc is not None:
            text_units = {u.location: u.text for u in jf.text_doc.units}
        if deny:
            from ..detect.base import DetectContext

            for pt in jf.pages:
                base += matches_to_page_findings(pt, deny.detect(pt.text, DetectContext(is_ocr=pt.is_scanned)), jf.file_id)
            for loc, text in text_units.items():
                base += matches_to_text_findings(text, deny.detect(text, DetectContext()), jf.file_id, loc)
        warnings = [w for w in plan.warnings if not w.startswith("kept by allow-list")]
        plan.findings = merge_all(base, pages=jf.pages, text_units=text_units, file_id=jf.file_id,
                                  allow_terms=opts.allow_terms, categories=opts.categories,
                                  propagate_enabled=opts.propagate, warnings=warnings,
                                  excluded_by_page=jf.excluded_by_page)
        plan.warnings = warnings
        self._apply_overrides(jf)

    # ------------------------------------------------------------------ apply
    def apply(self, job: Job) -> None:
        if job.status in ("analyzing", "applying"):
            return
        job.status = "applying"
        self.pool.submit(self._run_apply, job)

    def _run_apply(self, job: Job) -> None:
        try:
            out_dir = job.dir / "out"
            for f in out_dir.iterdir():
                if f.is_file():
                    f.unlink()
            report = {"job_id": job.job_id, "files": [], "options": job.options.model_dump()}
            # every value that will be redacted is known now: no fake may equal (or contain) any of them
            job.pmap.reserve(f for jf in job.files if jf.plan for f in jf.plan.findings if f.enabled)
            for jf in job.files:
                plan = jf.plan
                if plan is None or plan.status == "failed":
                    continue
                with job.lock:
                    self._apply_file(job, jf, out_dir)
                if job.options.export_markdown and jf.markdown and jf.output is not None:
                    (out_dir / f"{Path(jf.name).stem}.redacted.md").write_text(jf.markdown, encoding="utf-8")
                counts: dict[str, int] = {}
                for f in plan.findings:
                    if f.enabled:
                        counts[f.type.value] = counts.get(f.type.value, 0) + 1
                report["files"].append({"name": jf.name, "output": plan.output_name, "status": plan.status,
                                        "counts": counts, "verification": _report_verification(plan.verify),
                                        "warnings": plan.warnings})
            (out_dir / "report.json").write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
            job.report = report
            job.pmap.save()
            job.status = "done"
        except Exception as exc:  # noqa: BLE001
            job.status = "error"
            job.error = f"{type(exc).__name__}: {exc}"
        job.touch()

    def _apply_file(self, job: Job, jf: JobFile, out_dir: Path) -> None:
        opts = job.options
        plan = jf.plan
        stem = Path(jf.name).stem
        try:
            if jf.kind == "pdf":
                out = out_dir / f"{stem}.redacted.pdf"
                plan, md = pdf_flow.apply_pdf(jf.src, out, plan, opts, job.pmap, pages=jf.pages)
            elif jf.kind == "image":
                plan, md, out = image_flow.apply_image(jf.src, out_dir, plan, opts, job.pmap, jf.pages, out_stem=stem)
            elif jf.kind in ("text", "csv", "json"):
                out = out_dir / f"{stem}.redacted{jf.src.suffix.lower()}"
                plan, md = text_flow.apply_text(jf.src, out, plan, opts, job.pmap, jf.text_doc)
            elif jf.kind == "docx":
                out = out_dir / f"{stem}.redacted.docx"
                plan, md = office_flow.apply_docx(jf.src, out, plan, opts, job.pmap)
            elif jf.kind == "xlsx":
                out = out_dir / f"{stem}.redacted.xlsx"
                plan, md = office_flow.apply_xlsx(jf.src, out, plan, opts, job.pmap)
            elif jf.kind == "pptx":
                out = out_dir / f"{stem}.redacted.pptx"
                plan, md = office_flow.apply_pptx(jf.src, out, plan, opts, job.pmap)
            else:
                raise ValueError(jf.kind)
        except Exception as exc:  # noqa: BLE001
            plan.status = "failed"
            plan.warnings.append(f"apply failed: {type(exc).__name__}: {exc}")
            plan.output_name = None
            jf.output = None
            jf.markdown = None
            return
        jf.plan = plan
        jf.output = out if plan.output_name else None
        jf.markdown = self._checked_text(job, jf, plan, md)

    def _checked_text(self, job: Job, jf: JobFile, plan: FilePlan, md: str | None) -> str | None:
        """The text for "Copy text for AI" and <name>.redacted.md, only if it may leave this page: the file itself
        passed verification and the text (rebuilt from OCR for scans and images) passes the same text check."""
        plan.text_withheld = None
        if not md:
            return md
        if jf.output is None or plan.status == "failed":
            return None     # the file was withheld; so is its text
        res = verify_text_output(md, plan.findings, profile="tax" if plan.is_tax_form else "general",
                                 ignore_values=job.pmap.replacement_values())
        if not res.ok:
            plan.text_withheld = ("The text for AI chats was withheld because a removed value was still in it. "
                                  "Download the redacted file instead.")
            # count only: the errors name the real values, and warnings end up in report.json inside the download
            plan.warnings.append(f"text for AI chats withheld: {len(res.errors)} removed value(s) still in it")
            return None
        return md

    # ------------------------------------------------------------------ outputs
    def output_path(self, job: Job, file_id: str) -> Path | None:
        for jf in job.files:
            if jf.file_id == file_id and jf.output and jf.output.exists():
                return jf.output
        return None

    def zip_outputs(self, job: Job) -> Path:
        zpath = job.dir / "redacted.zip"
        with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
            for p in sorted((job.dir / "out").iterdir()):
                if p.is_file() and p.name != "redacted.zip":
                    z.write(p, p.name)
        return zpath

    def preview_path(self, job: Job, file_id: str, page: int) -> Path | None:
        p = job.dir / file_id / "pages" / f"p{page}.png"
        return p if p.exists() and file_id in {f.file_id for f in job.files} else None

    def markdown(self, job: Job, file_id: str) -> str | None:
        for jf in job.files:
            if jf.file_id == file_id:
                return jf.markdown
        return None
