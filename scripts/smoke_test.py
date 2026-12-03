"""End-to-end smoke test: start the real server, redact an invented W-2 over HTTP, prove the SSN is gone.

    uv run python scripts/smoke_test.py            # exit 0 = pass, 1 = fail

What it does, in order:
  1. makes throw-away data / cache / jobs folders (REDACTYOURDOCS_DATA, REDACTYOURDOCS_CACHE, REDACTYOURDOCS_JOBS), so your
     real presets, restore maps and models are never touched;
  2. writes an invented W-2 PDF with tests/fixtures/gen_pdf.py (planted SSN 536-22-1234, nothing real);
  3. starts `redactyourdocs serve --no-browser --no-ml --no-faces --no-llm` on a free 127.0.0.1 port;
  4. reads the per-run API token from the served index.html, uploads the PDF with use_ml off (no 1.2 GB model
     needed, so it runs in CI), applies the redactions and waits for verification;
  5. checks that verification passed, then downloads the output and checks the SSN is in neither its text nor its
     raw bytes;
  6. stops the server and deletes the temp folders.

Only the standard library and PyMuPDF (already a dependency) are used. Nothing leaves 127.0.0.1.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SSN = "536-22-1234"                 # planted by tests/fixtures/gen_pdf.py (invented)
SSN_FORMS = (SSN, SSN.replace("-", ""), SSN.replace("-", " "))
EIN = "94-1234567"                  # also planted; the tax profile must catch it without the ML model
START_TIMEOUT = 180                 # first start on a cold CI runner imports a lot
JOB_TIMEOUT = 300

# Never route loopback traffic through a proxy (CI runners and corporate Macs sometimes set one).
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class SmokeFailure(Exception):
    pass


def step(msg: str) -> None:
    print(f"  - {msg}", flush=True)


def check(cond: bool, msg: str) -> None:
    if not cond:
        raise SmokeFailure(msg)
    print(f"    ok: {msg}", flush=True)


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def http(method: str, url: str, *, token: str | None = None, body: bytes | None = None,
         content_type: str | None = None, timeout: float = 60) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=body, method=method)
    if token:
        req.add_header("X-RedactYourDocs-Token", token)
    if content_type:
        req.add_header("Content-Type", content_type)
    try:
        with OPENER.open(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def multipart(fields: dict[str, str], files: list[tuple[str, str, bytes, str]]) -> tuple[bytes, str]:
    boundary = f"----redactyourdocs-smoke-{uuid.uuid4().hex}"
    out = bytearray()
    for name, value in fields.items():
        out += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n").encode()
    for field, filename, data, ctype in files:
        out += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{field}\"; filename=\"{filename}\"\r\n"
                f"Content-Type: {ctype}\r\n\r\n").encode()
        out += data + b"\r\n"
    out += f"--{boundary}--\r\n".encode()
    return bytes(out), f"multipart/form-data; boundary={boundary}"


def server_command(port: int) -> list[str]:
    flags = ["serve", "--port", str(port), "--no-browser", "--no-ml", "--no-faces", "--no-llm"]
    exe = Path(sys.executable).parent / "redactyourdocs"     # the real console script, when run via `uv run`
    if exe.exists():
        return [str(exe), *flags]
    return [sys.executable, "-c", "import sys; from redactyourdocs.cli import main; sys.exit(main())", *flags]


def wait_for_server(proc: subprocess.Popen, base: str) -> str:
    """Poll / until the server answers; return the HTML."""
    deadline = time.time() + START_TIMEOUT
    while time.time() < deadline:
        if proc.poll() is not None:
            raise SmokeFailure(f"server exited early with code {proc.returncode}")
        try:
            status, body = http("GET", base + "/", timeout=5)
            if status == 200:
                return body.decode("utf-8", "replace")
        except (urllib.error.URLError, ConnectionError, TimeoutError, OSError):
            pass
        time.sleep(0.5)
    raise SmokeFailure(f"server did not answer on {base} within {START_TIMEOUT}s")


def wait_job(base: str, token: str, job_id: str, until: tuple[str, ...]) -> dict:
    deadline = time.time() + JOB_TIMEOUT
    last = None
    while time.time() < deadline:
        status, body = http("GET", f"{base}/api/jobs/{job_id}", token=token)
        if status != 200:
            raise SmokeFailure(f"GET job returned HTTP {status}: {body[:300]!r}")
        plan = json.loads(body)
        if plan["status"] != last:
            step(f"job status: {plan['status']}")
            last = plan["status"]
        if plan["status"] in until:
            return plan
        time.sleep(0.5)
    raise SmokeFailure(f"job {job_id} did not reach {until} within {JOB_TIMEOUT}s (last status: {last})")


def stop_server(proc: subprocess.Popen) -> int | None:
    if proc.poll() is not None:
        return proc.returncode
    try:
        os.killpg(proc.pid, signal.SIGINT)          # what Ctrl-C does: uvicorn shuts down cleanly
        return proc.wait(timeout=20)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.wait(timeout=10)
        return None
    except ProcessLookupError:
        return proc.wait(timeout=10)


def run(tmp: Path, log_path: Path) -> None:
    env = dict(os.environ)
    env.update(REDACTYOURDOCS_DATA=str(tmp / "data"), REDACTYOURDOCS_CACHE=str(tmp / "cache"),
               REDACTYOURDOCS_JOBS=str(tmp / "jobs"), HF_HUB_OFFLINE="1", PYTHONUNBUFFERED="1")
    # import from src/ directly, like pytest does: on iCloud-synced folders macOS can hide the editable .pth
    env["PYTHONPATH"] = os.pathsep.join(p for p in (str(REPO / "src"), env.get("PYTHONPATH", "")) if p)
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy"):
        env.pop(k, None)

    step("writing an invented W-2 with tests/fixtures/gen_pdf.py")
    sys.path.insert(0, str(REPO / "tests"))
    from fixtures.gen_pdf import make_w2

    pdf = tmp / "w2.pdf"
    planted = make_w2(pdf)
    check(SSN in planted.secrets and pdf.stat().st_size > 0, f"fixture written ({pdf.stat().st_size} bytes, SSN planted)")

    port = free_port()
    base = f"http://127.0.0.1:{port}"
    cmd = server_command(port)
    step(f"starting: redactyourdocs {' '.join(cmd[cmd.index('serve'):])}")
    with open(log_path, "wb") as log:
        proc = subprocess.Popen(cmd, cwd=REPO, env=env, stdout=log, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, start_new_session=True)
    try:
        t0 = time.time()
        html = wait_for_server(proc, base)
        check(True, f"server answering on {base} after {time.time() - t0:.1f}s")
        runtime = tmp / "data" / "server.json"      # the Mac app's single-instance file (newer servers only)
        for _ in range(20):
            if runtime.exists():
                break
            time.sleep(0.1)
        runtime_seen = runtime.exists()

        m = (re.search(r'<meta name="redactyourdocs-token" content="([^"]+)"', html)
             or re.search(r"API token: <code>([^<]+)</code>", html))
        check(m is not None, "API token found in the served index.html")
        token = m.group(1)

        status, _ = http("GET", base + "/api/health")
        check(status == 403, f"API refuses a request without the token (HTTP {status})")
        status, body = http("GET", base + "/api/health", token=token)
        check(status == 200, f"/api/health with the token (HTTP {status})")
        health = json.loads(body)
        step(f"server version {health.get('version')}, OCR engine {health.get('ocr_engine')!r}, "
             f"model loaded: {health.get('gliner_loaded')}")

        opts = {"use_ml": False, "faces": False, "use_llm": False}
        payload, ctype = multipart({"options": json.dumps(opts)}, [("files", "w2.pdf", pdf.read_bytes(), "application/pdf")])
        status, body = http("POST", base + "/api/jobs", token=token, body=payload, content_type=ctype)
        check(status == 200, f"upload accepted (HTTP {status})")
        job_id = json.loads(body)["job_id"]

        plan = wait_job(base, token, job_id, ("ready", "error"))
        check(plan["status"] == "ready", f"analysis finished (status {plan['status']}, error {plan.get('error')})")
        f = plan["files"][0]
        types = sorted({x["type"] for x in f["findings"]})
        check(any(x["type"] == "SSN" for x in f["findings"]), f"SSN detected ({len(f['findings'])} findings: {', '.join(types)})")

        status, body = http("POST", f"{base}/api/jobs/{job_id}/apply", token=token)
        check(status == 200, f"apply started (HTTP {status})")
        plan = wait_job(base, token, job_id, ("done", "error"))
        check(plan["status"] == "done", f"redaction finished (status {plan['status']}, error {plan.get('error')})")
        f = plan["files"][0]
        v = f.get("verify") or {}
        check(v.get("ok") is True and not v.get("errors"),
              f"verification passed (file status {f['status']}, {len(v.get('checks', []))} checks, "
              f"errors: {v.get('errors') or 'none'})")
        check(f["status"] in ("verified", "needs_review"), f"file status is {f['status']}")
        if f["status"] == "needs_review":
            step(f"note: {len(v.get('leftovers', []))} possible leftover(s) flagged for review (allowed)")

        status, out = http("GET", f"{base}/api/jobs/{job_id}/download?file_id={f['file_id']}", token=token)
        check(status == 200 and out.startswith(b"%PDF"), f"downloaded {f['output_name']} ({len(out)} bytes)")
        check(not any(s.encode() in out for s in SSN_FORMS), "planted SSN absent from the output's raw bytes")

        import pymupdf

        with pymupdf.open(stream=out, filetype="pdf") as doc:
            text = "".join(page.get_text() for page in doc)
            meta = json.dumps(doc.metadata or {})
        check(not any(s in text for s in SSN_FORMS), "planted SSN absent from the output's text layer")
        check(EIN not in text, "planted EIN absent from the output's text layer")
        check(SSN not in meta, "planted SSN absent from the output's metadata")

        status, md = http("GET", f"{base}/api/jobs/{job_id}/files/{f['file_id']}/markdown", token=token)
        md_text = md.decode("utf-8", "replace")
        check(status == 200 and SSN not in md_text and "[SSN_1]" in md_text, "LLM text has [SSN_1] and no real SSN")

        status, _ = http("DELETE", f"{base}/api/jobs/{job_id}", token=token)
        check(status == 200, "job deleted")

        # Stop the way the page's Quit button does (POST /api/quit); older servers without it get Ctrl-C below.
        status, body = http("POST", base + "/api/quit", token=token)
        if status == 200 and json.loads(body).get("stopping"):
            try:
                code = proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                raise SmokeFailure("server did not exit within 20s after POST /api/quit") from None
            check(code == 0, f"server exited after POST /api/quit (exit code {code})")
            if runtime_seen:
                check(not runtime.exists(), "runtime file server.json removed on quit")
        else:
            step(f"POST /api/quit not available (HTTP {status}); stopping with Ctrl-C instead")
    finally:
        if proc.poll() is None:
            step("stopping the server with Ctrl-C")
        code = stop_server(proc)
    check(code == 0, f"server stopped cleanly (exit code {code})")


def main() -> int:
    print("Redact Your Docs smoke test", flush=True)
    tmp = Path(tempfile.mkdtemp(prefix="redactyourdocs-smoke-"))
    log_path = tmp / "server.log"
    ok = False
    try:
        run(tmp, log_path)
        ok = True
    except SmokeFailure as exc:
        print(f"\nFAIL: {exc}", flush=True)
    except Exception as exc:  # noqa: BLE001 - report anything unexpected as a failure, with its type
        print(f"\nFAIL: unexpected {type(exc).__name__}: {exc}", flush=True)
    if not ok and log_path.exists():
        lines = log_path.read_text("utf-8", "replace").splitlines()
        print(f"--- last {min(len(lines), 40)} lines of the server log ---")
        print("\n".join(lines[-40:]))
        print("--- end of server log ---", flush=True)
    shutil.rmtree(tmp, ignore_errors=True)
    print("\nPASS: smoke test passed" if ok else "\nsmoke test FAILED", flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
