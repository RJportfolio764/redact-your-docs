"""POST /api/quit, the server.json runtime file the Mac app uses for single-instance, and the UI_DIST override."""

import json
import os
import re
import socket
import stat
import subprocess
import sys
import time
import tomllib
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from redactyourdocs import cli, config
from redactyourdocs.api import app as appmod

ROOT = Path(__file__).resolve().parent.parent
H = {"X-RedactYourDocs-Token": appmod.TOKEN}


@pytest.fixture()
def app():
    return appmod.create_app(ner_enabled=False, faces_enabled=False, llm_enabled=False, warm=False)


def test_quit_requires_token(app):
    calls = []
    app.state.on_quit = lambda: calls.append(1)
    with TestClient(app, base_url="http://127.0.0.1:8731") as c:
        assert c.post("/api/quit").status_code == 403
        assert c.post("/api/quit", headers={"X-RedactYourDocs-Token": "wrong"}).status_code == 403
        assert c.post("/api/quit", headers={**H, "Origin": "http://evil.example"}).status_code == 403
        assert app.state.quit_requested is False and calls == []
        r = c.post("/api/quit", headers=H)
        assert r.status_code == 200 and r.json() == {"stopping": True}
    assert app.state.quit_requested is True
    assert calls == [1]


def test_quit_without_server_hook(app):
    with TestClient(app, base_url="http://127.0.0.1:8731") as c:
        r = c.post("/api/quit", headers=H)
    assert r.json() == {"stopping": False}
    assert app.state.quit_requested is True


def test_runtime_file_written_and_removed(tmp_path):
    path = tmp_path / "server.json"
    cli.write_runtime_file("http://127.0.0.1:8740", 8740, path)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    info = cli.read_runtime_file(path)
    assert info["pid"] == os.getpid() and info["url"] == "http://127.0.0.1:8740" and info["port"] == 8740
    assert info["version"] == config.VERSION
    assert [p.name for p in tmp_path.iterdir()] == ["server.json"]  # no temp file left behind
    assert cli.remove_runtime_file(path) is True
    assert not path.exists()
    assert cli.remove_runtime_file(path) is False


def test_runtime_file_of_another_process_is_kept(tmp_path):
    path = tmp_path / "server.json"
    path.write_text(json.dumps({"pid": os.getpid() + 100000, "url": "http://127.0.0.1:8731"}))
    assert cli.remove_runtime_file(path) is False
    assert path.exists()
    path.write_text("not json")
    assert cli.read_runtime_file(path) is None


def test_version_matches_pyproject():
    meta = tomllib.loads((ROOT / "pyproject.toml").read_text())
    assert meta["project"]["version"] == config.VERSION


def test_ui_dist_env_override(tmp_path):
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "REDACTYOURDOCS_UI_DIST": str(tmp_path / "my ui")}
    code = "from redactyourdocs import config; print(config.UI_DIST)"
    out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True).stdout
    assert out.strip() == str(tmp_path / "my ui")
    env.pop("REDACTYOURDOCS_UI_DIST")
    out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True).stdout
    assert Path(out.strip()) == ROOT / "ui" / "dist"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.mark.slow
def test_serve_writes_runtime_file_and_quits(tmp_path):
    """Real `redactyourdocs serve`: server.json appears once it listens, POST /api/quit stops it and removes the file."""
    data = tmp_path / "data"
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "REDACTYOURDOCS_DATA": str(data),
           "REDACTYOURDOCS_CACHE": str(tmp_path / "cache")}
    port = _free_port()
    proc = subprocess.Popen(
        [sys.executable, "-m", "redactyourdocs.cli", "serve", "--no-browser", "--no-ml", "--no-faces", "--no-llm",
         "--port", str(port)], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    runtime = data / "server.json"
    try:
        deadline = time.time() + 90
        while not runtime.exists():
            assert proc.poll() is None, proc.stdout.read().decode(errors="replace")
            assert time.time() < deadline, "server.json never appeared"
            time.sleep(0.1)
        info = json.loads(runtime.read_text())
        assert info["pid"] == proc.pid and info["url"] == f"http://127.0.0.1:{port}"
        assert stat.S_IMODE(runtime.stat().st_mode) == 0o600
        with httpx.Client(base_url=info["url"], trust_env=False, timeout=10) as c:
            html = c.get("/").text
            token = re.search(r'name="redactyourdocs-token" content="([^"]+)"', html).group(1)
            assert c.post("/api/quit").status_code == 403
            assert proc.poll() is None
            r = c.post("/api/quit", headers={"X-RedactYourDocs-Token": token})
            assert r.status_code == 200 and r.json() == {"stopping": True}
        assert proc.wait(timeout=30) == 0
        assert not runtime.exists()
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
