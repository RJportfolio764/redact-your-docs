"""DNS rebinding / cross-origin guard: only loopback Host and Origin values are served."""

import pytest
from fastapi.testclient import TestClient

from redactyourdocs import config
from redactyourdocs.api import app as appmod
from redactyourdocs.models import EntityType
from redactyourdocs.pseudonyms import PseudonymMap

H = {"X-RedactYourDocs-Token": appmod.TOKEN}


@pytest.fixture()
def app(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "UI_DIST", tmp_path / "no-ui")
    return appmod.create_app(ner_enabled=False, faces_enabled=False, llm_enabled=False, warm=False)


@pytest.mark.parametrize("host", ["127.0.0.1:8731", "localhost:8731", "[::1]:8731", "LOCALHOST", "127.0.0.1"])
def test_loopback_hosts_served(app, host):
    with TestClient(app, base_url=f"http://{host}") as c:
        assert c.get("/").status_code == 200
        assert c.get("/api/health", headers=H).status_code == 200


@pytest.mark.parametrize("host", ["attacker.example:8731", "attacker.example", "127.0.0.1.attacker.example:8731",
                                  "localhost.attacker.example", "127.0.0.2:8731", "0.0.0.0:8731"])
def test_rebound_host_gets_no_token(app, host):
    with TestClient(app, base_url=f"http://{host}") as c:
        r = c.get("/")
        assert r.status_code == 403
        assert appmod.TOKEN not in r.text
        assert c.get("/api/health", headers=H).status_code == 403


@pytest.mark.parametrize("host", ["", "127.0.0.1:abc", "[::1", "[::1]x", "127.0.0.1:8731:1"])
def test_malformed_host_rejected(host):
    assert not appmod.is_loopback_host(host)


def test_rebound_host_cannot_read_maps(app, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "MAPS_DIR", tmp_path / "maps")
    m = PseudonymMap(name="invented.pdf")
    m.token(EntityType.SSN, "900-12-3456")
    m.save(tmp_path / "maps")
    with TestClient(app, base_url="http://attacker.example:8731") as c:
        assert c.get("/api/maps", headers=H).status_code == 403
        r = c.post("/api/restore", headers=H, json={"text": "[SSN_1]", "map_id": m.map_id})
        assert r.status_code == 403 and "900-12-3456" not in r.text


@pytest.mark.parametrize("origin,ok", [("http://127.0.0.1:8731", True), ("http://localhost:5173", True),
                                       ("http://[::1]:8731", True), ("https://attacker.example", False),
                                       ("http://127.0.0.1.attacker.example", False), ("null", False),
                                       ("http://127.0.0.1:8731/path", False)])
def test_origin_checked(app, origin, ok):
    with TestClient(app, base_url="http://127.0.0.1:8731") as c:
        r = c.get("/api/health", headers={**H, "Origin": origin})
        assert (r.status_code == 200) is ok


def test_token_compare_rejects_wrong_and_missing(app):
    with TestClient(app, base_url="http://127.0.0.1:8731") as c:
        assert c.get("/api/health").status_code == 403
        assert c.get("/api/health", headers={"X-RedactYourDocs-Token": appmod.TOKEN[:-1]}).status_code == 403
        assert c.get("/api/health", headers={"X-RedactYourDocs-Token": "é".encode("latin-1")}).status_code == 403
