"""'Copy text for AI' with 'Include instructions for the AI': the note from PASTE-INTO-YOUR-AI.md (below its ---),
a blank line, then the redacted text; served by the API and shipped next to ui/dist in the Mac app."""

import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from redactyourdocs import ai_note, config
from redactyourdocs.api import app as appmod

ROOT = Path(__file__).resolve().parent.parent
H = {"X-RedactYourDocs-Token": appmod.TOKEN}


def test_note_is_the_part_below_the_line():
    md = "# For people\n\nCopy everything below the line.\n\n---\n\nThe document was redacted.\n\nDocument follows.\n"
    assert ai_note.note_from_markdown(md) == "The document was redacted.\n\nDocument follows."
    assert ai_note.note_from_markdown("no line here\n") == "no line here"
    assert ai_note.with_note("DOC", "NOTE") == "NOTE\n\nDOC"
    assert ai_note.with_note("DOC", None) == "DOC"


def test_repo_note_is_found_and_has_no_human_preamble():
    note = ai_note.load()
    assert note, "PASTE-INTO-YOUR-AI.md not found"
    repo_md = (ROOT / ai_note.FILE_NAME).read_text(encoding="utf-8")
    assert note == ai_note.note_from_markdown(repo_md)
    assert "[PERSON_1]" in note and not note.startswith("#") and "---" not in note.splitlines()


def test_note_is_found_next_to_the_app_ui_dist(tmp_path, monkeypatch):
    """Mac app layout: engine/ui/dist (REDACTYOURDOCS_UI_DIST) and engine/PASTE-INTO-YOUR-AI.md."""
    engine = tmp_path / "engine"
    (engine / "ui" / "dist").mkdir(parents=True)
    (engine / ai_note.FILE_NAME).write_text("Intro\n---\nBUNDLED NOTE\n", encoding="utf-8")
    monkeypatch.setattr(config, "UI_DIST", engine / "ui" / "dist")
    assert ai_note.candidates()[0] == engine / ai_note.FILE_NAME
    assert ai_note.load() == "BUNDLED NOTE"


@pytest.fixture(scope="module")
def client():
    app = appmod.create_app(ner_enabled=False, faces_enabled=False, warm=False)
    with TestClient(app, base_url="http://127.0.0.1:8731") as c:
        yield c


def _done_text_job(client) -> tuple[str, str]:
    files = [("files", ("notes.txt", b"Call John Q. Public at 415-555-0198, SSN 536-22-1234.", "text/plain"))]
    r = client.post("/api/jobs", files=files, data={"options": json.dumps({"use_ml": False, "faces": False})}, headers=H)
    job_id = r.json()["job_id"]
    for until in (("ready", "error"), ("done", "error")):
        if until[0] == "done":
            assert client.post(f"/api/jobs/{job_id}/apply", headers=H).status_code == 200
        t0 = time.time()
        while time.time() - t0 < 60:
            p = client.get(f"/api/jobs/{job_id}", headers=H).json()
            if p["status"] in until:
                break
            time.sleep(0.1)
        assert p["status"] == until[0], p
    return job_id, p["files"][0]["file_id"]


def test_ai_note_route_and_markdown_with_note(client):
    assert client.get("/api/ai-note").status_code == 403
    r = client.get("/api/ai-note", headers=H)
    assert r.status_code == 200 and r.text == ai_note.load()

    job_id, fid = _done_text_job(client)
    plain = client.get(f"/api/jobs/{job_id}/files/{fid}/markdown", headers=H).text
    assert "536-22-1234" not in plain and "[SSN_1]" in plain
    r = client.get(f"/api/jobs/{job_id}/files/{fid}/markdown?with_ai_note=1", headers=H)
    assert r.status_code == 200 and r.headers["x-redactyourdocs-ai-note"] == "included"
    assert r.text == ai_note.load() + "\n\n" + plain


def test_markdown_with_note_falls_back_to_text_alone(client, monkeypatch):
    job_id, fid = _done_text_job(client)
    plain = client.get(f"/api/jobs/{job_id}/files/{fid}/markdown", headers=H).text
    monkeypatch.setattr(ai_note, "load", lambda: None)
    assert client.get("/api/ai-note", headers=H).status_code == 404
    r = client.get(f"/api/jobs/{job_id}/files/{fid}/markdown?with_ai_note=1", headers=H)
    assert r.text == plain and r.headers["x-redactyourdocs-ai-note"] == "missing"


# ---------------------------------------------------------------- the copied text is checked like the file itself

def _ready_job(client, text=b"Call John Q. Public at 415-555-0198, SSN 536-22-1234."):
    files = [("files", ("notes.txt", text, "text/plain"))]
    r = client.post("/api/jobs", files=files, data={"options": json.dumps({"use_ml": False, "faces": False})}, headers=H)
    job_id = r.json()["job_id"]
    t0 = time.time()
    while time.time() - t0 < 60:
        p = client.get(f"/api/jobs/{job_id}", headers=H).json()
        if p["status"] in ("ready", "error"):
            return job_id, p
        time.sleep(0.1)
    raise AssertionError("timeout")


def _apply(client, job_id):
    assert client.post(f"/api/jobs/{job_id}/apply", headers=H).status_code == 200
    t0 = time.time()
    while time.time() - t0 < 60:
        p = client.get(f"/api/jobs/{job_id}", headers=H).json()
        if p["status"] in ("done", "error"):
            return p
        time.sleep(0.1)
    raise AssertionError("timeout")


def test_text_with_a_leftover_value_is_withheld(client, monkeypatch):
    """If the text for AI chats (rebuilt separately from the file, e.g. from OCR) still holds a removed value, it is
    not served, not zipped, and the plan says why."""
    from redactyourdocs.pipeline import text_flow

    job_id, p = _ready_job(client)
    fid = p["files"][0]["file_id"]
    real = text_flow.apply_text

    def leaky(*a, **kw):
        plan, md = real(*a, **kw)
        return plan, md + "\nSSN 536-22-1234"       # as if OCR had read the value back in

    monkeypatch.setattr(text_flow, "apply_text", leaky)
    p = _apply(client, job_id)
    f = p["files"][0]
    assert f["status"] in ("verified", "needs_review") and f["output_name"]          # the file itself is fine
    assert f["text_withheld"] and "Download the redacted file instead" in f["text_withheld"]
    for q in ("", "?with_ai_note=1"):
        r = client.get(f"/api/jobs/{job_id}/files/{fid}/markdown{q}", headers=H)
        assert r.status_code == 404 and "536-22-1234" not in r.text
    import io
    import zipfile

    z = zipfile.ZipFile(io.BytesIO(client.get(f"/api/jobs/{job_id}/download", headers=H).content))
    assert not any(n.endswith(".redacted.md") for n in z.namelist())
    assert all(b"536-22-1234" not in z.read(n) for n in z.namelist())


def test_text_of_a_withheld_file_is_not_served(client, monkeypatch):
    from redactyourdocs.pipeline import text_flow

    job_id, p = _ready_job(client)
    fid = p["files"][0]["file_id"]
    real = text_flow.apply_text

    def failed(*a, **kw):
        plan, md = real(*a, **kw)
        plan.status, plan.output_name = "failed", None          # verification failed: output withheld
        return plan, md

    monkeypatch.setattr(text_flow, "apply_text", failed)
    _apply(client, job_id)
    assert client.get(f"/api/jobs/{job_id}/files/{fid}/markdown", headers=H).status_code == 404


def test_text_is_not_served_before_redaction(client):
    job_id, p = _ready_job(client)
    fid = p["files"][0]["file_id"]
    assert client.get(f"/api/jobs/{job_id}/files/{fid}/markdown", headers=H).status_code == 409


def test_report_json_never_quotes_removed_values(client, monkeypatch):
    """report.json is in the download; a failed check's errors name the removed values, so only their count is kept."""
    import io
    import zipfile

    from redactyourdocs.models import VerifyResult
    from redactyourdocs.pipeline import text_flow

    job_id, p = _ready_job(client, b"Call John Q. Public at 415-555-0198, SSN 536-22-1234.\nSecond line, fine.")
    real = text_flow.apply_text

    def failed(*a, **kw):
        plan, md = real(*a, **kw)
        plan.verify = VerifyResult(ok=False, status="failed", checks=["text clean: no"],
                                   errors=["'536-22-1234' still present"])
        plan.status = "needs_review"   # keep the file so the zip has content besides the report
        return plan, md

    monkeypatch.setattr(text_flow, "apply_text", failed)
    _apply(client, job_id)
    z = zipfile.ZipFile(io.BytesIO(client.get(f"/api/jobs/{job_id}/download", headers=H).content))
    report = json.loads(z.read("report.json"))
    assert report["files"][0]["verification"]["errors"] == 1
    assert b"536-22-1234" not in z.read("report.json")
