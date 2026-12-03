# Redact Your Docs — guide for AI agents and assistants

This file is read automatically by coding agents (OpenAI Codex, Cursor, GitHub Copilot, Claude Code, Gemini CLI).
It describes what this project is, how to run it, and the rules to respect. Humans: start with `README.md`.

## What this is

A local, Acrobat-grade PII redaction tool for macOS. The user drops PDFs (text or scanned), images, Office files or
text files; the tool finds names, SSNs, EINs, bank numbers, addresses, emails, phones, dates of birth, secrets and
faces, removes them for real (not an overlay), strips hidden data (metadata, comments, form data, scripts), and
proves nothing leaked before offering a download. Its purpose is to let documents be uploaded to LLMs safely while
staying readable: values become consistent pseudonyms such as `[PERSON_1]`, `[SSN_1]`, and a local map restores them.

Core promise: **nothing leaves the machine.** The server binds to 127.0.0.1 only, the ML model and OCR run on
device, and the optional Ollama "deep scan" is loopback-only and bypasses any proxy. Do not add network calls.

## Run it

```bash
export PATH="$HOME/.local/bin:$PATH"     # uv lives here
./scripts/setup.sh                        # one-time: uv, Python 3.12, deps, models (~1-2 GB), UI build
uv run redactyourdocs serve               # web UI at http://127.0.0.1:8731 (also: double-click "Start Redact Your Docs.command")
packaging/mac/build_app.sh "$(mktemp -d)"  # end-user Redact Your Docs.app; out_dir must not be in iCloud (see "Mac app")
uv run redactyourdocs FILE... --out DIR --yes       # batch from the command line
pbpaste | uv run redactyourdocs scrub | pbcopy      # scrub the clipboard text
uv run redactyourdocs restore --map <id> < answer.txt  # put real values back into an AI answer
./scripts/api_demo.sh file.pdf                      # drive a running server over HTTP
```

Tests: `uv run pytest` (fast, no model) and `REDACTYOURDOCS_RUN_ML=1 uv run pytest` (with the GLiNER model). UI:
`cd ui && npm ci && npm run build` (the built `ui/dist` is served by the Python server; Node is not needed at runtime).

## Layout

```
src/redactyourdocs/
  models.py        Finding / FilePlan / JobOptions (pydantic). Boxes are PDF points, origin top-left (images: pixels).
  pseudonyms.py    per-job replacement map: [PERSON_1] tokens or fake values → real value; saved locally for Restore
  fake_values.py   realistic invented values (Faker, seeded per job, reserved SSN/phone/IP ranges) for style `fake`
  presets.py       named JobOptions sets in ~/Library/Application Support/Redact Your Docs/presets.json (+ built-ins)
  textmap.py       Word → Line → PageText with char→box mapping (text layer and OCR share one shape).
  extract/         pdf_text.py (page classification, glyph boxes), ocr.py (Apple Vision via pyobjc, RapidOCR fallback)
  detect/          patterns.py (regex+checksums, header-typed columns), tax_forms.py (W-2/1040 label logic),
                   ner.py (GLiNER2-PII), llm.py (optional Ollama), custom.py (user YAML patterns + context words),
                   faces.py (YuNet), merge.py (overlaps, allow/deny, propagation to every other occurrence)
  redact/          pdf.py (sanitize → two-pass apply_redactions → scrub → save), image.py, office.py, verify.py
  pipeline/        pdf_flow.py, image_flow.py, text_flow.py, office_flow.py (analyze/apply per kind), job.py (jobs,
                   temp dirs, TTL purge), kinds.py
  api/app.py       FastAPI; every /api route needs the X-RedactYourDocs-Token header injected into index.html; every
                   request (index.html included) must carry a loopback Host and, if present, a loopback Origin
  ai_note.py       the note for the AI = PASTE-INTO-YOUR-AI.md below its `---`, read from UI_DIST/../.. (app engine) or
                   the checkout; GET /api/ai-note, and GET .../markdown?with_ai_note=1 puts it + a blank line first
  cli.py           serve | redact | scrub | restore | presets | setup   (--style pseudonym|label|black|fake|mask, --preset);
                   serve writes/removes the runtime file DATA_DIR/server.json and wires POST /api/quit to uvicorn
ui/                Vite + React + TypeScript (Drop, Results, Review, Restore pages; header has one "Running on this Mac"
                   badge with a "Details" disclosure and a "Quit" button, aria-label "Quit Redact Your Docs"; Results
                   has "Copy text for AI" + "Include instructions for the AI" (on by default, uses with_ai_note=1))
packaging/mac/     build_app.sh <out_dir> → <out_dir>/Redact Your Docs.app; launcher.sh (becomes Contents/MacOS/RedactYourDocs),
                   Info.plist.in (@VERSION@ from pyproject), RedactYourDocs.icns
tests/             fixtures are generated (tests/fixtures/gen_pdf.py, gen_office.py); never commit real documents
```

## Mac app (packaging/mac)

`build_app.sh <out_dir>` is the contract the release script (`scripts/make_release.sh`) calls; that script writes
`RedactYourDocs-<version>-mac.zip` (app + "How to open Redact Your Docs.txt" + "Paste this into your AI first.txt",
which is three steps plus the part of `PASTE-INTO-YOUR-AI.md` below its `---` line, as plain text) plus the
identical `RedactYourDocs-mac.zip` (each with `.sha256`), and the Release
workflow attaches all four, so `https://github.com/<owner>/redact-your-docs/releases/latest/download/RedactYourDocs-mac.zip`
always serves the newest version (keep that stable name). The bundle holds only the
launcher, the icon and `Contents/Resources/engine` (`src/`, `ui/dist/`, `pyproject.toml`, `uv.lock`, `README.md`,
`LICENSE`, `PASTE-INTO-YOUR-AI.md`, plus `ENGINE_ID` = version + hash of those files); it is assembled and ad-hoc
signed in a temp folder, copied to `<out_dir>` and verified again. Signing or verification failure exits non-zero and
leaves no app behind (a bundle whose signature does not match is "damaged" to macOS), and an `<out_dir>` inside iCloud
Drive / a File Provider folder is refused, because the sync service adds xattrs after the build. Never turn these into
warnings. The launcher
(POSIX sh, no Terminal):

- first moves the data and cache folders of the product's former name to the current ones, once, before creating any
  folder (same rules as `config.migrate_legacy_dirs`, which the CLI and `ensure_dirs` run too): only if the new folder
  does not exist and its `REDACTYOURDOCS_DATA` / `REDACTYOURDOCS_CACHE` override is unset; never overwrites, never
  deletes user files; drops only the old app's `venv`, `python`, `engine.stamp`, `launch.lock` so the engine is
  installed fresh, and resets `models.stamp` to `migrated` so the moved models are re-checked as an update; refuses
  while the old app's server is still running. Tests use a temporary HOME only (`tests/test_migration.py`;
  `tests/conftest.py` sends test data/cache to a temp folder and turns the automatic migration off);
- opens the running server if `DATA_DIR/server.json` (`{"pid", "url", "port", "version", "started"}`, mode 600,
  written by `serve` once it listens, removed on quit/exit) names a live pid whose URL serves index.html; a stale file
  is ignored;
- keeps uv (its own copy in `.../Redact Your Docs/bin` via the official installer with `UV_NO_MODIFY_PATH=1`,
  `UV_DISABLE_UPDATE=1`, or an existing one), Python 3.12 (`.../Redact Your Docs/python`) and the venv
  (`.../Redact Your Docs/venv`, `UV_PROJECT_ENVIRONMENT`, `uv sync --frozen --no-dev --no-editable`) in
  `~/Library/Application Support/Redact Your Docs`, re-syncing and re-running `python -m redactyourdocs.setup_models` only when
  `ENGINE_ID` differs from `engine.stamp` / `models.stamp`;
- starts `redactyourdocs serve` detached with `REDACTYOURDOCS_UI_DIST=<bundle>/Contents/Resources/engine/ui/dist`; `serve`
  opens the browser exactly once, after uvicorn is listening; the launcher never opens it on a cold start;
- reports progress with `osascript` notifications/dialogs and logs to `~/Library/Logs/Redact Your Docs/{setup,server}.log`;
  while it installs/updates it holds `launch.lock` with a `setup` marker, so a second double-click says "still setting
  up" instead of starting again; every failure dialog ends with the same retry advice (`RETRY_HINT`).

Rules: never write into the bundle (it may be read-only in /Applications or translocated); never log document content
or the API token (the launcher only greps index.html for the token meta tag); the launcher's only network use is the
first-run/update install (uv installer pinned to a version, Python, packages from `uv.lock`, models) — nothing at
ordinary launches. Testing overrides: `REDACTYOURDOCS_DATA`, `REDACTYOURDOCS_CACHE`, `REDACTYOURDOCS_APP_HOME` (uv/python/venv;
default = data dir), `REDACTYOURDOCS_LOG_DIR`, `REDACTYOURDOCS_LAUNCH_NO_UI=1` (no dialogs/notifications/browser; serve gets
`--no-browser`), `REDACTYOURDOCS_UV_VERSION`, `UV_CACHE_DIR`. Apple silicon + macOS 14 only (PyTorch wheels). Keep
`config.VERSION` equal to the pyproject version (a test checks it; `build_app.sh` refuses a mismatch).

## Rules for changes

- Keep the verification gate: `redact/verify.py` must still fail a job when any removed value survives in page text,
  object streams, raw bytes or a re-OCR of the output. Never weaken it to make a test pass. The copyable text
  ("Copy text for AI", `<name>.redacted.md`) is gated too (`JobManager._checked_text`): served only once the job is
  done, only for files whose output was kept, and only if it passes `verify_text_output`; otherwise
  `FilePlan.text_withheld` says why and the markdown route returns 404. `report.json` (in the download) keeps only the
  number of verification errors, because their messages quote the removed values.
- `serve` deletes leftover job folders (32-hex names directly in `JOBS_DIR`, unchanged for 10 minutes, never via
  symlinks) of a crashed/force-quit server at startup, unless `server.json` names another live server; it also sets
  `HF_HUB_OFFLINE=1` and `HF_HUB_DISABLE_TELEMETRY=1` (the launcher exports them as well).
- XLSX: threaded comments (`xl/threadedComments/`) and their author list (`xl/persons/`, display names) are dropped;
  legacy `xl/comments*.xml` are scanned and their authors set to "Author".
- `POST /api/quit` (token-guarded like every route) sets `app.state.quit_requested` and calls `app.state.on_quit`,
  which `serve` sets to "remove server.json, tell uvicorn to exit"; shutdown hooks still run. Keep it token-guarded.
- `REDACTYOURDOCS_UI_DIST` overrides `config.UI_DIST` (needed for non-editable installs); the default stays the checkout's
  `ui/dist` for the developer flow.
- Keep the loopback guard in `api/app.py`: requests whose Host is not 127.0.0.1 / localhost / [::1] (or whose Origin
  is not one of those) get 403 before any route runs. It stops DNS rebinding, where another site points its own name
  at 127.0.0.1, reads the token from index.html and calls the API. Never add CORS or widen the allowed hosts; tests
  use `TestClient(app, base_url="http://127.0.0.1:8731")` (see `tests/test_host_guard.py`).
- Model downloads stay pinned (`config.GLINER_REVISION`, `config.YUNET_URL` at a commit + `YUNET_SHA256`). YuNet is a
  Git LFS file: raw.githubusercontent.com returns only the pointer, so use media.githubusercontent.com. When bumping a
  model, take the new hash from the upstream LFS pointer, not from a local download.
- Uploads are read in 1 MB chunks and refused past `MAX_UPLOAD_BYTES` (per file) or `MAX_JOB_BYTES` (per job).
- Never commit `.venv*`, `ui/node_modules`, `tests/fixtures/out` or any real document (see `.gitignore`).
- PDF redaction order is fixed: read form-field values → delete redacted widgets → bake → extract → detect → slim-band
  text removal → full-box pixel removal → draw box + label → scrub → full save with `garbage=4` (never incremental).
- Prefer recall over precision in detectors; the Review page lets the user untick false positives.
- Dollar amounts are never identifiers (see the amount guard in `detect/patterns.py` and `detect/tax_forms.py`).
- Add a fixture-based test for every detector change; fixtures contain only invented data.
- Do not log or print real values. The CLI preview masks text (`cli._mask`); keep that.
- Replacement styles: `pseudonym` (default), `label`, `black`, `fake`, `mask`. A fake value must never equal or contain
  the digits of any real value in the job, must stay in reserved ranges (SSN area 900-999, 555-01xx phones, TEST-NET
  IPs) and must round-trip through `pseudonyms.restore`. `mask` keeps only the last four characters of numbers.
- Custom patterns come from `~/Library/Application Support/Redact Your Docs/custom_patterns.yaml`; validate on save
  (`PUT /api/custom-patterns`), skip bad entries at job time with a warning, never crash a job on a user regex.
- Keep the docs in step with the code: any change to options, CLI flags, API routes, file layout or replacement
  behaviour updates `README.md` (humans), this file (agents) and, if it changes what the LLM sees in the output,
  `PASTE-INTO-YOUR-AI.md`. Do this in the same change, not as a follow-up.
- Licensing: AGPL-3.0 (PyMuPDF). Models: GLiNER2 PII (Apache-2.0), YuNet (MIT). Fake values: Faker (MIT).

## Working with the output in another AI

`PASTE-INTO-YOUR-AI.md` is the note a user pastes into ChatGPT/Claude together with a redacted document so the
assistant understands the tokens. Tokens are stable per job; the restore map (never included in downloads) lives in
`~/Library/Application Support/Redact Your Docs/maps`. "Copy text for AI" with "Include instructions for the AI" ticked
puts this note (the part below `---`) in front of the document text, so keep that line and keep the note readable on
its own; the Mac app reads it from `Contents/Resources/engine/PASTE-INTO-YOUR-AI.md` (copied by `build_app.sh`). With style `fake` the document carries invented names and numbers
instead of tokens; the same map restores them, and the note tells the assistant not to look them up.

## Environment note

If the project folder is inside iCloud Drive (`~/Documents` or `~/Desktop` with Desktop & Documents sync on), iCloud
re-hides the contents of dot-folders and breaks `uv run`; the venv therefore lives in `.venv.nosync` with a `.venv`
symlink. See README → "iCloud Drive and the hidden .venv". Keep that layout, or move the project out of iCloud. The
Mac app is not affected: its venv lives in `~/Library/Application Support/Redact Your Docs/venv`.
