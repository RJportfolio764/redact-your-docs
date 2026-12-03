#!/usr/bin/env bash
# Build the Mac download: dist/RedactYourDocs-<version>-mac.zip (+ .sha256 and release-notes.md), plus an identical
# copy under the stable name dist/RedactYourDocs-mac.zip (+ .sha256) so a website can always link to
# https://github.com/<owner>/redact-your-docs/releases/latest/download/RedactYourDocs-mac.zip
#
#   scripts/make_release.sh [out_dir]        # default: ./dist (gitignored)
#   scripts/make_release.sh --version        # print the version from pyproject.toml and exit
#
# Steps: read the version from pyproject.toml → run packaging/mac/build_app.sh to make Redact Your Docs.app → put the app
# , "How to open Redact Your Docs.txt" and "Paste this into your AI first.txt" (the AI part of PASTE-INTO-YOUR-AI.md, as
# plain text that opens in TextEdit) in a folder → zip it with ditto (keeps macOS permissions and bundle attributes)
# → write the SHA-256 → unzip the result again and check it. Safe to run again: earlier outputs are replaced.
#
# For testing only: REDACTYOURDOCS_BUILD_APP=/path/to/other_build_app.sh uses another builder with the same contract
# (`builder <out_dir>` must create <out_dir>/Redact Your Docs.app).
set -euo pipefail

die() { printf '\nERROR: %s\n' "$*" >&2; exit 1; }
say() { printf '==> %s\n' "$*"; }

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP_NAME="Redact Your Docs"   # the .app and what people read
FILE_NAME="RedactYourDocs"    # zip and folder names (no spaces)

read_version() {
  # the first `version = "..."` inside the [project] table of pyproject.toml
  awk '
    /^\[/ { in_project = ($0 == "[project]") }
    in_project && /^version[[:space:]]*=/ {
      line = $0
      sub(/^version[[:space:]]*=[[:space:]]*"/, "", line); sub(/".*$/, "", line)
      print line; exit
    }' "$REPO/pyproject.toml"
}

[ -f "$REPO/pyproject.toml" ] || die "pyproject.toml not found in $REPO"
VERSION="$(read_version)"
[ -n "$VERSION" ] || die "could not read the version from the [project] table of pyproject.toml"
printf '%s' "$VERSION" | grep -Eq '^[0-9]+\.[0-9]+\.[0-9]+([.+-]?[0-9A-Za-z.]+)?$' \
  || die "version '$VERSION' in pyproject.toml does not look like 1.2.3"

if [ "${1:-}" = "--version" ]; then
  printf '%s\n' "$VERSION"
  exit 0
fi
case "${1:-}" in -h|--help) sed -n '2,14p' "$0"; exit 0 ;; -*) die "unknown option: $1 (try --help)" ;; esac

# ---------------------------------------------------------------- preflight
[ "$(uname -s)" = "Darwin" ] || die "the Mac release must be built on macOS (this is $(uname -s))"
for tool in ditto shasum codesign xattr; do
  command -v "$tool" >/dev/null 2>&1 || die "'$tool' is missing (it ships with macOS)"
done

# The app reports config.VERSION; a release whose app shows another number is confusing, so stop early.
CONFIG_PY="$REPO/src/redactyourdocs/config.py"
if [ -f "$CONFIG_PY" ]; then
  CONFIG_VERSION="$(sed -n 's/^VERSION[[:space:]]*=[[:space:]]*"\([^"]*\)".*/\1/p' "$CONFIG_PY" | head -n 1)"
  if [ -n "$CONFIG_VERSION" ] && [ "$CONFIG_VERSION" != "$VERSION" ]; then
    die "version mismatch: pyproject.toml says $VERSION but src/redactyourdocs/config.py says VERSION = \"$CONFIG_VERSION\". Make them the same."
  fi
fi

BUILDER="${REDACTYOURDOCS_BUILD_APP:-$REPO/packaging/mac/build_app.sh}"
[ -f "$BUILDER" ] || die "app builder not found: $BUILDER (it should create <out_dir>/$APP_NAME.app)"

OUT="${1:-$REPO/dist}"
mkdir -p "$OUT" || die "cannot create the output folder: $OUT"
OUT="$(cd "$OUT" && pwd)"
case "$OUT/" in "$REPO/src/"*|"$REPO/ui/"*|"$REPO/packaging/"*|"$REPO/tests/"*) die "refusing to write into $OUT" ;; esac

BASENAME="$FILE_NAME-$VERSION-mac"
ZIP="$OUT/$BASENAME.zip"
SHA="$ZIP.sha256"
STABLE_BASENAME="$FILE_NAME-mac"            # same zip, a name that does not change between versions
STABLE_ZIP="$OUT/$STABLE_BASENAME.zip"
STABLE_SHA="$STABLE_ZIP.sha256"
NOTES="$OUT/release-notes.md"
# never leave an older zip behind that looks like this run's result
rm -f "$ZIP" "$SHA" "$NOTES" "$ZIP.tmp" "$STABLE_ZIP" "$STABLE_SHA" "$STABLE_ZIP.tmp"

# Build and assemble in a private temp folder, not in OUT: a project inside iCloud Drive (~/Documents, ~/Desktop)
# gets Finder/iCloud attributes added to new files, which breaks code signing ("detritus not allowed").
STAGE="$(mktemp -d "${TMPDIR:-/tmp}/redactyourdocs-release.XXXXXX")" || die "cannot create a temporary folder"
cleanup() { rm -rf "$STAGE"; }
trap cleanup EXIT
FOLDER="$STAGE/$FILE_NAME-$VERSION"       # the folder people see after double-clicking the zip
mkdir -p "$STAGE/build" "$FOLDER"

say "Redact Your Docs $VERSION → $OUT"

# ---------------------------------------------------------------- build the app
say "building $APP_NAME.app with ${BUILDER#"$REPO/"}"
if [ -x "$BUILDER" ]; then
  "$BUILDER" "$STAGE/build" || die "the app builder failed (see the messages above)"
else
  bash "$BUILDER" "$STAGE/build" || die "the app builder failed (see the messages above)"
fi

APP="$STAGE/build/$APP_NAME.app"
[ -d "$APP" ] || die "the builder finished but did not create $APP_NAME.app in its output folder"
PLIST="$APP/Contents/Info.plist"
[ -f "$PLIST" ] || die "$APP_NAME.app has no Contents/Info.plist"
EXEC_NAME="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleExecutable' "$PLIST" 2>/dev/null || true)"
[ -n "$EXEC_NAME" ] || die "Info.plist has no CFBundleExecutable"
[ -f "$APP/Contents/MacOS/$EXEC_NAME" ] || die "the app's executable Contents/MacOS/$EXEC_NAME is missing"
[ -x "$APP/Contents/MacOS/$EXEC_NAME" ] || die "the app's executable Contents/MacOS/$EXEC_NAME is not executable"
APP_VERSION="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleShortVersionString' "$PLIST" 2>/dev/null || true)"
if [ -n "$APP_VERSION" ] && [ "$APP_VERSION" != "$VERSION" ]; then
  die "the app's Info.plist says version $APP_VERSION but pyproject.toml says $VERSION"
fi

# ---------------------------------------------------------------- check what is inside before shipping it
say "checking the app for things that must never ship"
LEAKS="$(cd "$APP" && find . \( -name .venv -o -name '.venv.*' -o -name node_modules -o -name .git -o -name .claude \
          -o -name .pytest_cache -o -name .ruff_cache -o -name '*.redacted.*' -o -name report.json \
          -o -path '*/tests/fixtures/out' -o -name '.env' -o -name '.env.*' \) -print | head -n 20)"
[ -z "$LEAKS" ] || die "the app contains files that must not be shipped:
$LEAKS"
# the build machine's home folder (e.g. /Users/yourname) inside any file means a hardcoded local path
if [ -n "${HOME:-}" ] && [ "$HOME" != "/" ] && grep -rIl --fixed-strings "$HOME/" "$APP" >/dev/null 2>&1; then
  die "the app contains this computer's home folder path ($HOME/) in:
$(grep -rIl --fixed-strings "$HOME/" "$APP" | sed "s|^$APP/|  |" | head -n 10)"
fi
JUNK="$(cd "$APP" && find . \( -name .DS_Store -o -name __pycache__ \) -print | head -n 5)"
[ -z "$JUNK" ] || printf 'warning: the app contains build leftovers (harmless, but packaging/mac/build_app.sh could skip them):\n%s\n' "$JUNK" >&2

# A signed bundle whose signature no longer matches its files is reported by macOS as "damaged" (no Open Anyway).
SIGNED=""
if codesign -dv "$APP" >/dev/null 2>&1; then
  SIGNED=1
  codesign --verify --deep --strict "$APP" 2>&1 \
    || die "$APP_NAME.app is signed but its signature does not match its contents; macOS would call it damaged"
  say "code signature is consistent"
else
  say "app is unsigned (expected: people use Privacy & Security → Open Anyway)"
fi

# ---------------------------------------------------------------- assemble the folder inside the zip
ditto "$APP" "$FOLDER/$APP_NAME.app"
xattr -dr com.apple.quarantine "$FOLDER/$APP_NAME.app" 2>/dev/null || true
# The note people paste into ChatGPT/Claude together with a redacted document, so the AI understands the tokens.
# Shipped as plain .txt (opens in TextEdit, not in a code editor): three steps, then the part of PASTE-INTO-YOUR-AI.md
# below its "---" line. The app's "Copy text for AI" puts the same note in front of the document by itself.
PASTE_SRC="PASTE-INTO-YOUR-AI.md"
PASTE_NOTE="Paste this into your AI first.txt"
[ -f "$REPO/$PASTE_SRC" ] || die "$PASTE_SRC not found in $REPO"
NOTE_BODY="$(awk 'found { print } /^---[[:space:]]*$/ && !found { found = 1 }' "$REPO/$PASTE_SRC" | sed -e '/./,$!d')"
[ -n "$(printf '%s' "$NOTE_BODY" | tr -d '[:space:]')" ] || die "$PASTE_SRC has no text below its '---' line"
# The texts below are written with plain heredocs, not "$(cat <<'X' ...)": inside $( ) bash 3.2 (macOS /bin/bash)
# miscounts the apostrophes in "don't", "it's" and fails with "unexpected EOF while looking for matching '".
{
cat <<'END_STEPS'
Paste this into your AI first
=============================

Easiest: in Redact Your Docs, keep "Include instructions for the AI" ticked
(it is ticked by default) and use "Copy text for AI". The instructions below
are then already in front of your document, and you can skip this file.

Otherwise:
1. Open this file (it opens in TextEdit).
2. Press Cmd+A, then Cmd+C, to copy everything.
3. Paste it into ChatGPT, Claude or another AI before your redacted document.

------------------------------------------------------------------------------
END_STEPS
printf '\n%s\n' "$NOTE_BODY"
} > "$FOLDER/$PASTE_NOTE"

PRIVACY="Privacy: your documents never leave your Mac. Redact Your Docs runs only on this computer; the one-time setup downloads software and models, never your files."

{
cat <<'END_HOWTO'
How to open Redact Your Docs
============================

1. Check your Mac.
   Click the Apple menu (top left) > About This Mac.
   "Chip" must say Apple M1 or newer (M2, M3, M4 ...), and macOS must be
   14 (Sonoma) or newer. Macs with an Intel processor cannot run it.

2. Drag Redact Your Docs into your Applications folder.

3. Double-click Redact Your Docs.
   Your Mac says Apple could not verify it is free of malware. This message
   appears for every app that is not paid for through Apple's $99-a-year
   developer program. It does not mean something is wrong.
   - Click Done. (Do NOT click Move to Trash.)
   - Click the Apple menu > System Settings > Privacy & Security.
   - Scroll down. Next to the message about Redact Your Docs, click
     Open Anyway.
   - Click Open Anyway again, then enter your password or use Touch ID.
   If you don't see Open Anyway: double-click the app again, click Done,
   and go back to Privacy & Security within a minute.

4. The first time: setup.
   One small message appears. Click OK.
   After that, NO window and NO Dock icon appear. That's normal: Redact Your
   Docs is setting itself up in the background (it downloads about 1.5 GB, once).
   - If your Mac asks whether to allow notifications, click Allow.
   - Don't open the app again while it sets up.
   - Wait. This can take up to 20 minutes.
   - Your web browser opens by itself when it's ready.

5. Next time: double-click Redact Your Docs. The page opens in seconds.
   Closed the browser tab? Just double-click the app again.

6. To stop Redact Your Docs: click Quit at the top right of the page.

7. Step-by-step guide with pictures: see the Redact Your Docs website.
END_HOWTO
printf '\n%s\n' "$PRIVACY"
} > "$FOLDER/How to open Redact Your Docs.txt"

# ---------------------------------------------------------------- zip + checksum (replace earlier outputs)
say "zipping $BASENAME.zip"
ditto -c -k --sequesterRsrc --keepParent "$FOLDER" "$STAGE/$BASENAME.zip" || die "ditto could not create the zip"
{ mv "$STAGE/$BASENAME.zip" "$ZIP.tmp" && mv "$ZIP.tmp" "$ZIP"; } || die "cannot write $ZIP"
( cd "$OUT" && shasum -a 256 "$BASENAME.zip" > "$BASENAME.zip.sha256" )
SHA256="$(cut -d ' ' -f 1 "$SHA")"

# ---------------------------------------------------------------- unzip again and check the result
say "checking the zip"
mkdir -p "$STAGE/verify"
ditto -x -k "$ZIP" "$STAGE/verify" || die "the zip that was just made cannot be unpacked"
V_APP="$STAGE/verify/$FILE_NAME-$VERSION/$APP_NAME.app"
[ -d "$V_APP" ] || die "the zip does not contain $FILE_NAME-$VERSION/$APP_NAME.app"
[ -x "$V_APP/Contents/MacOS/$EXEC_NAME" ] || die "the app's executable lost its executable permission in the zip"
[ -f "$STAGE/verify/$FILE_NAME-$VERSION/How to open Redact Your Docs.txt" ] || die "the zip is missing 'How to open Redact Your Docs.txt'"
[ -f "$STAGE/verify/$FILE_NAME-$VERSION/$PASTE_NOTE" ] || die "the zip is missing '$PASTE_NOTE'"
[ ! -e "$STAGE/verify/$FILE_NAME-$VERSION/$PASTE_SRC" ] || die "the zip still contains $PASTE_SRC (it ships as '$PASTE_NOTE')"
grep -qF -- "$(printf '%s\n' "$NOTE_BODY" | head -n 1)" "$STAGE/verify/$FILE_NAME-$VERSION/$PASTE_NOTE" \
  || die "'$PASTE_NOTE' in the zip does not contain the note for the AI"
if [ -n "$SIGNED" ]; then
  codesign --verify --deep --strict "$V_APP" 2>&1 \
    || die "the app's signature did not survive zipping; macOS would call the downloaded app damaged"
  say "signature still valid after unzipping"
fi
( cd "$OUT" && shasum -a 256 -c "$BASENAME.zip.sha256" >/dev/null ) || die "checksum check failed"

# ---------------------------------------------------------------- stable-named copy for "latest/download" links
{ cp "$ZIP" "$STABLE_ZIP.tmp" && mv "$STABLE_ZIP.tmp" "$STABLE_ZIP"; } || die "cannot write $STABLE_ZIP"
( cd "$OUT" && shasum -a 256 "$STABLE_BASENAME.zip" > "$STABLE_BASENAME.zip.sha256" \
    && shasum -a 256 -c "$STABLE_BASENAME.zip.sha256" >/dev/null ) || die "checksum check of $STABLE_BASENAME.zip failed"
[ "$(cut -d ' ' -f 1 "$STABLE_SHA")" = "$SHA256" ] || die "$STABLE_BASENAME.zip is not identical to $BASENAME.zip"

# ---------------------------------------------------------------- release notes (used by .github/workflows/release.yml)
# shellcheck disable=SC2016  # the backticks below are Markdown, not command substitution
{
  printf '## Redact Your Docs %s for Mac\n\n' "$VERSION"
  printf 'Download **%s.zip** below, double-click it to unpack, then follow these steps ' "$BASENAME"
  printf '(they are also in the zip as "How to open Redact Your Docs.txt").\n\n'
  printf '1. Check your Mac: Apple menu → **About This Mac**. **Chip** must say Apple M1 or newer, and macOS must be 14 or newer.\n'
  printf '2. Drag **Redact Your Docs** into your **Applications** folder.\n'
  printf '3. Double-click it. Your Mac says Apple could not verify it is free of malware (this appears for every app not paid '
  printf 'for through the $99-a-year Apple developer program). Click **Done** (not Move to Trash), then Apple menu → '
  printf '**System Settings → Privacy & Security**, scroll down, click **Open Anyway**, then **Open Anyway** again and enter '
  printf 'your password or use Touch ID.\n'
  printf '4. The first time, one small message appears: click **OK**. Then no window and no Dock icon appear; that is normal. '
  printf 'Allow notifications if asked, do not open the app again, and wait up to 20 minutes: your browser opens by itself.\n'
  printf '5. Next time, double-click the app and the page opens in seconds. To stop it, click **Quit** at the top right of the page.\n'
  printf '6. With ChatGPT, Claude or another AI: use **Copy text for AI** with **Include instructions for the AI** ticked, '
  printf 'or paste **%s** (also in the zip) before the redacted document.\n\n' "$PASTE_NOTE"
  printf '%s\n\n' "$PRIVACY"
  printf '### Check your download (optional)\n\n'
  printf 'SHA-256 of `%s.zip` (and of `%s.zip`, the same file under a name that stays the same for every version):\n\n```\n%s\n```\n\n' "$BASENAME" "$STABLE_BASENAME" "$SHA256"
  printf 'In Terminal, in the folder with the download: `shasum -a 256 %s.zip` must print the same value.\n' "$BASENAME"
} > "$NOTES"

if [ -n "${GITHUB_OUTPUT:-}" ]; then
  { echo "version=$VERSION"; echo "zip=$ZIP"; echo "sha256_file=$SHA"; echo "sha256=$SHA256"; echo "notes=$NOTES"
    echo "stable_zip=$STABLE_ZIP"; echo "stable_sha256_file=$STABLE_SHA"; } >> "$GITHUB_OUTPUT"
fi

SIZE="$(du -h "$ZIP" | cut -f 1 | tr -d ' ')"
say "done"
printf '    %s  (%s)\n    %s\n    %s\n    %s\n    %s\n    sha256 %s\n' \
  "$ZIP" "$SIZE" "$SHA" "$STABLE_ZIP" "$STABLE_SHA" "$NOTES" "$SHA256"
