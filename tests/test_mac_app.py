"""packaging/mac/build_app.sh: bundle layout, Info.plist, engine contents, launcher syntax."""

import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from redactyourdocs import config

ROOT = Path(__file__).resolve().parent.parent
pytestmark = pytest.mark.skipif(sys.platform != "darwin" or not shutil.which("plutil"), reason="macOS only")


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    out = tmp_path_factory.mktemp("build") / "out dir with spaces"
    subprocess.run(["sh", str(ROOT / "packaging" / "mac" / "build_app.sh"), str(out)], check=True,
                   capture_output=True, text=True)
    return out / "Redact Your Docs.app"


def test_bundle_layout(app):
    c = app / "Contents"
    info = plistlib.loads((c / "Info.plist").read_bytes())
    assert info["CFBundleExecutable"] == "RedactYourDocs"
    assert info["CFBundleIdentifier"] == "io.github.redactyourdocs"
    assert info["CFBundleShortVersionString"] == info["CFBundleVersion"] == config.VERSION
    assert info["NSHighResolutionCapable"] is True and info["LSMinimumSystemVersion"]
    launcher = c / "MacOS" / "RedactYourDocs"
    assert launcher.stat().st_mode & 0o111
    subprocess.run(["sh", "-n", str(launcher)], check=True)
    assert (c / "Resources" / "RedactYourDocs.icns").stat().st_size > 1000


def test_engine_contents(app):
    engine = app / "Contents" / "Resources" / "engine"
    for name in ("pyproject.toml", "uv.lock", "README.md", "LICENSE", "PASTE-INTO-YOUR-AI.md", "ui/dist/index.html",
                 "src/redactyourdocs/cli.py"):
        assert (engine / name).is_file(), name
    assert (engine / "ENGINE_ID").read_text().startswith(config.VERSION + "-")
    names = {p.name for p in engine.rglob("*")}
    for junk in ("tests", "__pycache__", ".venv", "node_modules", ".DS_Store"):
        assert junk not in names, junk
    assert not any(n.endswith(".pyc") for n in names)


def test_shell_scripts_brace_variables_before_non_ascii():
    """`"$VAR…"` breaks bash/sh in a UTF-8 locale: the first byte of "…" is read as part of the name, and with
    `set -u` the launcher dies ("VAR\\xe2: unbound variable"). Write `${VAR}…` instead."""
    import re

    bad = re.compile(rb"\$[A-Za-z_][A-Za-z0-9_]*[\x80-\xff]")
    scripts = [ROOT / "packaging" / "mac" / "launcher.sh", ROOT / "packaging" / "mac" / "build_app.sh",
               ROOT / "Start Redact Your Docs.command", *sorted((ROOT / "scripts").glob("*.sh"))]
    hits = [f"{p.name}:{n}" for p in scripts for n, line in enumerate(p.read_bytes().splitlines(), 1)
            if bad.search(line)]
    assert not hits, hits


def test_release_zip_has_stable_copy_and_paste_note(tmp_path):
    """make_release.sh: versioned zip + identical RedactYourDocs-mac.zip (for releases/latest/download links), both
    with a .sha256, and "Paste this into your AI first.txt" (plain text: three steps, then the part of
    PASTE-INTO-YOUR-AI.md below its ---) next to the app inside the zip instead of the .md."""
    import zipfile

    from redactyourdocs import ai_note

    out = tmp_path / "out"
    subprocess.run(["bash", str(ROOT / "scripts" / "make_release.sh"), str(out)], check=True, capture_output=True,
                   text=True)
    versioned = out / f"RedactYourDocs-{config.VERSION}-mac.zip"
    stable = out / "RedactYourDocs-mac.zip"
    assert versioned.read_bytes() == stable.read_bytes()
    for z in (versioned, stable):
        digest, name = (z.parent / (z.name + ".sha256")).read_text().split()
        assert name == z.name and len(digest) == 64
    folder = f"RedactYourDocs-{config.VERSION}/"
    with zipfile.ZipFile(stable) as zf:
        names = set(zf.namelist())
        howto = zf.read(folder + "How to open Redact Your Docs.txt").decode()
        paste = zf.read(folder + "Paste this into your AI first.txt").decode()
    assert folder + "PASTE-INTO-YOUR-AI.md" not in names
    assert folder + "Redact Your Docs.app/Contents/MacOS/RedactYourDocs" in names
    # the note for the AI, after the steps for people; not the human preamble of the .md
    assert paste.startswith("Paste this into your AI first")
    assert "Cmd+A" in paste and "Include instructions for the AI" in paste
    assert paste.rstrip().endswith(ai_note.load().rstrip())
    # plain-words opening steps (apostrophes must survive the shell)
    for phrase in ("About This Mac", "Apple M1", "Applications", "Done", "Move to Trash", "Privacy & Security",
                   "Open Anyway", "Touch ID", "NO Dock icon", "That's normal", "allow notifications", "20 minutes",
                   "opens by itself", "Quit", "see the Redact Your Docs website"):
        assert phrase in howto, phrase
    assert "PASTE-INTO-YOUR-AI.md" not in howto
    notes = (out / "release-notes.md").read_text()
    assert "RedactYourDocs-mac.zip" in notes and "Paste this into your AI first.txt" in notes


def _fake_bundle(tmp_path: Path) -> Path:
    """A bundle whose engine looks complete enough to get past the launcher's checks (nothing is installed)."""
    contents = tmp_path / "Fake.app" / "Contents"
    (contents / "MacOS").mkdir(parents=True)
    (contents / "Resources" / "engine" / "ui" / "dist").mkdir(parents=True)
    (contents / "Resources" / "engine" / "pyproject.toml").write_text("")
    (contents / "Resources" / "engine" / "ui" / "dist" / "index.html").write_text("")
    exe = contents / "MacOS" / "RedactYourDocs"
    shutil.copy(ROOT / "packaging" / "mac" / "launcher.sh", exe)
    exe.chmod(0o755)
    return exe


@pytest.mark.parametrize("setting_up", [True, False])
def test_second_double_click_while_first_launch_runs(tmp_path, setting_up):
    """A second launch while the first one holds the lock only says so; during first-time setup the message says it
    is still setting up and the browser opens by itself."""
    import os

    exe = _fake_bundle(tmp_path)
    data = tmp_path / "data"
    lock = data / "launch.lock"
    lock.mkdir(parents=True)
    (lock / "pid").write_text(str(os.getpid()))            # a live process holds the lock
    if setting_up:
        (lock / "setup").write_text("")
    env = {"HOME": str(tmp_path / "home"), "PATH": "/usr/bin:/bin", "REDACTYOURDOCS_LAUNCH_NO_UI": "1",
           "REDACTYOURDOCS_DATA": str(data), "REDACTYOURDOCS_CACHE": str(tmp_path / "cache"),
           "REDACTYOURDOCS_LOG_DIR": str(tmp_path / "logs")}
    r = subprocess.run(["/bin/sh", str(exe)], env=env, capture_output=True, text=True, timeout=60, check=False)
    assert r.returncode == 0, r.stdout + r.stderr
    if setting_up:
        assert "Redact Your Docs is still setting up. Your browser will open by itself when it's ready." in r.stdout
    else:
        assert "already starting" in r.stdout and "still setting up" not in r.stdout
    assert lock.is_dir() and (lock / "pid").read_text() == str(os.getpid())   # the other launcher's lock is untouched


def test_launcher_texts_for_first_run_and_failures():
    text = (ROOT / "packaging" / "mac" / "launcher.sh").read_text()
    for phrase in ("No window and no Dock icon appear", "that's normal", "allow notifications",
                   "Don't open the app again", "up to 20 minutes", "Your browser opens by itself",
                   "it continues where it stopped", "click Show log and send it to the person who shared the app"):
        assert phrase in text, phrase
