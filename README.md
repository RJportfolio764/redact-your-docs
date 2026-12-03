# Redact Your Docs

**Redact your data locally, before you upload it to an AI site.**

Redact Your Docs is a free, open-source Mac app. Want ChatGPT, Claude or Gemini to explain a tax form, bank statement
or medical bill? First, Redact Your Docs takes out the names, Social Security numbers, account numbers and addresses,
on your own Mac. Then you paste or upload the clean copy. Each detail becomes a placeholder like `[PERSON_1]`, so the
AI can still follow the document, and dollar amounts on tax forms stay.

**A local AI model does the work, offline.** Names, companies and addresses are found by
[GLiNER2 PII](https://huggingface.co/fastino/gliner2-privacy-filter-PII-multi), an open-source AI model by Fastino
(Apache-2.0). It's downloaded once during setup (about 1.2 GB), then runs on your Mac's own processor with Wi-Fi off.
Scans and photos are read with Apple Vision, built into macOS; faces are found with YuNet (OpenCV); numbers like SSNs
and bank accounts are caught by pattern rules. Your documents are never sent anywhere to be redacted.

**Optional:** if you want, paste the AI's answer into **Restore** and the real names go back in, on your Mac. Most
people won't need this.

Formerly called RedactLocal: on first start it moves your existing presets, restore maps and downloaded models over.

## Quick start

1. **Download** the latest `RedactYourDocs-<version>-mac.zip` from the project's **Releases** page and double-click it.
2. **Drag `Redact Your Docs.app`** into your Applications folder and open it.
3. **The first time only:** if your Mac says it can't check the app, click **Done**, then open
   **System Settings → Privacy & Security** and click **Open Anyway**.
4. **Wait for the one-time setup** (about 5–20 minutes; it downloads the local AI model and tools, about 1.5 GB, once). Your browser then opens the page.
5. **Drop a file → Redact → paste or upload the clean copy to your AI site.** Click **Quit** when you're done.

Step-by-step with pictures: [QUICKSTART.md](QUICKSTART.md). Note for your AI chat: [PASTE-INTO-YOUR-AI.md](PASTE-INTO-YOUR-AI.md).

## Why you can trust it

- **It runs on your Mac.** The page opens at `127.0.0.1`, which means "this computer". It isn't a website, and it
  refuses requests from other sites.
- **A local AI model, offline.** The model that finds personal details runs on your Mac, not on a server. Your files are
  never uploaded by Redact Your Docs.
- **Try it with Wi-Fi off.** After the one-time setup it works offline.
- **No account.** No sign-up, no email, no login.
- **Open source (AGPL-3.0).** All the code is in this repository for anyone to read.
- **Built in public.** Each download is built by GitHub Actions from this code and published with a SHA-256 checksum
  (see [RELEASING.md](RELEASING.md) to check one).
- **Honest limits.** It catches a lot, not everything: handwriting, very blurry scans and names in less common languages
  are the weak spots. Glance at the Review page before you share. It is a tool, not a compliance certification.

## What you need

- A Mac with Apple Silicon (M1 or newer) and macOS 14 Sonoma or later
- About 4 GB of free disk space
- An internet connection for the first setup only

Mac only for now; Windows is planned. Watch this repository to hear when it's ready.

## What it handles

- **Files:** PDFs (typed or scanned), photos (JPG, PNG, WEBP, HEIC), Word, Excel and PowerPoint (.docx, .xlsx, .pptx,
  including comments, tracked changes and embedded images), and text files (TXT, MD, HTML, CSV, JSON).
- **What it finds:** names, organizations, addresses, emails, phone numbers, Social Security numbers (with or without
  dashes), EINs and other tax IDs, bank routing and account numbers, card numbers, dates of birth, ID numbers, secrets
  and faces. Names and addresses are found by an on-device GLiNER2-PII model (7 languages); scans are read with Apple
  Vision OCR (RapidOCR as a fallback). You can add your own patterns in the app.
- **Tax forms (W-2, 1040, 1099…):** reads the form labels, and never treats dollar amounts as personal data.
- **Real redaction:** the text is actually removed from PDFs, not just covered; scanned pixels are blanked; metadata,
  XMP, comments, links, JavaScript, embedded files, bookmarks, layers and form fields are stripped.
- **AI-friendly output:** consistent placeholders (`[PERSON_1]`, `[SSN_1]`), realistic fake values, or partial masks
  (`***-**-1234`), plus **Copy text for AI** (with the note for the AI in front, unless you untick it).
  Optional **Restore** puts real values back into the AI's answer (placeholders and fake values); the key for that
  never leaves your Mac.
- **Saved presets:** named option sets, including a built-in "Tax return for AI".
- **Self-check:** every output file is re-opened and checked (text streams, pixels, a fresh OCR pass, a leftover scan). A file
  that still contains something it removed is withheld.

## Install and use, in detail

1. **Download** the latest `RedactYourDocs-<version>-mac.zip` from the project's Releases page and double-click it to
   unzip it.
2. **Drag `Redact Your Docs.app` into your Applications folder.**
3. **Open it** (double-click). The first time, macOS says it cannot check the app for malicious software, because the
   app is not signed by an Apple-registered developer. Click **Done** (or **OK**; not *Move to Trash*), open
   **System Settings → Privacy & Security**, scroll down to the message about Redact Your Docs and click **Open Anyway**,
   then confirm with your password or Touch ID. You only do this once.
4. **Wait for the first-time setup.** A message says *Setting up Redact Your Docs for the first time*. It downloads
   Python, its components and the detection models (about 1.5 GB in total, usually 5–20 minutes depending on your
   connection) and shows a notification for each step. Nothing is installed outside your user Library folder and
   your shell settings are not changed. After this, Redact Your Docs only needs the internet again when you install a
   newer version.
5. **Your browser opens Redact Your Docs** at <http://127.0.0.1:8731> (or the next free port). Later launches take a few
   seconds. Opening the app while Redact Your Docs is already running just brings up the page again.
6. **When you are done, click _Quit_** at the top right of the page. The page then says Redact Your Docs has
   stopped and you can close the tab. Closing the tab alone leaves Redact Your Docs running in the background.

Then: drop files → the page shows what it found → *Review* to toggle single items or draw a box → **Redact everything
found** → download the files or hit **Copy text for AI**. When the AI answers with `[PERSON_1]`, paste the answer into
**Restore** to swap the real values back.

Good to know:

- The page only answers at `127.0.0.1` or `localhost`: the server refuses requests addressed to any other name, so a
  web page cannot reach it by pointing its own domain at your Mac (DNS rebinding).
- Where things live, all on your Mac: the app's Python and components in
  `~/Library/Application Support/Redact Your Docs` (`venv`, `python`, and `bin/uv` if you did not already have
  [uv](https://docs.astral.sh/uv/)), together with your restore maps, presets and custom patterns; the models and uv's
  download cache in `~/Library/Caches/redactyourdocs`; logs in `~/Library/Logs/Redact Your Docs` (`setup.log`, `server.log`; they never contain
  document contents).
- If setup fails (no internet, disk full), a message explains it with a **Show log** button. Open the app again to
  retry; finished steps are not repeated.
- **Updating:** quit Redact Your Docs, replace the app in Applications with the new one and open it. It updates its
  components (a minute or two) and keeps your maps, presets and models.
- **Uninstalling:** quit Redact Your Docs, drag the app to the Trash, and delete `~/Library/Application Support/Redact Your Docs`,
  `~/Library/Caches/redactyourdocs` and `~/Library/Logs/Redact Your Docs`.

## For developers

Run from a source checkout with [uv](https://docs.astral.sh/uv/) (Node.js is only needed to rebuild the UI):

```bash
cd redactyourdocs
./scripts/setup.sh                 # one time: uv, Python 3.12, dependencies, models, UI build
uv run redactyourdocs serve        # opens http://127.0.0.1:8731; stop with Ctrl-C or the Quit button
```

`Start Redact Your Docs.command` does the same in a Terminal window (double-click; closing the window stops it).

`scripts/setup.sh` installs [uv](https://docs.astral.sh/uv/) if missing (no Homebrew needed), Python 3.12, the
dependencies, the GLiNER2-PII model (~1 GB, Apache-2.0, from Hugging Face), the YuNet face model, and builds the UI.
After that nothing needs the network.

Both models are pinned: GLiNER2 to one Hugging Face commit (`REDACTYOURDOCS_GLINER_REVISION`), YuNet to one OpenCV
commit and its SHA-256 (`REDACTYOURDOCS_YUNET_SHA256`). A YuNet download whose checksum differs is deleted and setup
stops; an older install that saved a wrong file is re-downloaded. If uv is missing, setup runs uv's official
installer (`curl -LsSf https://astral.sh/uv/install.sh | sh`); install uv yourself first if you prefer.

Command line:

```bash
uv run redactyourdocs ~/Taxes/*.pdf --out ~/Taxes/redacted --profile tax --yes
uv run redactyourdocs ~/Taxes/*.pdf --out ~/Taxes/redacted --preset "Tax return for AI" --style fake --yes
pbpaste | uv run redactyourdocs scrub | pbcopy     # scrub the clipboard
pbpaste | uv run redactyourdocs scrub --style mask | pbcopy
uv run redactyourdocs restore --map <id> < answer.txt
uv run redactyourdocs presets                      # list built-in and saved presets
```

### Building the Mac app

```bash
packaging/mac/build_app.sh ~/Developer/redactyourdocs-dist  # -> .../Redact Your Docs.app (ad-hoc signed; replaces an existing one)
```

The out folder must be outside iCloud Drive and other synced folders (`~/Documents`, `~/Desktop` with Desktop &
Documents sync on, `~/Library/CloudStorage`): the sync service adds extended attributes to the app after it is built,
which breaks the signature, and macOS then calls the app "damaged". The script refuses such a folder, and it exits
with an error (leaving no app behind) whenever signing or signature verification fails.

The bundle contains a shell launcher (`Contents/MacOS/RedactYourDocs`, source `packaging/mac/launcher.sh`), the icon and
the engine (`Contents/Resources/engine`: `src/`, `ui/dist/`, `pyproject.toml`, `uv.lock`, `README.md`, `LICENSE`,
`PASTE-INTO-YOUR-AI.md`), but no Python, packages or models. On launch the launcher:

1. opens the running instance if `~/Library/Application Support/Redact Your Docs/server.json` names a live server that
   answers (written by `redactyourdocs serve` with mode 600, removed when it stops; a stale file is ignored);
2. otherwise finds uv (its own copy, `~/.local/bin/uv`, or `uv` on `PATH`) or installs it with the official installer
   into `~/Library/Application Support/Redact Your Docs/bin` (`UV_NO_MODIFY_PATH=1`, no update receipt), installs
   Python 3.12 there and runs `uv sync --frozen --no-dev --no-editable` into `.../Redact Your Docs/venv`. This only happens
   when `engine/ENGINE_ID` (version + hash of the engine files, written by `build_app.sh`) differs from the last
   install, so ordinary launches skip it. Then it runs `python -m redactyourdocs.setup_models` once per engine;
3. starts `redactyourdocs serve` detached (log: `~/Library/Logs/Redact Your Docs/server.log`) with
   `REDACTYOURDOCS_UI_DIST` pointing at the bundle's `ui/dist`; the server opens the browser once it is listening.

The app bundle itself is never written to, so it can sit in `/Applications`, be moved or be replaced. Because the
venv lives in `~/Library/Application Support`, the app is not affected by the iCloud hidden-folder problem below.
For testing, `REDACTYOURDOCS_DATA`, `REDACTYOURDOCS_CACHE`, `REDACTYOURDOCS_APP_HOME` (uv/python/venv; default = the data
folder), `REDACTYOURDOCS_LOG_DIR` and `REDACTYOURDOCS_LAUNCH_NO_UI=1` (no dialogs, notifications or browser) redirect it:

```bash
REDACTYOURDOCS_DATA=/tmp/rl/data REDACTYOURDOCS_CACHE=/tmp/rl/cache REDACTYOURDOCS_LOG_DIR=/tmp/rl/logs \
  REDACTYOURDOCS_LAUNCH_NO_UI=1 "$HOME/Developer/redactyourdocs-dist/Redact Your Docs.app/Contents/MacOS/RedactYourDocs"
```

`POST /api/quit` (token required, like every `/api` route) stops the server: the UI's **Quit** button (top right)
calls it.

## Replacement styles

What the AI sees in place of each removed value. Pick it in **Options → Replacement style** (or `--style`).

| Style | Example | Restorable | Use it when |
|---|---|---|---|
| `pseudonym` (default) | `[PERSON_1]`, `[SSN_1]` | ✓ | the model should keep track of *who is who* without seeing anything real |
| `fake` | `Paul M. Burton`, `940-07-8015`, `(773) 555-0119` | ✓ | the document must still read naturally (forms, letters, training data) |
| `mask` | `***-**-1234`, `**** **** **** 1111`, `[PERSON]` | ✗ | the last four digits are needed to match records; names become type labels |
| `label` | `[PERSON]`, `[SSN]` | ✗ | you only need to know *what kind* of value was there |
| `black` | `████` | ✗ | plain blackout |

**Fake values** are invented on this Mac with the [Faker](https://faker.readthedocs.io) word lists, seeded per job, so the
same real value gets the same fake everywhere in the job (dashed and bare forms of one SSN included; a lone surname
follows the fake of the full name). They are type-aware (person → full name, organisation → company, address → street
address or *City, ST ZIP*, date → same layout, email → `…@example.com`) and built so they can never be somebody's real
identifier: SSNs use the never-issued 900–999 area with a group outside the ITIN ranges, EINs an unassigned prefix,
routing numbers prefix 99 (valid check digit, outside the Federal Reserve ranges), cards are Luhn-valid but start with
0, phones use the fictional 555-01xx block, IPs the TEST-NET ranges. A fake is never equal to (or contains the digits
of) any value found in the job. The restore map stores fake → real like a pseudonym (with a `generated` mark), so
**Restore** and `redactyourdocs restore` swap fakes back exactly like tokens. In PDFs the fake is drawn in white inside the
black box, like a token. Secrets, faces and always-redact terms have no realistic fake and fall back to a token.

**Mask** keeps the last four letters/digits of SSNs, EINs, ITINs, routing/account/card numbers, IBANs, phones and id
numbers (`***-**-1234`), punctuation kept; everything else (names, addresses, emails, dates…) becomes a type label.
A value with fewer than five letters/digits becomes a label too. The verifier still proves the real values are gone;
masked and fake values are recognised as intentional, not flagged as leftovers.

## Custom patterns

Add your own entities (case numbers, badge ids, project codenames with a shape) in **Options → Custom patterns**, or
edit `~/Library/Application Support/Redact Your Docs/custom_patterns.yaml` directly. Each entry:

```yaml
- name: case number                 # token family: [CASE_NUMBER_1]
  regex: "(?<![\\w-])CA-\\d{4}-\\d{6}(?![\\w-])"
  context_words: [case, docket]     # one of these within 40 characters (same line on scans) adds 0.2 to the score
  score: 0.6                        # confidence without context, 0..1
  category: ids                     # names | emails | phones | ids | addresses | dates | financial | credentials | network | custom
```

Hits are type `CUSTOM` with the entry's name as reason and rank above the built-in detectors when they overlap. A
`(?P<value>…)` group narrows what is redacted (`badge\s+(?P<value>[A-Z]{2}\d{4})` redacts only the id). Entries with
category `custom` are always on, like always-redact terms; any other category follows that category's toggle. The
file is validated when saved from the UI (`PUT /api/custom-patterns` returns every problem: bad regex, empty-string
match, unknown category, duplicate name) and nothing is written until it is clean. A hand-edited file with mistakes
never fails a job: invalid entries are skipped and listed in the file's warnings. Patterns are read fresh for every job.

## Presets

A preset is a complete set of options under a name. Choose one in **Options → Preset**, or save the current options
with **Save current as preset…**. The built-in **Tax return for AI** turns on every category, the tax-form profile,
pseudonyms and propagation (its old name, "Tax return for LLM", still works with `--preset`). Saved presets live in `~/Library/Application Support/Redact Your Docs/presets.json` (mode 600).
API: `GET/POST /api/presets`, `DELETE /api/presets/{name}`. Command line: `--preset NAME` on `redact` and `scrub`
(flags given on the command line override the preset), `redactyourdocs presets` lists them.

## Supported files

PDF (text or scanned, fillable forms are flattened first), JPG/PNG/WEBP/HEIC, DOCX/XLSX/PPTX, TXT/MD/HTML/CSV/JSON.

## How a PDF is processed

1. Open; flatten form fields into page content (fillable 1040s keep the SSN in field values); delete links, comments,
   attachments, bookmarks, document actions; switch hidden layers on.
2. Text-layer words with exact glyph boxes; scanned/hybrid pages rasterized at 300 DPI and read by Apple Vision with
   language correction *off* (so digit strings are not "fixed" into words).
3. Detect: regex + checksums (SSN/ITIN/EIN rules, Luhn, IBAN, ABA), the tax-form label profile, the GLiNER2 model, faces,
   your always-redact terms. Findings are merged, your keep-list applied, and every found name/ID is propagated to all its
   other occurrences (fuzzy on OCR text).
4. Apply: `apply_redactions` in two passes (a slim band removes the glyphs without touching neighbouring lines; the full
   box blanks image pixels and vector art), then an opaque black box with the pseudonym drawn as real white text.
5. Scrub (`Document.scrub`: metadata, XMP, hidden text, JavaScript, embedded files, thumbnails, links…), save with
   `garbage=4` (never incremental, so old objects are physically gone).
6. Verify: re-open; assert no secret in any page text, any object stream, the raw bytes; boxes are opaque; scanned pages
   re-OCR'd; detectors re-run on the output to flag possible leftovers. A failing file is withheld.

## Optional: deep scan with a local LLM (Ollama)

Regex + checksums + the tax-form profile + GLiNER2 run on every file and are the default. If you want a **second
opinion** from a general-purpose language model, tick **Deep scan with a local LLM (needs Ollama)** in Options. Each
page is sent to a model running on your Mac through [Ollama](https://ollama.com) at `127.0.0.1:11434`; the model
lists the PII it sees, those strings are mapped back to the page and merged with the other findings (source `llm`,
score 0.7). Nothing leaves the machine.

**Loopback only.** Redact Your Docs will only talk to an Ollama on a loopback address (`127.0.0.1`, `localhost` or `::1`,
over plain `http`). If `REDACTYOURDOCS_OLLAMA_URL` points anywhere else it is ignored (the default
`http://127.0.0.1:11434` is used and the problem is shown in the status/warnings). The request path also ignores any
system or `HTTP_PROXY` setting and never follows HTTP redirects. If you really do run Ollama on another machine, set
`REDACTYOURDOCS_ALLOW_REMOTE_OLLAMA=1` to lift the host restriction; your document text then leaves this Mac, so only do
that on a network you trust.

Install Ollama (no Homebrew needed) either by downloading **Ollama.app** from <https://ollama.com/download>, or:

```bash
curl -fsSL https://ollama.com/install.sh | sh
ollama pull gemma4:e4b          # download size depends on the model
```

Then start Ollama (the app, or `ollama serve`) and reload the Redact Your Docs page: the header pill turns to
*Deep scan: gemma4:e4b* and the checkbox becomes available. From the command line use `--llm`:

```bash
uv run redactyourdocs ~/Taxes/*.pdf --out ~/Taxes/redacted --llm
pbpaste | uv run redactyourdocs scrub --llm | pbcopy
```

What to expect:

* **Slower.** The model writes every span back out as JSON, so deep scan is noticeably slower than the default path;
  how much depends on the model and machine. The first request after idle also loads the model.
* **Optional and off by default.** The choice is not remembered between page loads. If Ollama is not running or the
  model is not pulled, the checkbox is disabled with a hint (or "disabled on the server" if it was started with
  `--no-llm`), and a job that asked for it simply records a warning on the file and finishes with the normal detectors.
* **Fails fast.** If a request fails or times out, deep scan is switched off for the rest of that file (and paused for
  about 10 seconds for everything else), so a hung model costs one timeout, not one per page. A model reply that
  cannot be read is skipped with a warning; a reply cut off by the output limit is salvaged as far as it is complete.
* **What is sent.** Each page / paragraph / cell / slide is sent as its own unit, in chunks of about 1,800
  characters. Units shorter than 20 characters (after trimming) are skipped by the pipeline, CSV files are not deep
  scanned, and the detector itself skips chunks shorter than 3 characters. Findings must pass the same plausibility
  checks as the ML detector; every occurrence of a returned value is matched on word boundaries; bare `DATE`
  values are not requested (dates of birth are).
* **Model choice.** `gemma4:e4b` is the default; lighter or heavier models can work too (try a smaller `gemma3`
  or `qwen3.5` variant), and quality and speed both depend on the model you pick. Reasoning models (DeepSeek-R1
  distills, Qwen "thinking" variants) tend to be much slower and are not recommended. Override with environment
  variables:

```bash
REDACTYOURDOCS_LLM_MODEL=gemma4:12b uv run redactyourdocs serve  # any model you have pulled
REDACTYOURDOCS_OLLAMA_URL=http://127.0.0.1:11434               # loopback only (see above)
REDACTYOURDOCS_ALLOW_REMOTE_OLLAMA=1                           # opt in to a non-loopback URL (not recommended)
REDACTYOURDOCS_LLM_TIMEOUT=180                                 # seconds per chunk
```

## Limits (read this)

* Detection is heuristic + ML. It is good, not perfect. **Review before you share.** The verifier catches what the
  detectors knew about, not what they never saw.
* Names in languages the model does not cover, handwriting, and very low-quality scans are weaker.
* XLSX formulas are scanned but not rewritten; macros are not scanned.
* Uploads: at most 50 files, 500 MB per file and 1 GB per job.
* Files are kept in a private temp folder (`~/Library/Caches/redactyourdocs/jobs`, mode 700) and purged 30 minutes after
  their last use while the server runs, and when it stops normally (Quit, Ctrl-C);
  restore maps live in `~/Library/Application Support/Redact Your Docs/maps` (mode 600). FileVault is your disk encryption.

## Tests and UI development

```bash
uv run pytest                               # fast suite (no model)
REDACTYOURDOCS_RUN_ML=1 uv run pytest       # also the GLiNER tests
./scripts/dev.sh                            # backend :8731 + vite :5173
```

### iCloud Drive and the hidden `.venv`

If the project sits in `~/Documents` or `~/Desktop` with iCloud **Desktop & Documents Folders** turned on, iCloud Drive's
file provider sets the macOS *hidden* flag (`ls -lO` shows `hidden`) on everything inside a dot-folder (`.venv`,
`.pytest_cache`, `node_modules/.bin`, …). It does this within seconds and does it again after every `chflags`. Python
3.12.15+ skips hidden `.pth` files, so `uv run redactyourdocs` fails with `No module named 'redactyourdocs'`. uv is not the
cause: a venv built outside iCloud never gets the flag. iCloud also **uploads** the folder, `.venv` included. Do not keep
real documents in the project folder.

This only affects running from a source checkout: `Redact Your Docs.app` keeps its venv in
`~/Library/Application Support/Redact Your Docs`, outside iCloud.

Permanent fixes, best first:

1. **Move the project out of iCloud**, for example to `~/Developer/redactyourdocs`, then re-run `./scripts/setup.sh`.
   This also stops the upload.
2. **Keep the venv in a `.nosync` folder**: iCloud skips anything that is *created* with a name ending in `.nosync`,
   together with everything under it. Renaming a folder that is already synced does **not** work: iCloud keeps
   syncing it and hides it again within minutes. So copy the venv into a new folder and link `.venv` to it:

   ```bash
   mv .venv venv-old && mkdir .venv.nosync && rsync -a venv-old/ .venv.nosync/ && ln -s .venv.nosync .venv && rm -rf venv-old
   chflags -R nohidden .venv.nosync
   ```

   uv follows the `.venv` link: `uv sync`, `uv run` and `uv venv --clear` all keep it. iCloud still hides the link itself,
   but Python checks the file the link points to, so that is harmless. If `.venv` is ever deleted, start over with
   `mkdir .venv.nosync && ln -s .venv.nosync .venv && uv sync`. This checkout already uses this layout.

Stop-gap: `chflags -R nohidden .venv` (`scripts/setup.sh` and the start command run it; pytest imports from `src/` directly).
To check: `ls -lO .venv/lib/python3.12/site-packages/*.pth`.

## License

AGPL-3.0-or-later (PyMuPDF is AGPL); full text in [`LICENSE`](LICENSE). The GLiNER2 PII model is Apache-2.0; YuNet is MIT.
