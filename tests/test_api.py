"""API flow: upload → poll → patch → apply → download; token guard; traversal."""

import io
import json
import time
import zipfile

import pytest
from fastapi.testclient import TestClient

from redactyourdocs.api import app as appmod


@pytest.fixture(scope="module")
def client():
    app = appmod.create_app(ner_enabled=False, faces_enabled=False, warm=False)
    with TestClient(app, base_url="http://127.0.0.1:8731") as c:
        yield c


H = {"X-RedactYourDocs-Token": appmod.TOKEN}


def wait(client, job_id, until=("ready", "done", "error"), timeout=120):
    t0 = time.time()
    while time.time() - t0 < timeout:
        p = client.get(f"/api/jobs/{job_id}", headers=H).json()
        if p["status"] in until:
            return p
        time.sleep(0.2)
    raise AssertionError("timeout")


def test_token_required(client):
    assert client.get("/api/health").status_code == 403
    assert client.get("/api/health", headers=H).status_code == 200


def test_full_flow(client, fixtures):
    d, planted = fixtures
    files = [("files", ("w2.pdf", (d / "w2.pdf").read_bytes(), "application/pdf")),
             ("files", ("notes.txt", b"Call John Q. Public at 415-555-0198, SSN 536-22-1234.", "text/plain"))]
    opts = {"use_ml": False, "faces": False}
    r = client.post("/api/jobs", files=files, data={"options": json.dumps(opts)}, headers=H)
    assert r.status_code == 200, r.text
    job_id = r.json()["job_id"]
    p = wait(client, job_id)
    assert p["status"] == "ready", p
    assert len(p["files"]) == 2
    pdf = p["files"][0]
    assert pdf["is_tax_form"] and any(f["type"] == "SSN" for f in pdf["findings"])
    # preview served, traversal blocked
    assert client.get(pdf["pages"][0]["preview_url"], headers=H).status_code == 200
    assert client.get(f"/api/jobs/{job_id}/files/../../pages/0.png", headers=H).status_code in (404, 403, 400)
    # untick phones, keep a term, then toggle one finding
    p = client.patch(f"/api/jobs/{job_id}/findings", json={"categories": ["names", "ids", "financial", "addresses", "emails"],
                                                           "allow_terms": ["Acme Widgets Inc"]}, headers=H).json()
    txt = p["files"][1]
    assert all(not f["enabled"] for f in txt["findings"] if f["category"] == "phones")
    assert not any(f["text"] == "Acme Widgets Inc" for f in p["files"][0]["findings"])
    ssn = [f for f in txt["findings"] if f["type"] == "SSN"][0]
    p = client.patch(f"/api/jobs/{job_id}/findings", json={"set": [{"id": ssn["id"], "enabled": False}]}, headers=H).json()
    assert not [f for f in p["files"][1]["findings"] if f["id"] == ssn["id"]][0]["enabled"]
    p = client.patch(f"/api/jobs/{job_id}/findings", json={"set": [{"id": ssn["id"], "enabled": True}]}, headers=H).json()
    # manual box on the pdf
    p = client.patch(f"/api/jobs/{job_id}/findings", json={"add": [{"file_id": pdf["file_id"], "type": "CUSTOM", "text": "manual",
                                                                   "boxes": [{"page": 0, "x0": 40, "y0": 395, "x1": 300, "y1": 416}]}]}, headers=H).json()
    assert any("manual" in f["sources"] for f in p["files"][0]["findings"])
    # apply
    assert client.post(f"/api/jobs/{job_id}/apply", headers=H).status_code == 200
    p = wait(client, job_id, until=("done", "error"))
    assert p["status"] == "done", p
    assert p["files"][0]["status"] in ("verified", "needs_review"), p["files"][0]["verify"]
    assert p["files"][1]["status"] in ("verified", "needs_review")
    md = client.get(f"/api/jobs/{job_id}/files/{pdf['file_id']}/markdown", headers=H).text
    assert "536-22-1234" not in md and "[SSN_1]" in md
    z = client.get(f"/api/jobs/{job_id}/download", headers=H)
    assert z.status_code == 200
    names = zipfile.ZipFile(io.BytesIO(z.content)).namelist()
    assert "w2.redacted.pdf" in names and "report.json" in names and "w2.redacted.md" in names
    assert not any(n.endswith("map.json") for n in names)
    assert p["pseudonyms"]  # shown in the UI only
    one = client.get(f"/api/jobs/{job_id}/download", params={"file_id": pdf["file_id"]}, headers=H)
    assert one.status_code == 200 and one.content.startswith(b"%PDF")
    assert client.delete(f"/api/jobs/{job_id}", headers=H).json()["deleted"]
    assert client.get(f"/api/jobs/{job_id}", headers=H).status_code == 404


def test_scrub_restore(client):
    r = client.post("/api/scrub", json={"text": "Mail john.public@example.com, SSN 536-22-1234.", "options": {"use_ml": False}}, headers=H)
    assert r.status_code == 200, r.text
    j = r.json()
    assert "[EMAIL_1]" in j["text"] and "[SSN_1]" in j["text"]
    r2 = client.post("/api/restore", json={"text": "Reply to [EMAIL_1] about [SSN_1].", "map_id": j["map_id"]}, headers=H)
    assert "john.public@example.com" in r2.json()["text"] and "536-22-1234" in r2.json()["text"]
    assert any(m["map_id"] == j["map_id"] for m in client.get("/api/maps", headers=H).json())
    assert client.delete(f"/api/maps/{j['map_id']}", headers=H).json()["deleted"]


def test_unsupported_file_gets_plain_english_reason(client):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("inside.txt", "hello")
    files = [("files", ("archive.zip", buf.getvalue(), "application/zip")),
             ("files", ("notes.txt", b"Call 415-555-0198.", "text/plain"))]
    r = client.post("/api/jobs", files=files, data={"options": json.dumps({"use_ml": False, "faces": False})}, headers=H)
    assert r.status_code == 200, r.text
    job_id = r.json()["job_id"]
    p = wait(client, job_id)
    bad = p["files"][0]
    assert bad["status"] == "failed"
    assert "cannot read .zip files" in bad["warnings"][0] and "Unzip it first" in bad["warnings"][0]
    # the readable file still works, and applying the job skips the unreadable one
    assert client.post(f"/api/jobs/{job_id}/apply", headers=H).status_code == 200
    p = wait(client, job_id, until=("done", "error"))
    assert p["status"] == "done" and p["files"][1]["status"] == "verified", p
