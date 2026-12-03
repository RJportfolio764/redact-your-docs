#!/bin/sh
# Build Redact Your Docs.app from this checkout.
#
#   packaging/mac/build_app.sh <out_dir>      ->  <out_dir>/Redact Your Docs.app   (an existing one is replaced)
#
# The bundle holds a shell launcher (Contents/MacOS/RedactYourDocs, from launcher.sh), the icon, and the engine
# (Contents/Resources/engine: src/, ui/dist/, pyproject.toml, uv.lock, README.md, LICENSE, PASTE-INTO-YOUR-AI.md).
# No venv, models or Python are bundled: the launcher installs them per user on first run. ui/dist must already be
# built (it is committed). The result is ad-hoc signed; zip it with `ditto -c -k --keepParent` so the signature
# (stored partly in extended attributes for a script executable) survives.
#
# The bundle is assembled and signed in a private temp folder, then copied to <out_dir> and verified again there.
# If signing or either verification fails the script exits non-zero and leaves no app behind: a bundle whose
# signature does not match its files is reported by macOS as "damaged" (no Open Anyway). Use an <out_dir> outside
# iCloud Drive (not ~/Documents or ~/Desktop with Desktop & Documents sync on): iCloud adds Finder info / extended
# attributes to files it syncs, which codesign rejects ("resource fork, Finder information, or similar detritus").
set -eu

if [ $# -ne 1 ] || [ -z "$1" ]; then
  echo "usage: $0 <out_dir>" >&2
  exit 2
fi

HERE=$(cd "$(dirname "$0")" && pwd -P)
ROOT=$(cd "$HERE/../.." && pwd -P)
mkdir -p "$1"
OUT=$(cd "$1" && pwd -P)
FINAL="$OUT/Redact Your Docs.app"
STAGE=$(mktemp -d "${TMPDIR:-/tmp}/redactyourdocs-build.XXXXXX")
trap 'rm -rf "$STAGE"' EXIT
APP="$STAGE/Redact Your Docs.app"

die() {
  echo "error: $*" >&2
  exit 1
}

# Refuse an <out_dir> inside iCloud Drive or another File Provider folder (Dropbox, OneDrive, … under
# ~/Library/CloudStorage): the sync engine adds com.apple.FinderInfo / com.apple.fileprovider.* attributes to the
# bundle seconds after it is written, which breaks the signature ("damaged") even though it verified at first.
synced_root() {
  _d=$1
  while [ -n "$_d" ] && [ "$_d" != "/" ]; do
    case "$_d" in
      "$HOME/Library/Mobile Documents"|"$HOME/Library/CloudStorage") echo "$_d"; return 0 ;;
    esac
    if xattr "$_d" 2>/dev/null | grep -q '^com\.apple\.file-provider-domain-id$'; then
      echo "$_d"
      return 0
    fi
    _d=$(dirname "$_d")
  done
  return 1
}
if SYNCED=$(synced_root "$OUT"); then
  die "$OUT is inside a synced folder ($SYNCED, iCloud Drive or similar).
       The sync service adds extended attributes to the app after it is built, which breaks its signature and makes
       macOS call it damaged. Build into a folder outside it, for example:
         $0 \"\$(mktemp -d)\"        or        $0 ~/Developer/redactyourdocs-dist"
fi

VERSION=$(sed -n 's/^version *= *"\([^"]*\)".*/\1/p' "$ROOT/pyproject.toml" | head -n 1)
[ -n "$VERSION" ] || { echo "error: no version in pyproject.toml" >&2; exit 1; }
PYVERSION=$(sed -n 's/^VERSION *= *"\([^"]*\)".*/\1/p' "$ROOT/src/redactyourdocs/config.py")
[ "$VERSION" = "$PYVERSION" ] || { echo "error: pyproject version $VERSION != config.VERSION $PYVERSION" >&2; exit 1; }
[ -f "$ROOT/ui/dist/index.html" ] || { echo "error: ui/dist is not built (cd ui && npm ci && npm run build)" >&2; exit 1; }
for f in pyproject.toml uv.lock README.md LICENSE PASTE-INTO-YOUR-AI.md; do
  [ -f "$ROOT/$f" ] || { echo "error: missing $f" >&2; exit 1; }
done

echo "==> Building Redact Your Docs $VERSION (staging in $STAGE)"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources/engine"

sed "s/@VERSION@/$VERSION/g" "$HERE/Info.plist.in" >"$APP/Contents/Info.plist"
plutil -lint "$APP/Contents/Info.plist" >/dev/null
printf 'APPL????' >"$APP/Contents/PkgInfo"
cp "$HERE/launcher.sh" "$APP/Contents/MacOS/RedactYourDocs"
chmod 755 "$APP/Contents/MacOS/RedactYourDocs"
cp "$HERE/RedactYourDocs.icns" "$APP/Contents/Resources/RedactYourDocs.icns"

ENGINE="$APP/Contents/Resources/engine"
# caches, macOS/iCloud noise ("file 2.py" duplicates) and anything hidden stay out
copy_tree() {
  rsync -a --exclude='__pycache__' --exclude='*.pyc' --exclude='.*' --exclude='* [0-9]' --exclude='* [0-9].*' \
    "$ROOT/$1/" "$ENGINE/$1/"
}
copy_tree src
copy_tree ui/dist
for f in pyproject.toml uv.lock README.md LICENSE PASTE-INTO-YOUR-AI.md; do
  cp "$ROOT/$f" "$ENGINE/$f"
done

# ENGINE_ID changes whenever any engine file changes: the launcher re-installs the package only then.
HASH=$(cd "$ENGINE" && find . -type f | LC_ALL=C sort | while IFS= read -r f; do shasum -a 256 "$f"; done \
       | shasum -a 256 | cut -c1-16)
printf '%s-%s\n' "$VERSION" "$HASH" >"$ENGINE/ENGINE_ID"

chmod -R u+rwX,go+rX,go-w "$APP"
# Finder info / iCloud attributes make codesign refuse the bundle ("detritus not allowed")
xattr -cr "$APP"

echo "==> Ad-hoc signing"
codesign --force --deep -s - "$APP" || die "ad-hoc signing failed (see the codesign message above)"
codesign --verify --deep --strict "$APP" || die "the freshly signed app does not verify"

echo "==> Copying to $FINAL"
rm -rf "$FINAL"
ditto "$APP" "$FINAL"
if ! codesign --verify --deep --strict "$FINAL"; then
  rm -rf "$FINAL"
  die "the signature no longer verifies after copying to $OUT (macOS would call the app damaged), so it was removed.
       This happens when <out_dir> is inside iCloud Drive (e.g. ~/Documents or ~/Desktop with Desktop & Documents
       sync on): iCloud adds extended attributes to synced files. Build into a folder outside iCloud instead, e.g.
       $0 \"\$(mktemp -d)\" or $0 ~/Developer/redactyourdocs-dist"
fi

echo "==> Done: $FINAL ($(du -sh "$FINAL" | cut -f1), engine $(cat "$FINAL/Contents/Resources/engine/ENGINE_ID"))"
