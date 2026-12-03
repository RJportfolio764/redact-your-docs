"""Upload size limits (per file and per job) and pinned model downloads."""

import hashlib

import pytest
from fastapi.testclient import TestClient

from redactyourdocs import config, setup_models
from redactyourdocs.api import app as appmod

H = {"X-RedactYourDocs-Token": appmod.TOKEN}


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setattr(config, "MAX_UPLOAD_BYTES", 3 * 1024 * 1024)
    monkeypatch.setattr(config, "MAX_JOB_BYTES", 5 * 1024 * 1024)
    app = appmod.create_app(ner_enabled=False, faces_enabled=False, llm_enabled=False, warm=False)
    with TestClient(app, base_url="http://127.0.0.1:8731") as c:
        yield c


def _txt(n: int) -> bytes:
    return (b"invented text line\n" * (n // 19 + 1))[:n]


def test_file_over_limit_rejected(client):
    r = client.post("/api/jobs", headers=H, files=[("files", ("big.txt", _txt(3 * 1024 * 1024 + 1), "text/plain"))])
    assert r.status_code == 413 and "too large" in r.text


def test_job_total_over_limit_rejected(client):
    files = [("files", (f"f{i}.txt", _txt(2 * 1024 * 1024), "text/plain")) for i in range(3)]
    r = client.post("/api/jobs", headers=H, files=files)
    assert r.status_code == 413 and "per job" in r.text


def test_within_limits_accepted(client):
    files = [("files", (f"f{i}.txt", _txt(2 * 1024 * 1024), "text/plain")) for i in range(2)]
    r = client.post("/api/jobs", headers=H, files=files)
    assert r.status_code == 200 and r.json()["job_id"]
    client.delete(f"/api/jobs/{r.json()['job_id']}", headers=H)


def test_default_models_are_pinned():
    assert config.GLINER_REVISION and len(config.GLINER_REVISION) == 40
    assert "/main/" not in config.YUNET_URL and "media.githubusercontent.com" in config.YUNET_URL
    assert len(config.YUNET_SHA256) == 64


def _fake_download(content: bytes):
    def fetch(url, dest):
        with open(dest, "wb") as fh:
            fh.write(content)
    return fetch


def test_yunet_bad_download_never_installed(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "MODELS_DIR", tmp_path)
    monkeypatch.setattr(config, "YUNET_FILE", tmp_path / "yunet.onnx")
    monkeypatch.setattr(config, "YUNET_SHA256", hashlib.sha256(b"good model").hexdigest())
    monkeypatch.setattr(setup_models.urllib.request, "urlretrieve", _fake_download(b"tampered"))
    with pytest.raises(SystemExit, match="checksum mismatch"):
        setup_models.download_yunet()
    assert not (tmp_path / "yunet.onnx").exists() and not (tmp_path / "yunet.part").exists()


def test_yunet_stale_file_replaced(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "MODELS_DIR", tmp_path)
    monkeypatch.setattr(config, "YUNET_FILE", tmp_path / "yunet.onnx")
    monkeypatch.setattr(config, "YUNET_SHA256", hashlib.sha256(b"good model").hexdigest())
    (tmp_path / "yunet.onnx").write_bytes(b"version https://git-lfs.github.com/spec/v1\n")   # an LFS pointer
    monkeypatch.setattr(setup_models.urllib.request, "urlretrieve", _fake_download(b"good model"))
    setup_models.download_yunet()
    assert (tmp_path / "yunet.onnx").read_bytes() == b"good model"
