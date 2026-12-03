"""FastAPI app bound to 127.0.0.1 with a per-run CSRF token; serves the built UI from ui/dist."""

from __future__ import annotations

import hmac
import json
import re
import secrets
import threading
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ValidationError

from .. import ai_note, config, presets
from ..detect import custom as custom_patterns
from ..detect.faces import get_face_detector
from ..detect.llm import get_llm
from ..detect.ner import get_ner
from ..extract import ocr as ocrmod
from ..models import JobOptions
from ..pipeline.job import JobManager
from ..pipeline.text_flow import scrub_string
from ..pseudonyms import STYLES, PseudonymMap

TOKEN = secrets.token_urlsafe(32)
TOKEN_HEADER = "X-RedactYourDocs-Token"

# Only requests addressed to a loopback name are served. A page on another site can point its own hostname at
# 127.0.0.1 (DNS rebinding); the browser then sends that hostname in Host and would treat this server as
# same-origin, read the token from index.html and call the API. Checking Host (and Origin) closes that.
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def _hostname(value: str) -> str | None:
    """'127.0.0.1:8731' -> '127.0.0.1', '[::1]:8731' -> '::1', 'localhost' -> 'localhost'; None if malformed."""
    v = value.strip().lower()
    if not v:
        return None
    if v.startswith("["):
        end = v.find("]")
        if end < 0 or (v[end + 1:] and not re.fullmatch(r":\d{1,5}", v[end + 1:])):
            return None
        return v[1:end]
    host, sep, port = v.partition(":")
    if sep and not re.fullmatch(r"\d{1,5}", port):
        return None
    return host


def is_loopback_host(value: str | None) -> bool:
    return value is not None and _hostname(value) in LOOPBACK_HOSTS


def is_loopback_origin(origin: str) -> bool:
    m = re.fullmatch(r"https?://(.+)", origin.strip(), re.IGNORECASE)
    return bool(m) and "/" not in m.group(1) and is_loopback_host(m.group(1))


class PatchBody(BaseModel):
    set: list[dict] | None = None
    add: list[dict] | None = None
    remove: list[str] | None = None
    categories: list[str] | None = None
    allow_terms: list[str] | None = None
    deny_terms: list[str] | None = None
    replacement_style: str | None = None
    propagate: bool | None = None
    flatten_pdf: bool | None = None


class ScrubBody(BaseModel):
    text: str
    options: JobOptions | None = None
    map_id: str | None = None


class RestoreBody(BaseModel):
    text: str
    map_id: str


class PresetBody(BaseModel):
    name: str
    options: JobOptions


class CustomPatternsBody(BaseModel):
    yaml: str


def create_app(*, ner_enabled: bool = True, faces_enabled: bool = True, llm_enabled: bool = True, warm: bool = True,
               llm=None) -> FastAPI:
    app = FastAPI(title="Redact Your Docs", docs_url=None, redoc_url=None, openapi_url=None)
    ner = get_ner() if ner_enabled else None
    faces = get_face_detector() if faces_enabled else None
    if llm is None and llm_enabled:
        llm = get_llm()
    manager = JobManager(ner=ner, face_detector=faces, llm=llm)
    app.state.manager = manager
    app.state.ner = ner
    app.state.llm = llm
    app.state.ready = {"ocr": False, "ner": False, "faces": False, "warming": warm}
    # POST /api/quit sets the flag and calls on_quit; `redactyourdocs serve` installs an on_quit that removes the runtime
    # file and tells uvicorn to finish the response, run the shutdown hooks and exit.
    app.state.quit_requested = False
    app.state.on_quit = None

    def _warm() -> None:
        eng = ocrmod.get_engine("auto")
        app.state.ready["ocr"] = eng.name if eng else None
        if faces is not None:
            app.state.ready["faces"] = faces.load()
        if ner is not None:
            app.state.ready["ner"] = ner.load()
        app.state.ready["warming"] = False

    if warm:
        threading.Thread(target=_warm, daemon=True).start()

    @app.middleware("http")
    async def loopback_only(request: Request, call_next):
        if not is_loopback_host(request.headers.get("host")):
            return PlainTextResponse("forbidden host", status_code=403)
        origin = request.headers.get("origin")
        if origin is not None and not is_loopback_origin(origin):
            return PlainTextResponse("forbidden origin", status_code=403)
        return await call_next(request)

    def guard(request: Request) -> None:
        sent = request.headers.get(TOKEN_HEADER) or ""
        if not hmac.compare_digest(sent.encode(), TOKEN.encode()):
            raise HTTPException(403, "missing or invalid token")

    def get_job(job_id: str):
        job = manager.get(job_id)
        if job is None:
            raise HTTPException(404, "job not found")
        return job

    # ------------------------------------------------------------------ health
    @app.get("/api/health")
    def health(_: None = Depends(guard)):
        return {"version": config.VERSION, "ocr_engine": app.state.ready.get("ocr"), "ocr_status": ocrmod.engine_status(),
                "gliner_loaded": bool(app.state.ready.get("ner")), "gliner_error": getattr(ner, "error", None),
                "faces": bool(app.state.ready.get("faces")), "warming": app.state.ready.get("warming"),
                "model": config.GLINER_MODEL,
                "ollama": llm.status() if llm is not None else {"url": None, "model": None, "reachable": False,
                                                                 "model_present": False, "models": [], "error": "disabled"}}

    @app.post("/api/quit")
    def quit_(_: None = Depends(guard)):
        app.state.quit_requested = True
        on_quit = app.state.on_quit
        if on_quit is not None:
            on_quit()
        return {"stopping": on_quit is not None}

    # ------------------------------------------------------------------ jobs
    @app.post("/api/jobs")
    async def create_job(files: list[UploadFile] = File(...), options: str = Form("{}"), _: None = Depends(guard)):
        if len(files) > config.MAX_FILES_PER_JOB:
            raise HTTPException(400, f"at most {config.MAX_FILES_PER_JOB} files per job")
        try:
            opts = JobOptions.model_validate(json.loads(options or "{}"))
        except (ValidationError, json.JSONDecodeError) as exc:
            raise HTTPException(400, f"bad options: {exc}") from exc
        uploads = []
        total = 0
        for f in files:
            # read in chunks and stop at the limit, so an oversized file is never held in memory whole
            buf = bytearray()
            while chunk := await f.read(1 << 20):
                buf += chunk
                if len(buf) > config.MAX_UPLOAD_BYTES:
                    raise HTTPException(413, f"{f.filename}: too large ({config.MAX_UPLOAD_BYTES // 2**20} MB max)")
                if total + len(buf) > config.MAX_JOB_BYTES:
                    raise HTTPException(413, f"files too large together ({config.MAX_JOB_BYTES // 2**20} MB max per job)")
            total += len(buf)
            uploads.append((f.filename or "file", bytes(buf)))
        job = manager.create(uploads, opts)
        return {"job_id": job.job_id}

    @app.get("/api/jobs/{job_id}")
    def get_job_(job_id: str, _: None = Depends(guard)):
        return get_job(job_id).to_plan()

    @app.patch("/api/jobs/{job_id}/findings")
    def patch_findings(job_id: str, body: PatchBody, _: None = Depends(guard)):
        job = get_job(job_id)
        if job.status in ("analyzing", "applying"):
            raise HTTPException(409, "job is busy")
        if body.replacement_style is not None and body.replacement_style not in STYLES:
            raise HTTPException(400, f"replacement_style must be one of {', '.join(STYLES)}")
        try:
            manager.patch(job, set_items=body.set, add=body.add, remove=body.remove, categories=body.categories,
                          allow_terms=body.allow_terms, deny_terms=body.deny_terms, replacement_style=body.replacement_style,
                          propagate=body.propagate, flatten_pdf=body.flatten_pdf)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return job.to_plan()

    @app.post("/api/jobs/{job_id}/apply")
    def apply(job_id: str, _: None = Depends(guard)):
        job = get_job(job_id)
        if job.status in ("analyzing", "applying"):
            raise HTTPException(409, "job is busy")
        manager.apply(job)
        return {"status": job.status}

    @app.get("/api/jobs/{job_id}/files/{file_id}/pages/{page}.png")
    def preview(job_id: str, file_id: str, page: int, _: None = Depends(guard)):
        job = get_job(job_id)
        p = manager.preview_path(job, file_id, page)
        if p is None:
            raise HTTPException(404)
        return FileResponse(str(p), media_type="image/png", headers={"Cache-Control": "no-store"})

    @app.get("/api/jobs/{job_id}/files/{file_id}/markdown", response_class=PlainTextResponse)
    def markdown(job_id: str, file_id: str, with_ai_note: bool = False, _: None = Depends(guard)):
        """The redacted text of one file. with_ai_note=1 ("Include instructions for the AI") puts the note from
        PASTE-INTO-YOUR-AI.md first, then a blank line; if the note cannot be found the text is sent alone and the
        X-RedactYourDocs-AI-Note header says "missing"."""
        job = get_job(job_id)
        if job.status != "done":
            raise HTTPException(409, "outputs are not ready")
        md = manager.markdown(job, file_id)
        if md is None:
            # no text, or it was withheld: the file failed verification or a removed value was still in the text
            raise HTTPException(404, "no verified text for this file")
        if not with_ai_note:
            return md
        note = ai_note.load()
        return PlainTextResponse(ai_note.with_note(md, note),
                                 headers={"X-RedactYourDocs-AI-Note": "included" if note else "missing"})

    @app.get("/api/ai-note", response_class=PlainTextResponse)
    def get_ai_note(_: None = Depends(guard)):
        """The instructions "Copy text for AI" puts in front of the document (PASTE-INTO-YOUR-AI.md below its ---)."""
        note = ai_note.load()
        if note is None:
            raise HTTPException(404, "the note for the AI (PASTE-INTO-YOUR-AI.md) was not found")
        return PlainTextResponse(note, headers={"Cache-Control": "no-store"})

    @app.get("/api/jobs/{job_id}/download")
    def download(job_id: str, file_id: str | None = None, _: None = Depends(guard)):
        job = get_job(job_id)
        if job.status != "done":
            raise HTTPException(409, "outputs are not ready")
        if file_id:
            p = manager.output_path(job, file_id)
            if p is None:
                raise HTTPException(404, "no output for this file (verification failed?)")
            return FileResponse(str(p), filename=p.name, headers={"Cache-Control": "no-store"})
        z = manager.zip_outputs(job)
        return FileResponse(str(z), filename="redacted.zip", media_type="application/zip", headers={"Cache-Control": "no-store"})

    @app.delete("/api/jobs/{job_id}")
    def delete(job_id: str, _: None = Depends(guard)):
        return {"deleted": manager.delete(job_id)}

    # ------------------------------------------------------------------ paste / restore
    @app.post("/api/scrub")
    def scrub(body: ScrubBody, _: None = Depends(guard)):
        opts = body.options or JobOptions()
        pmap = PseudonymMap.load(body.map_id) if body.map_id else PseudonymMap(name="pasted text")
        warnings: list[str] = []
        out, findings = scrub_string(body.text, opts, pmap, ner=ner if opts.use_ml else None,
                                     llm=llm if opts.use_llm else None, warnings=warnings)
        pmap.save()
        return {"text": out, "findings": [f.model_dump() for f in findings], "map_id": pmap.map_id,
                "pseudonyms": dict(pmap.originals), "warnings": warnings}

    @app.post("/api/restore")
    def restore(body: RestoreBody, _: None = Depends(guard)):
        try:
            pmap = PseudonymMap.load(body.map_id)
        except (FileNotFoundError, OSError) as exc:
            raise HTTPException(404, "map not found") from exc
        return {"text": pmap.restore(body.text)}

    @app.get("/api/maps")
    def maps(_: None = Depends(guard)):
        return PseudonymMap.list_maps()

    @app.delete("/api/maps/{map_id}")
    def delete_map(map_id: str, _: None = Depends(guard)):
        return {"deleted": PseudonymMap.delete(map_id)}

    # ------------------------------------------------------------------ presets (named JobOptions, local file)
    @app.get("/api/presets")
    def list_presets(_: None = Depends(guard)):
        return presets.list_presets()

    @app.post("/api/presets")
    def save_preset(body: PresetBody, _: None = Depends(guard)):
        try:
            return presets.save_preset(body.name, body.options)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.delete("/api/presets/{name}")
    def delete_preset(name: str, _: None = Depends(guard)):
        try:
            deleted = presets.delete_preset(name)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        if not deleted:
            raise HTTPException(404, "no preset with that name")
        return {"deleted": True}

    # ------------------------------------------------------------------ custom patterns (user YAML)
    def _custom_state() -> dict:
        text = custom_patterns.read_yaml()
        pats, errors = custom_patterns.parse_custom_patterns(text)
        return {"yaml": text, "patterns": [p.to_dict() for p in pats], "errors": errors,
                "path": str(custom_patterns.patterns_path())}

    @app.get("/api/custom-patterns")
    def get_custom_patterns(_: None = Depends(guard)):
        return _custom_state()

    @app.put("/api/custom-patterns")
    def put_custom_patterns(body: CustomPatternsBody, _: None = Depends(guard)):
        if len(body.yaml) > 200_000:
            raise HTTPException(400, "custom patterns file is too large (200 KB max)")
        pats, errors = custom_patterns.parse_custom_patterns(body.yaml)
        if errors:
            raise HTTPException(400, errors)
        try:
            custom_patterns.write_yaml(body.yaml)
        except (ValueError, OSError) as exc:
            raise HTTPException(400, str(exc)) from exc
        return _custom_state()

    # ------------------------------------------------------------------ UI
    dist = config.UI_DIST
    index = dist / "index.html"

    @app.get("/", response_class=HTMLResponse)
    def root():
        if not index.exists():
            return HTMLResponse("<h1>Redact Your Docs</h1><p>UI not built. Run <code>cd ui && npm ci && npm run build</code>.</p>"
                                f"<p>API token: <code>{TOKEN}</code></p>")
        html = index.read_text(encoding="utf-8")
        tag = f'<meta name="redactyourdocs-token" content="{TOKEN}" />'
        html, n = re.subn(r'<meta name="redactyourdocs-token" content="[^"]*"\s*/?>', tag, html, count=1)
        if n == 0:
            html = html.replace("</head>", tag + "</head>", 1)
        return HTMLResponse(html, headers={"Cache-Control": "no-store"})

    if dist.exists():
        app.mount("/assets", StaticFiles(directory=str(dist / "assets")), name="assets")

    @app.on_event("shutdown")
    def _shutdown() -> None:
        manager.shutdown()

    return app
