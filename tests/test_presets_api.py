"""Presets and custom-pattern endpoints, plus the new replacement styles over the HTTP API."""

import json

import pytest
from fastapi.testclient import TestClient

from redactyourdocs import config, presets
from redactyourdocs.api import app as appmod
from redactyourdocs.detect import custom

H = {"X-RedactYourDocs-Token": appmod.TOKEN}


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "PRESETS_FILE", tmp_path / "presets.json")
    monkeypatch.setattr(config, "CUSTOM_PATTERNS_FILE", tmp_path / "custom_patterns.yaml")
    custom._cache.clear()
    app = appmod.create_app(ner_enabled=False, faces_enabled=False, llm_enabled=False, warm=False)
    with TestClient(app, base_url="http://127.0.0.1:8731") as c:
        yield c


def test_presets_crud(client, tmp_path):
    r = client.get("/api/presets", headers=H)
    assert r.status_code == 200
    builtin = [p for p in r.json() if p["builtin"]]
    assert [p["name"] for p in builtin] == ["Tax return for AI"]
    tax = builtin[0]["options"]
    assert tax["replacement_style"] == "pseudonym" and tax["propagate"] is True and len(tax["categories"]) == 11
    assert tax["profile"] == "tax"

    opts = {"replacement_style": "fake", "categories": ["names", "ids"], "propagate": False, "use_ml": False}
    r = client.post("/api/presets", json={"name": "  Fake names only ", "options": opts}, headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["name"] == "Fake names only" and r.json()["options"]["replacement_style"] == "fake"
    names = [p["name"] for p in client.get("/api/presets", headers=H).json()]
    assert names == ["Tax return for AI", "Fake names only"]
    # stored locally with owner-only permissions
    pfile = tmp_path / "presets.json"
    assert oct(pfile.stat().st_mode & 0o777) == "0o600"
    assert json.loads(pfile.read_text())["presets"]["Fake names only"]["categories"] == ["names", "ids"]
    # overwrite (case-insensitive) keeps one entry
    r = client.post("/api/presets", json={"name": "fake NAMES only", "options": {**opts, "propagate": True}}, headers=H)
    assert r.status_code == 200
    saved = [p for p in client.get("/api/presets", headers=H).json() if not p["builtin"]]
    assert len(saved) == 1 and saved[0]["options"]["propagate"] is True
    # validation
    assert client.post("/api/presets", json={"name": "", "options": opts}, headers=H).status_code == 400
    assert client.post("/api/presets", json={"name": "Tax return for AI", "options": opts}, headers=H).status_code == 400
    # the old built-in name stays reserved too
    assert client.post("/api/presets", json={"name": "Tax return for LLM", "options": opts}, headers=H).status_code == 400
    assert client.post("/api/presets", json={"name": "x", "options": {"replacement_style": "nope"}}, headers=H).status_code == 422
    # delete
    assert client.delete("/api/presets/Tax%20return%20for%20AI", headers=H).status_code == 400
    assert client.delete("/api/presets/Tax%20return%20for%20LLM", headers=H).status_code == 400
    assert client.delete("/api/presets/nothing", headers=H).status_code == 404
    assert client.delete("/api/presets/fake%20NAMES%20only", headers=H).json()["deleted"] is True
    assert all(p["builtin"] for p in client.get("/api/presets", headers=H).json())
    # the CLI helper resolves built-ins and saved presets by name, case-insensitively
    assert presets.get_preset("tax RETURN for ai").profile == "tax"
    # backwards-compatible alias: the old built-in name still resolves (CLI --preset "Tax return for LLM")
    assert presets.get_preset("Tax return for LLM") == presets.get_preset("Tax return for AI")
    assert presets.get_preset(" tax return for llm ").profile == "tax"
    assert presets.get_preset("missing") is None
    assert client.get("/api/presets").status_code == 403


def test_custom_patterns_endpoints(client, tmp_path):
    r = client.get("/api/custom-patterns", headers=H)
    assert r.status_code == 200
    body = r.json()
    assert body["patterns"] == [] and body["errors"] == [] and "name:" in body["yaml"]
    assert body["path"].endswith("custom_patterns.yaml")

    bad = "- name: broken\n  regex: '('\n- name: ok\n  regex: 'OK-\\\\d{3}'\n"
    r = client.put("/api/custom-patterns", json={"yaml": bad}, headers=H)
    assert r.status_code == 400
    assert any("regex error" in e for e in r.json()["detail"])
    assert not (tmp_path / "custom_patterns.yaml").exists()         # nothing written when invalid

    good = "- name: order id\n  regex: 'ORD-\\d{6}'\n  context_words: [order]\n  score: 0.7\n  category: ids\n"
    r = client.put("/api/custom-patterns", json={"yaml": good}, headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["patterns"][0]["name"] == "order id" and r.json()["errors"] == []
    assert (tmp_path / "custom_patterns.yaml").read_text() == good
    assert client.get("/api/custom-patterns", headers=H).json()["patterns"][0]["category"] == "ids"

    # the pattern is live for scrubbing: token named after the pattern, restorable
    r = client.post("/api/scrub", json={"text": "Your order ORD-123456 shipped.", "options": {"use_ml": False}}, headers=H)
    assert r.status_code == 200, r.text
    j = r.json()
    assert "ORD-123456" not in j["text"] and "[ORDER_ID_1]" in j["text"]
    assert any(f["type"] == "CUSTOM" and "order id" in f["reasons"] and f["score"] == 0.9 for f in j["findings"])
    r2 = client.post("/api/restore", json={"text": j["text"], "map_id": j["map_id"]}, headers=H)
    assert r2.json()["text"] == "Your order ORD-123456 shipped."
    client.delete(f"/api/maps/{j['map_id']}", headers=H)


def test_fake_and_mask_styles_over_the_api(client):
    text = "John Q. Public, SSN 536-22-1234, phone 415-555-0198, mail john.public@example.com"
    r = client.post("/api/scrub", json={"text": text, "options": {"use_ml": False, "replacement_style": "fake"}}, headers=H)
    assert r.status_code == 200, r.text
    j = r.json()
    assert "536-22-1234" not in j["text"] and "415-555-0198" not in j["text"] and "john.public@example.com" not in j["text"]
    assert "[SSN_1]" not in j["text"]
    fake_ssn = next(k for k, v in j["pseudonyms"].items() if v == "536-22-1234")
    assert fake_ssn.startswith("9") and fake_ssn in j["text"]
    r2 = client.post("/api/restore", json={"text": j["text"], "map_id": j["map_id"]}, headers=H)
    assert "536-22-1234" in r2.json()["text"] and "john.public@example.com" in r2.json()["text"]
    client.delete(f"/api/maps/{j['map_id']}", headers=H)

    r = client.post("/api/scrub", json={"text": text, "options": {"use_ml": False, "replacement_style": "mask"}}, headers=H)
    assert r.status_code == 200
    assert "***-**-1234" in r.json()["text"] and "***-***-0198" in r.json()["text"] and "[EMAIL]" in r.json()["text"]
    client.delete(f"/api/maps/{r.json()['map_id']}", headers=H)

    # bad style names are rejected up front
    assert client.post("/api/scrub", json={"text": text, "options": {"replacement_style": "sparkles"}}, headers=H).status_code == 422


def test_job_patch_style_validation_and_fake_job(client, fixtures):
    d, _ = fixtures
    files = [("files", ("notes.txt", b"Call John Q. Public at 415-555-0198, SSN 536-22-1234.", "text/plain"))]
    r = client.post("/api/jobs", files=files, data={"options": json.dumps({"use_ml": False, "faces": False, "replacement_style": "fake"})}, headers=H)
    assert r.status_code == 200, r.text
    job_id = r.json()["job_id"]
    import time
    for _ in range(300):
        p = client.get(f"/api/jobs/{job_id}", headers=H).json()
        if p["status"] in ("ready", "error"):
            break
        time.sleep(0.2)
    assert p["status"] == "ready", p
    assert client.patch(f"/api/jobs/{job_id}/findings", json={"replacement_style": "nope"}, headers=H).status_code == 400
    assert client.patch(f"/api/jobs/{job_id}/findings", json={"replacement_style": "mask"}, headers=H).status_code == 200
    assert client.patch(f"/api/jobs/{job_id}/findings", json={"replacement_style": "fake"}, headers=H).status_code == 200
    assert client.post(f"/api/jobs/{job_id}/apply", headers=H).status_code == 200
    for _ in range(300):
        p = client.get(f"/api/jobs/{job_id}", headers=H).json()
        if p["status"] in ("done", "error"):
            break
        time.sleep(0.2)
    assert p["status"] == "done", p
    f = p["files"][0]
    assert f["status"] == "verified", f["verify"]
    fake_ssn = next(k for k, v in p["pseudonyms"].items() if v == "536-22-1234")
    assert fake_ssn.startswith("9")
    out = client.get(f"/api/jobs/{job_id}/download", params={"file_id": f["file_id"]}, headers=H)
    assert out.status_code == 200
    body = out.content.decode()
    assert "536-22-1234" not in body and fake_ssn in body and "415-555-0198" not in body   # (names need the ML model)
    client.delete(f"/api/jobs/{job_id}", headers=H)
