"""Command line: serve the local UI, batch-redact files, scrub/restore pasted text."""

from __future__ import annotations

import argparse
import json
import os
import re
import socket
import sys
import time
import webbrowser
from pathlib import Path

from . import config
from .models import Category, JobOptions


def _free_port(preferred: int | None) -> int:
    ports = [preferred] if preferred else list(config.PORT_RANGE)
    for p in ports:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)  # ignore TIME_WAIT leftovers, like uvicorn does
            try:
                s.bind(("127.0.0.1", p))
                return p
            except OSError:
                continue
    raise SystemExit("no free port")


def read_runtime_file(path: Path | None = None) -> dict | None:
    """The running server's {"pid", "url", ...} from config.RUNTIME_FILE, or None if missing or unreadable."""
    path = path or config.RUNTIME_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def write_runtime_file(url: str, port: int, path: Path | None = None) -> Path:
    """Record this server (pid + url) for the Mac app's single-instance check. Mode 600, written atomically."""
    path = path or config.RUNTIME_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    info = {"pid": os.getpid(), "url": url, "port": port, "version": config.VERSION, "started": int(time.time())}
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(info, fh)
    os.chmod(tmp, 0o600)
    tmp.replace(path)
    return path


def remove_runtime_file(path: Path | None = None) -> bool:
    """Delete the runtime file if it belongs to this process (another server may have taken it over)."""
    path = path or config.RUNTIME_FILE
    info = read_runtime_file(path)
    if info is None or info.get("pid") != os.getpid():
        return False
    try:
        path.unlink()
    except OSError:
        return False
    return True


def _other_server_running() -> bool:
    """server.json names a live process other than this one (it may be another Redact Your Docs server)."""
    info = read_runtime_file()
    pid = info.get("pid") if info else None
    if not isinstance(pid, int) or pid <= 0 or pid == os.getpid():
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _offline_model_env(environ=None) -> None:
    """The server loads models from the local cache only and Hugging Face gets no usage pings. Set before anything
    imports huggingface_hub (it reads these once); packaging/mac/launcher.sh exports them too."""
    environ = os.environ if environ is None else environ
    environ["HF_HUB_OFFLINE"] = "1"
    environ["HF_HUB_DISABLE_TELEMETRY"] = "1"


def purge_leftover_jobs() -> list[str]:
    """Job folders of a server that crashed or was force-quit still hold copies of documents: remove them at startup,
    unless another server is running (its jobs live in the same folder)."""
    if _other_server_running():
        return []
    from .pipeline.job import purge_orphan_job_dirs

    return purge_orphan_job_dirs()


def cmd_serve(args) -> int:
    import threading

    import uvicorn

    _offline_model_env()

    from .api.app import create_app

    config.ensure_dirs()
    removed = purge_leftover_jobs()
    if removed:
        print(f"removed {len(removed)} leftover job folder(s) from an earlier run", flush=True)
    port = _free_port(args.port)
    app = create_app(ner_enabled=not args.no_ml, faces_enabled=not args.no_faces, llm_enabled=not args.no_llm)
    url = f"http://127.0.0.1:{port}"
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))

    def request_quit() -> None:  # POST /api/quit (the UI's Quit button)
        remove_runtime_file()
        server.should_exit = True

    app.state.on_quit = request_quit
    # uvicorn re-raises SIGTERM/SIGINT after its graceful shutdown, so `finally` below may never run: clean up in the
    # app's shutdown hook as well.
    app.on_event("shutdown")(remove_runtime_file)

    def when_started() -> None:
        # Publish the URL and open the browser once, only after uvicorn is actually accepting connections.
        while not server.started:
            if server.should_exit:
                return
            time.sleep(0.05)
        write_runtime_file(url, port)
        if not args.no_browser:
            webbrowser.open(url)

    print(f"Redact Your Docs {config.VERSION} → {url}   (everything stays on this Mac; Ctrl-C or the Quit button to stop)",
          flush=True)
    threading.Thread(target=when_started, name="redactyourdocs-started", daemon=True).start()
    try:
        server.run()
    finally:
        remove_runtime_file()
    return 0


def _preset_options(name: str | None) -> JobOptions:
    """Start from a saved preset (built-in or ~/Library/Application Support/Redact Your Docs/presets.json) or the defaults."""
    if not name:
        return JobOptions()
    from .presets import get_preset, list_presets

    opts = get_preset(name)
    if opts is None:
        names = ", ".join(p["name"] for p in list_presets())
        raise SystemExit(f"error: no preset named {name!r}. Available: {names}")
    return opts


def _options_from_args(args) -> JobOptions:
    """Preset first (if any), then only the flags that were actually given on the command line."""
    opts = _preset_options(getattr(args, "preset", None))
    if args.categories:
        opts.categories = [Category(c.strip()) for c in args.categories.split(",") if c.strip()]
    if args.profile:
        opts.profile = args.profile
    if args.style:
        opts.replacement_style = args.style
    if args.allow:
        opts.allow_terms = list(dict.fromkeys(opts.allow_terms + args.allow))
    if args.deny:
        opts.deny_terms = list(dict.fromkeys(opts.deny_terms + args.deny))
    if args.no_propagate:
        opts.propagate = False
    if args.no_faces:
        opts.faces = False
    if args.no_ml:
        opts.use_ml = False
    if args.llm:
        opts.use_llm = True
    if args.flatten:
        opts.flatten_pdf = True
    if args.image_format:
        opts.image_format = args.image_format
    if args.no_md:
        opts.export_markdown = False
    return opts


def _mask(text: str) -> str:
    """Console preview that never prints a full value: first letter of each word, first 3 digits of a number."""
    out = []
    seen_digits = 0
    for word in re.split(r"(\s+)", text.replace("\n", " ")):
        if not word or word.isspace():
            out.append(" " if word else "")
            continue
        chars = []
        for i, c in enumerate(word):
            if c.isdigit():
                seen_digits += 1
                chars.append(c if seen_digits <= 3 else "*")
            elif c.isalpha():
                chars.append(c if i == 0 else "*")
            else:
                chars.append(c)
        out.append("".join(chars))
    return "".join(out)


def cmd_redact(args) -> int:
    from .pipeline.job import JobManager

    config.ensure_dirs()
    paths: list[Path] = []
    for p in args.paths:
        p = Path(p)
        if p.is_dir():
            paths += [x for x in sorted(p.rglob("*")) if x.is_file() and not x.name.startswith(".")]
        elif p.exists():
            paths.append(p)
        else:
            print(f"not found: {p}", file=sys.stderr)
    if not paths:
        return 1
    ner = faces = None
    if not args.no_ml:
        from .detect.ner import get_ner

        ner = get_ner()
    if not args.no_faces:
        from .detect.faces import get_face_detector

        faces = get_face_detector()
    llm = None
    if args.llm:
        from .detect.llm import get_llm

        llm = get_llm()
    manager = JobManager(ner=ner, face_detector=faces, llm=llm)
    opts = _options_from_args(args)
    job = manager.create([(p.name, p.read_bytes()) for p in paths], opts)
    while job.status == "analyzing" or job.status == "queued":
        time.sleep(0.2)
    if job.status == "error":
        print(f"error: {job.error}", file=sys.stderr)
        return 1
    total = 0
    for jf in job.files:
        plan = jf.plan
        print(f"\n== {jf.name} [{jf.kind}]" + ("  (tax form: " + ", ".join(plan.tax_form_kinds) + ")" if plan.is_tax_form else ""))
        for w in plan.warnings:
            print(f"   ! {w}")
        for f in plan.findings:
            if f.enabled:
                total += 1
                where = f"p{f.page + 1}" if f.page is not None else (f.location or "")
                print(f"   {f.type.value:10} {f.score:.2f} {where:14} {_mask(f.text)}")
    if args.dry_run:
        return 0
    if not args.yes:
        ans = input(f"\nApply {total} redaction(s)? [y/N] ").strip().lower()
        if ans not in ("y", "yes"):
            return 0
    manager.apply(job)
    while job.status == "applying":
        time.sleep(0.2)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    rc = 0
    for p in sorted((job.dir / "out").iterdir()):
        if p.is_file():
            (out_dir / p.name).write_bytes(p.read_bytes())
    for jf in job.files:
        st = jf.plan.status
        print(f"{st:13} {jf.name} -> {jf.plan.output_name or '-'}")
        if jf.plan.verify and jf.plan.verify.errors:
            for e in jf.plan.verify.errors:
                print(f"   ✗ {e}")
            rc = 2
        if st == "failed":
            rc = max(rc, 1)
    if args.report:
        Path(args.report).write_text(json.dumps(job.report, indent=2, default=str))
    if job.pmap.fakes:
        print(f"{len(job.pmap.fakes)} invented value(s) written; the map restores them like pseudonyms")
    print(f"\nrestore map id: {job.pmap.map_id}  (redactyourdocs restore --map {job.pmap.map_id} < answer.txt)")
    manager.delete(job.job_id)
    return rc


def cmd_scrub(args) -> int:
    from .pipeline.text_flow import scrub_string
    from .pseudonyms import PseudonymMap

    text = sys.stdin.read()
    opts = _preset_options(args.preset)
    if args.no_ml:
        opts.use_ml = False
    if args.llm:
        opts.use_llm = True
    if args.profile:
        opts.profile = args.profile
    if args.style:
        opts.replacement_style = args.style
    ner = llm = None
    if opts.use_llm:
        from .detect.llm import get_llm

        llm = get_llm()
    if opts.use_ml:
        from .detect.ner import get_ner

        ner = get_ner()
    try:
        pmap = PseudonymMap.load(args.map) if args.map else PseudonymMap(name="cli scrub")
    except (FileNotFoundError, OSError, ValueError):
        print(f"error: no restore map with id {args.map!r} (see 'redactyourdocs maps')", file=sys.stderr)
        return 1
    warnings: list[str] = []
    out, _ = scrub_string(text, opts, pmap, ner=ner, llm=llm, warnings=warnings)
    pmap.save()
    for w in warnings:
        print(f"warning: {w}", file=sys.stderr)
    sys.stdout.write(out)
    print(f"\n[map id: {pmap.map_id}]", file=sys.stderr)
    return 0


def cmd_restore(args) -> int:
    from .pseudonyms import PseudonymMap

    try:
        pmap = PseudonymMap.load(args.map)
    except (FileNotFoundError, OSError, ValueError):
        print(f"error: no restore map with id {args.map!r}. Saved maps:", file=sys.stderr)
        for m in PseudonymMap.list_maps():
            print(f"  {m['map_id']}  {m.get('name', '')}  ({m.get('count', 0)} items)", file=sys.stderr)
        return 1
    sys.stdout.write(pmap.restore(sys.stdin.read()))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="redactyourdocs", description="Local PII redaction before documents go into an LLM.")
    sub = p.add_subparsers(dest="cmd")

    s = sub.add_parser("serve", help="start the local web UI")
    s.add_argument("--port", type=int)
    s.add_argument("--no-browser", action="store_true")
    s.add_argument("--no-ml", action="store_true")
    s.add_argument("--no-faces", action="store_true")
    s.add_argument("--no-llm", action="store_true", help="do not offer the Ollama deep-scan option")

    r = sub.add_parser("redact", help="redact files from the command line")
    r.add_argument("paths", nargs="+")
    r.add_argument("--out", default="./redacted")
    r.add_argument("--profile", choices=["auto", "tax", "general"], default=None)
    r.add_argument("--preset", metavar="NAME", help="start from a saved preset (see 'redactyourdocs presets')")
    r.add_argument("--yes", "-y", action="store_true")
    r.add_argument("--categories", help="comma list: " + ",".join(c.value for c in Category))
    r.add_argument("--allow", action="append")
    r.add_argument("--deny", action="append")
    r.add_argument("--style", choices=["pseudonym", "label", "black", "fake", "mask"], default=None,
                   help="pseudonym [PERSON_1] (default) | label [PERSON] | black | fake (invented values) | mask (***-**-6789)")
    r.add_argument("--no-propagate", action="store_true")
    r.add_argument("--no-faces", action="store_true")
    r.add_argument("--no-ml", action="store_true")
    r.add_argument("--llm", action="store_true", help="deep scan with a local Ollama model (slower)")
    r.add_argument("--flatten", action="store_true")
    r.add_argument("--no-md", action="store_true")
    r.add_argument("--image-format", choices=["same", "png", "jpeg"], default=None)
    r.add_argument("--report")
    r.add_argument("--dry-run", action="store_true")

    sc = sub.add_parser("scrub", help="scrub text from stdin")
    sc.add_argument("--map")
    sc.add_argument("--no-ml", action="store_true")
    sc.add_argument("--llm", action="store_true", help="deep scan with a local Ollama model (slower)")
    sc.add_argument("--profile", choices=["auto", "tax", "general"], default=None)
    sc.add_argument("--style", choices=["pseudonym", "label", "black", "fake", "mask"], default=None)
    sc.add_argument("--preset", metavar="NAME", help="start from a saved preset")

    rs = sub.add_parser("restore", help="put real values back into an LLM answer (stdin)")
    rs.add_argument("--map", required=True)

    sm = sub.add_parser("setup", help="download models / self-test")
    sm.add_argument("steps", nargs="*")

    sub.add_parser("presets", help="list saved option presets")
    return p


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] not in ("serve", "redact", "scrub", "restore", "setup", "presets", "-h", "--help") and not argv[0].startswith("-"):
        argv = ["redact"] + argv
    args = build_parser().parse_args(argv)
    # one-time move of the RedactLocal-era folders (keeps presets, maps and the model cache)
    config.migrate_legacy_dirs_once(stop_if_running=True)
    if args.cmd == "serve":
        return cmd_serve(args)
    if args.cmd == "redact":
        return cmd_redact(args)
    if args.cmd == "scrub":
        return cmd_scrub(args)
    if args.cmd == "restore":
        return cmd_restore(args)
    if args.cmd == "setup":
        from .setup_models import main as setup_main

        return setup_main(args.steps)
    if args.cmd == "presets":
        from .presets import list_presets

        for pr in list_presets():
            o = pr["options"]
            print(f"{pr['name']:32} {'built-in' if pr['builtin'] else 'saved   '}  style={o['replacement_style']} "
                  f"profile={o['profile']} categories={len(o['categories'])} propagate={o['propagate']}")
        return 0
    build_parser().print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
