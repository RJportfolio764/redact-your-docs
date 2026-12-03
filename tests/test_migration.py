"""One-time move of the folders used under the product's former name (RedactLocal) to the current ones.

Everything here runs against a temporary HOME; the developer's real ~/Library is never touched.
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from redactyourdocs import config

ROOT = Path(__file__).resolve().parent.parent
LAUNCHER = ROOT / "packaging" / "mac" / "launcher.sh"


def _paths(home: Path):
    lib = home / "Library"
    return {
        "old_data": lib / "Application Support" / "RedactLocal",
        "old_cache": lib / "Caches" / "redactlocal",
        "new_data": lib / "Application Support" / "Redact Your Docs",
        "new_cache": lib / "Caches" / "redactyourdocs",
    }


def _make_legacy(home: Path) -> dict:
    p = _paths(home)
    (p["old_data"] / "maps").mkdir(parents=True)
    (p["old_data"] / "maps" / "abc.json").write_text('{"map": 1}')
    (p["old_data"] / "presets.json").write_text("[]")
    (p["old_data"] / "custom_patterns.yaml").write_text("# none\n")
    (p["old_data"] / "venv" / "bin").mkdir(parents=True)
    (p["old_data"] / "venv" / "bin" / "redactlocal").write_text("old")
    (p["old_data"] / "python").mkdir()
    (p["old_data"] / "bin").mkdir()
    (p["old_data"] / "bin" / "uv").write_text("uv")
    (p["old_data"] / "engine.stamp").write_text("0.2.0-old\n")
    (p["old_data"] / "models.stamp").write_text("0.2.0-old\n")
    (p["old_cache"] / "hf" / "models--x").mkdir(parents=True)
    (p["old_cache"] / "hf" / "models--x" / "weights.bin").write_bytes(b"\0" * 64)
    return p


def _check_moved(p: dict) -> None:
    assert not p["old_data"].exists() and not p["old_cache"].exists()
    assert (p["new_data"] / "maps" / "abc.json").read_text() == '{"map": 1}'
    assert (p["new_data"] / "presets.json").read_text() == "[]"
    assert (p["new_data"] / "custom_patterns.yaml").is_file()
    assert (p["new_data"] / "bin" / "uv").read_text() == "uv"
    for stale in ("venv", "python", "engine.stamp"):
        assert not (p["new_data"] / stale).exists(), stale
    assert (p["new_data"] / "models.stamp").read_text() == "migrated\n"   # forces a model check, not a fresh setup
    assert (p["new_cache"] / "hf" / "models--x" / "weights.bin").stat().st_size == 64


def test_moves_old_folders_once(tmp_path):
    p = _make_legacy(tmp_path)
    moved = config.migrate_legacy_dirs(home=tmp_path, environ={})
    assert moved == [p["new_data"], p["new_cache"]]
    _check_moved(p)
    assert config.migrate_legacy_dirs(home=tmp_path, environ={}) == []   # second run: nothing to do
    _check_moved(p)


def test_existing_new_folders_are_never_overwritten(tmp_path):
    p = _make_legacy(tmp_path)
    p["new_data"].mkdir(parents=True)
    (p["new_data"] / "presets.json").write_text('["new"]')
    p["new_cache"].mkdir(parents=True)
    assert config.migrate_legacy_dirs(home=tmp_path, environ={}) == []
    assert (p["new_data"] / "presets.json").read_text() == '["new"]'
    assert not (p["new_data"] / "maps").exists()
    assert (p["old_data"] / "maps" / "abc.json").is_file()            # old folders left exactly as they were
    assert (p["old_data"] / "venv" / "bin" / "redactlocal").is_file()
    assert (p["old_cache"] / "hf" / "models--x" / "weights.bin").is_file()


def test_env_overrides_skip_migration(tmp_path):
    p = _make_legacy(tmp_path)
    assert config.migrate_legacy_dirs(home=tmp_path, environ={"REDACTYOURDOCS_DATA": "/elsewhere"}) == [p["new_cache"]]
    assert p["old_data"].is_dir() and not p["new_data"].exists()
    p2 = _make_legacy(tmp_path / "h2")
    assert config.migrate_legacy_dirs(home=tmp_path / "h2", environ={"REDACTYOURDOCS_CACHE": "/x"}) == [p2["new_data"]]
    assert p2["old_cache"].is_dir() and not p2["new_cache"].exists()


def test_running_old_server_blocks_data_move(tmp_path, capsys):
    p = _make_legacy(tmp_path)
    (p["old_data"] / "server.json").write_text(json.dumps({"pid": os.getpid(), "url": "http://127.0.0.1:1"}))
    with pytest.raises(SystemExit):
        config.migrate_legacy_dirs(home=tmp_path, environ={"REDACTYOURDOCS_CACHE": "/x"}, stop_if_running=True)
    assert config.migrate_legacy_dirs(home=tmp_path, environ={"REDACTYOURDOCS_CACHE": "/x"}) == []
    assert "still running" in capsys.readouterr().err
    assert p["old_data"].is_dir() and not p["new_data"].exists()


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores folder permissions")
def test_errors_warn_and_leave_everything(tmp_path, capsys):
    p = _make_legacy(tmp_path)
    parent = p["old_data"].parent
    parent.chmod(0o500)   # rename inside it fails
    try:
        moved = config.migrate_legacy_dirs(home=tmp_path, environ={})
    finally:
        parent.chmod(0o700)
    assert moved == [p["new_cache"]]
    assert "could not move" in capsys.readouterr().err
    assert (p["old_data"] / "venv").is_dir() and not p["new_data"].exists()


# ---------------------------------------------------------------- the Mac launcher does the same in shell

def _run_launcher(tmp_path: Path, home: Path) -> subprocess.CompletedProcess:
    # a bundle without an engine: the launcher migrates, then stops at "This copy ... is incomplete"
    macos = tmp_path / "Fake.app" / "Contents" / "MacOS"
    macos.mkdir(parents=True, exist_ok=True)
    exe = macos / "RedactYourDocs"
    shutil.copy(LAUNCHER, exe)
    exe.chmod(0o755)
    env = {"HOME": str(home), "PATH": "/usr/bin:/bin", "REDACTYOURDOCS_LAUNCH_NO_UI": "1"}
    return subprocess.run(["/bin/sh", str(exe)], env=env, capture_output=True, text=True, timeout=60, check=False)


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS launcher")
def test_launcher_moves_old_folders(tmp_path):
    home = tmp_path / "home with spaces"
    p = _make_legacy(home)
    r = _run_launcher(tmp_path, home)
    assert r.returncode == 1, r.stdout + r.stderr          # incomplete fake bundle
    _check_moved(p)
    assert not (p["new_data"] / "launch.lock").exists()
    log = home / "Library" / "Logs" / "Redact Your Docs" / "setup.log"
    assert log.read_text().count("migrated from RedactLocal") == 1
    _run_launcher(tmp_path, home)                           # second launch: nothing more to move
    assert log.read_text().count("migrated from RedactLocal") == 1
    _check_moved(p)


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS launcher")
def test_launcher_never_overwrites_and_waits_for_old_server(tmp_path):
    home = tmp_path / "home"
    p = _make_legacy(home)
    p["new_cache"].mkdir(parents=True)
    (p["old_data"] / "server.json").write_text(json.dumps({"pid": os.getpid(), "url": "http://127.0.0.1:1"}))
    r = _run_launcher(tmp_path, home)
    assert r.returncode == 1 and "still running" in r.stderr
    assert p["old_data"].is_dir() and not p["new_data"].exists()      # nothing created while the old app runs
    assert (p["old_cache"] / "hf").is_dir() and list(p["new_cache"].iterdir()) == []
