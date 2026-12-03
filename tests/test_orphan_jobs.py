"""Leftover job folders (copies of uploaded documents) from a crashed or force-quit server are removed at startup."""

import os
import time
from pathlib import Path

from redactyourdocs import cli, config
from redactyourdocs.pipeline import job as jobmod

OLD = time.time() - 3600


def _job_dir(root: Path, name: str, *, old: bool) -> Path:
    d = root / name
    (d / "in").mkdir(parents=True)
    (d / "in" / "f0__tax.pdf").write_bytes(b"%PDF original document")
    if old:
        for p in (d / "in" / "f0__tax.pdf", d / "in", d):
            os.utime(p, (OLD, OLD))
    return d


def test_only_old_job_folders_are_removed(tmp_path):
    jobs = tmp_path / "jobs"
    jobs.mkdir()
    orphan = _job_dir(jobs, "a" * 32, old=True)
    fresh = _job_dir(jobs, "b" * 32, old=False)            # e.g. a batch run that is still working
    kept = _job_dir(jobs, "c" * 32, old=True)
    other = _job_dir(jobs, "not-a-job", old=True)          # never touch what this app did not create
    outside = _job_dir(tmp_path, "outside", old=True)
    link = jobs / ("d" * 32)
    link.symlink_to(outside, target_is_directory=True)     # never follow a link out of the jobs folder
    # an old folder with one recent file is still in use
    busy = _job_dir(jobs, "e" * 32, old=True)
    (busy / "out").mkdir()
    (busy / "out" / "new.pdf").write_bytes(b"x")

    removed = jobmod.purge_orphan_job_dirs(jobs, keep={"c" * 32})
    assert removed == ["a" * 32]
    assert not orphan.exists()
    for p in (fresh, kept, other, outside / "in" / "f0__tax.pdf", link, busy):
        assert p.exists(), p


def test_missing_jobs_folder_is_fine(tmp_path):
    assert jobmod.purge_orphan_job_dirs(tmp_path / "nope") == []


def test_startup_purge_skips_when_another_server_runs(tmp_path, monkeypatch):
    jobs = tmp_path / "jobs"
    orphan = _job_dir(jobs, "f" * 32, old=True)
    monkeypatch.setattr(config, "JOBS_DIR", jobs)
    runtime = tmp_path / "server.json"
    monkeypatch.setattr(config, "RUNTIME_FILE", runtime)
    # another live process (this test's parent) is the running server: its jobs are not orphans
    runtime.write_text('{"pid": %d, "url": "http://127.0.0.1:8731"}' % os.getppid())
    assert cli.purge_leftover_jobs() == [] and orphan.exists()
    # stale server.json (pid gone) or none: the leftovers go
    runtime.write_text('{"pid": 999999, "url": "http://127.0.0.1:8731"}')
    assert cli.purge_leftover_jobs() == ["f" * 32] and not orphan.exists()


def test_serve_runs_models_offline():
    env = {}
    cli._offline_model_env(env)
    assert env == {"HF_HUB_OFFLINE": "1", "HF_HUB_DISABLE_TELEMETRY": "1"}
    launcher = (Path(__file__).resolve().parent.parent / "packaging" / "mac" / "launcher.sh").read_text()
    serve_at = launcher.index('"$VENV/bin/redactyourdocs" serve')
    assert launcher.rindex("export HF_HUB_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1", 0, serve_at) > 0
