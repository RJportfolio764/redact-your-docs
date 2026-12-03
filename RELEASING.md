# Releasing Redact Your Docs

How to publish a new version of the Mac download. You do not need to build anything yourself: GitHub does the
building, testing and uploading. You only change the version number and send a "tag" (a named bookmark) to GitHub.

Everything below is typed in **Terminal** (Applications → Utilities → Terminal), inside the project folder. If you
have not done so yet, go there first (drag the folder onto the Terminal window after typing `cd ` and a space):

```bash
cd ~/path/to/redact-your-docs
```

## 1. Choose the new version number

Versions look like `0.2.0`: *major.minor.patch*. Fixes only → raise the last number (`0.2.0` → `0.2.1`). New
features → raise the middle one and reset the last (`0.2.1` → `0.3.0`).

## 2. Write it into the project

Open these files in any text editor (TextEdit works; use *Format → Make Plain Text*) and change the number:

| File | Line to change |
|---|---|
| `pyproject.toml` | `version = "0.2.0"` (near the top) |
| `src/redactyourdocs/config.py` | `VERSION = "0.2.0"` (only if that line exists) |

Then update the lock file, which also records the version, and check everything still works:

```bash
export PATH="$HOME/.local/bin:$PATH"
uv lock
uv run pytest
uv run python scripts/smoke_test.py
```

The last command must end with `PASS: smoke test passed`.

## 3. Save the change and send it to GitHub

Replace `0.3.0` with your new number, in all three lines:

```bash
git commit -am "Release 0.3.0"
git push
git tag v0.3.0
git push origin v0.3.0
```

The tag is the version with a `v` in front. It **must** match `pyproject.toml` exactly (`version = "0.3.0"` ↔ tag
`v0.3.0`); if it does not, GitHub stops the release and says so.

## 4. Wait for GitHub (about 15–30 minutes)

Open the repository on github.com and click **Actions**. A run called **Release** appears for your tag. A green tick
means it worked; a red cross means something failed (click it to read why; nothing is published in that case).

## 5. Find the download

Click **Releases** (right-hand side of the repository's main page). The new release is called *Redact Your Docs 0.3.0*
and has four files attached:

- `RedactYourDocs-0.3.0-mac.zip` — what people download. Inside: `Redact Your Docs.app`, *How to open Redact Your Docs.txt*
  and `PASTE-INTO-YOUR-AI.md` (the note people paste into their AI with a redacted document).
- `RedactYourDocs-0.3.0-mac.zip.sha256` — its fingerprint (checksum).
- `RedactYourDocs-mac.zip` and `RedactYourDocs-mac.zip.sha256` — exactly the same zip under a name that never
  changes, so a website can use one download link for every version.

The release text already contains the install steps and the checksum. Link people to the release page, or to
`https://github.com/<owner>/redact-your-docs/releases/latest`, which always points at the newest one. For a direct
download button (the website uses this) link to:

```
https://github.com/<owner>/redact-your-docs/releases/latest/download/RedactYourDocs-mac.zip
```

It always serves the newest non-pre-release version, so the link never needs updating.

Every normal push also builds a test zip: **Actions → CI → (a run) → Artifacts**. Those are for checking only;
they expire after 14 days. Share the one on the Releases page.

## 6. Check a download is genuine (optional)

Download the zip, then in Terminal:

```bash
shasum -a 256 ~/Downloads/RedactYourDocs-0.3.0-mac.zip
```

The long code it prints must be identical to the one in the release text (and in the `.sha256` file). If you
downloaded the `.sha256` file too, this checks it for you and prints `OK`:

```bash
cd ~/Downloads && shasum -a 256 -c RedactYourDocs-0.3.0-mac.zip.sha256
```

## If something went wrong

- **Tag does not match the version** (or you tagged the wrong commit): delete the tag, fix, and tag again:

  ```bash
  git tag -d v0.3.0
  git push --delete origin v0.3.0
  # fix pyproject.toml, commit, push, then repeat step 3's last two lines
  ```

- **The Release run failed for another reason** (a flaky download, for example): open it under **Actions** and click
  **Re-run all jobs**. Running it again is safe; it replaces the files on the release instead of making a second one.
- **A test failed**: do not release. Ask a developer to look at the red step in the run.

## Building the zip on your own Mac (optional)

```bash
scripts/make_release.sh          # writes dist/RedactYourDocs-<version>-mac.zip, .sha256, release-notes.md
                                 # and the same zip as dist/RedactYourDocs-mac.zip (+ .sha256)
```

`dist/` is ignored by git, so nothing there is committed by accident.

## Turning on the website (GitHub Pages, one time)

The project website lives in the `docs/` folder. To publish it:

1. On github.com open the repository → **Settings** → **Pages** (left column).
2. Under **Build and deployment**, set **Source** to **Deploy from a branch**.
3. Set **Branch** to **main** and the folder to **/docs**, then click **Save**.
4. After a minute or two the page shows the address, usually `https://<owner>.github.io/redact-your-docs/`.

Any later change to `docs/` on `main` updates the site by itself.

## Good to know

- No passwords or secret keys are needed: the release uses GitHub's built-in token, limited to this repository.
- The app is not signed with a paid Apple certificate, so people see a "cannot be verified" message the first time
  and use **System Settings → Privacy & Security → Open Anyway**. The instructions in the zip and the release text
  explain this.
- Version tags with a suffix (`v0.4.0-beta.1`, `v0.4.0rc1`) are published as *pre-releases*, which the
  `releases/latest` link skips. The version in `pyproject.toml` must have the same suffix.
