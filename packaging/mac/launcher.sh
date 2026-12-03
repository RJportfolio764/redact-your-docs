#!/bin/sh
# Redact Your Docs.app launcher, installed as Redact Your Docs.app/Contents/MacOS/RedactYourDocs by packaging/mac/build_app.sh.
#
# What it does, without ever showing a Terminal window:
#   1. If a Redact Your Docs server is already running (server.json: pid alive + URL answers), open it in the browser.
#   2. Otherwise make sure the per-user install is current, outside the (read-only) app bundle:
#        ~/Library/Application Support/Redact Your Docs/bin/uv      uv, if no usable uv exists (official installer)
#        ~/Library/Application Support/Redact Your Docs/python/     Python 3.12 managed by uv
#        ~/Library/Application Support/Redact Your Docs/venv/       non-editable install of Contents/Resources/engine
#      and re-sync only when the engine changed (ENGINE_ID vs. engine.stamp); download the models once per engine.
#   3. Start `redactyourdocs serve` detached; it opens the browser once it listens. Wait for it, then exit.
# Feedback goes through macOS notifications and dialogs; everything is logged to ~/Library/Logs/Redact Your Docs/.
# No document content is ever logged here.
#
# Overrides (mainly for testing): REDACTYOURDOCS_DATA, REDACTYOURDOCS_CACHE (same meaning as for the Python package),
# REDACTYOURDOCS_APP_HOME (where uv/python/venv go; default = data dir), REDACTYOURDOCS_LOG_DIR,
# REDACTYOURDOCS_LAUNCH_NO_UI=1 (no dialogs/notifications, no browser), REDACTYOURDOCS_UV_VERSION, UV_CACHE_DIR.

set -u
umask 077

ORIG_PATH="${PATH:-}"
PATH="/usr/bin:/bin:/usr/sbin:/sbin"
export PATH

CONTENTS=$(cd "$(dirname "$0")/.." && pwd -P) || exit 1
ENGINE="$CONTENTS/Resources/engine"
ENGINE_ID=$(cat "$ENGINE/ENGINE_ID" 2>/dev/null || echo "unknown")

DATA="${REDACTYOURDOCS_DATA:-$HOME/Library/Application Support/Redact Your Docs}"
APP_HOME="${REDACTYOURDOCS_APP_HOME:-$DATA}"
CACHE="${REDACTYOURDOCS_CACHE:-$HOME/Library/Caches/redactyourdocs}"
LOGS="${REDACTYOURDOCS_LOG_DIR:-$HOME/Library/Logs/Redact Your Docs}"
NO_UI="${REDACTYOURDOCS_LAUNCH_NO_UI:-}"
UV_PINNED="${REDACTYOURDOCS_UV_VERSION:-0.13.1}"
PY_VERSION="3.12"

VENV="$APP_HOME/venv"
RUNTIME="$DATA/server.json"
LOCK="$APP_HOME/launch.lock"
ENGINE_STAMP="$APP_HOME/engine.stamp"
MODELS_STAMP="$APP_HOME/models.stamp"
SETUP_LOG="$LOGS/setup.log"
SERVER_LOG="$LOGS/server.log"

# uv: keep its Python, cache and venv out of the user's shell setup and out of the app bundle.
export UV_PROJECT_ENVIRONMENT="$VENV"
export UV_PYTHON_INSTALL_DIR="$APP_HOME/python"
export UV_PYTHON_PREFERENCE="only-managed"
export UV_PYTHON_BIN_DIR="$APP_HOME/python/bin"   # `uv python install` would otherwise add ~/.local/bin/python3.12
export UV_CACHE_DIR="${UV_CACHE_DIR:-$CACHE/uv}"
export UV_NO_MODIFY_PATH=1
export PYTHONDONTWRITEBYTECODE=1
# the server reads the UI from the bundle; set on every launch so moving or updating the app just works
export REDACTYOURDOCS_UI_DIST="$ENGINE/ui/dist"

# ------------------------------------------------------------------------------------------------ helpers
ts() { date '+%Y-%m-%d %H:%M:%S'; }

log() {
  printf '%s [launcher] %s\n' "$(ts)" "$*" >>"$SETUP_LOG" 2>/dev/null
  printf '%s\n' "$*"
}

notify() {
  log "notice: $1"
  [ -n "$NO_UI" ] && return 0
  osascript - "$1" >/dev/null 2>&1 <<'EOF' &
on run argv
  display notification (item 1 of argv) with title "Redact Your Docs"
end run
EOF
}

# A dialog that does not block setup (closes itself after two minutes).
inform() {
  log "dialog: $1"
  [ -n "$NO_UI" ] && return 0
  osascript - "$1" >/dev/null 2>&1 <<'EOF' &
on run argv
  activate
  display dialog (item 1 of argv) with title "Redact Your Docs" buttons {"OK"} default button "OK" with icon note giving up after 120
end run
EOF
}

# The end of every setup/start failure dialog: what to try, and what to do when it keeps failing.
RETRY_HINT="Check your internet connection and free space, then open Redact Your Docs again — it continues where it stopped. If it keeps failing, click Show log and send it to the person who shared the app."

# fail MESSAGE [LOGFILE]: plain-English dialog with "Show log" / "Try again later", then exit.
fail() {
  _msg=$1
  _log=${2:-$SETUP_LOG}
  log "ERROR: $_msg (details: $_log)"
  if [ -z "$NO_UI" ]; then
    _btn=$(osascript - "$_msg" 2>/dev/null <<'EOF'
on run argv
  activate
  set r to display dialog (item 1 of argv) with title "Redact Your Docs" buttons {"Show log", "Try again later"} default button "Try again later" with icon caution
  return button returned of r
end run
EOF
)
    if [ "$_btn" = "Show log" ]; then
      open -a Console "$_log" 2>/dev/null || open -e "$_log"
    fi
  fi
  exit 1
}

open_url() {
  if [ -n "$NO_UI" ]; then
    log "would open $1 in the browser (REDACTYOURDOCS_LAUNCH_NO_UI)"
  else
    log "opening $1"
    open "$1"
  fi
}

# Sets RUNNING_PID / RUNNING_URL if server.json describes a live Redact Your Docs server that answers.
running_server() {
  [ -f "$RUNTIME" ] || return 1
  _pid=$(sed -n 's/.*"pid": *\([0-9][0-9]*\).*/\1/p' "$RUNTIME")
  _url=$(sed -n 's/.*"url": *"\(http:\/\/127\.0\.0\.1:[0-9][0-9]*\)".*/\1/p' "$RUNTIME")
  [ -n "$_pid" ] && [ -n "$_url" ] || return 1
  kill -0 "$_pid" 2>/dev/null || return 1
  # index.html carries the API token: only look for the marker, never store or log the page
  curl -fsS --noproxy '*' --max-time 3 "$_url/" 2>/dev/null | grep -q 'name="redactyourdocs-token"' || return 1
  RUNNING_PID=$_pid
  RUNNING_URL=$_url
  return 0
}

uv_ok() {  # uv new enough for the flags used below (>= 0.5)
  [ -x "$1" ] || return 1
  _v=$("$1" --version 2>/dev/null | sed -n 's/^uv \([0-9][0-9]*\)\.\([0-9][0-9]*\).*/\1 \2/p')
  [ -n "$_v" ] || return 1
  set -- $_v
  [ "$1" -gt 0 ] || [ "$2" -ge 5 ]
}

find_uv() {
  for _c in "$APP_HOME/bin/uv" "$HOME/.local/bin/uv" "$(PATH="$ORIG_PATH" command -v uv 2>/dev/null)" \
            /opt/homebrew/bin/uv /usr/local/bin/uv "$HOME/.cargo/bin/uv"; do
    if [ -n "$_c" ] && uv_ok "$_c"; then
      UV=$_c
      return 0
    fi
  done
  return 1
}

install_uv() {
  notify "Step 1 of 4: downloading the installer tool (uv)…"
  log "installing uv $UV_PINNED into $APP_HOME/bin with the official installer"
  _inst="$APP_HOME/uv-installer.sh"
  curl -LsSf --proto '=https' --tlsv1.2 "https://astral.sh/uv/$UV_PINNED/install.sh" -o "$_inst" >>"$SETUP_LOG" 2>&1 \
    || return 1
  # UV_NO_MODIFY_PATH: never touch the user's shell profile. UV_DISABLE_UPDATE: no updater receipt in ~/.config.
  env UV_INSTALL_DIR="$APP_HOME/bin" UV_NO_MODIFY_PATH=1 UV_DISABLE_UPDATE=1 sh "$_inst" >>"$SETUP_LOG" 2>&1
  _rc=$?
  rm -f "$_inst"
  [ $_rc -eq 0 ] && uv_ok "$APP_HOME/bin/uv" && UV="$APP_HOME/bin/uv"
}

free_kb() { df -Pk "$1" 2>/dev/null | awk 'NR==2 {print $4}'; }

# One-time move from the product's former name (RedactLocal), before any new folder exists: keeps presets, restore
# maps, custom patterns and the ~1.2 GB model cache. Never overwrites an existing folder; skipped when the matching
# REDACTYOURDOCS_DATA / REDACTYOURDOCS_CACHE override is set. Same rules as config.migrate_legacy_dirs in the package.
LEGACY_DATA="$HOME/Library/Application Support/RedactLocal"
LEGACY_CACHE="$HOME/Library/Caches/redactlocal"
MIGRATED=""

move_legacy() {  # move_legacy OLD NEW: rename OLD to NEW if OLD is a folder and NEW does not exist yet
  [ -d "$1" ] && [ ! -e "$2" ] && [ ! -L "$2" ] || return 1
  mkdir -p "$(dirname "$2")" 2>/dev/null
  if mv "$1" "$2" 2>/dev/null; then
    MIGRATED="$MIGRATED moved $1 to $2;"
    return 0
  fi
  printf 'warning: could not move %s to %s\n' "$1" "$2" >&2
  return 1
}

if [ -z "${REDACTYOURDOCS_DATA:-}" ] && [ -d "$LEGACY_DATA" ] && [ ! -e "$DATA" ]; then
  _old_pid=$(sed -n 's/.*"pid": *\([0-9][0-9]*\).*/\1/p' "$LEGACY_DATA/server.json" 2>/dev/null)
  if [ -n "$_old_pid" ] && kill -0 "$_old_pid" 2>/dev/null; then
    [ -z "$NO_UI" ] && osascript -e 'display dialog "The older version of this app (RedactLocal) is still running. Click Quit on its page, then open Redact Your Docs again." with title "Redact Your Docs" buttons {"OK"} with icon caution' >/dev/null 2>&1
    printf 'error: RedactLocal is still running (pid %s); quit it first\n' "$_old_pid" >&2
    exit 1
  fi
  if move_legacy "$LEGACY_DATA" "$DATA"; then
    # the old app's venv, Python and engine stamp were made for the old package name: install this engine from
    # scratch. models.stamp is reset, not deleted: the models are checked again, announced as an update.
    rm -rf "$DATA/venv" "$DATA/python" "$DATA/engine.stamp" "$DATA/launch.lock"
    [ -f "$DATA/models.stamp" ] && printf 'migrated\n' >"$DATA/models.stamp"
  fi
fi
if [ -z "${REDACTYOURDOCS_CACHE:-}" ]; then
  move_legacy "$LEGACY_CACHE" "$CACHE"
fi

# ------------------------------------------------------------------------------------------------ start
mkdir -p "$LOGS" "$APP_HOME" 2>/dev/null || {
  [ -z "$NO_UI" ] && osascript -e 'display dialog "Redact Your Docs cannot create its folders in your Library folder." with title "Redact Your Docs" buttons {"OK"} with icon stop' >/dev/null 2>&1
  exit 1
}
chmod 700 "$APP_HOME" "$LOGS" 2>/dev/null
# keep logs small
for _f in "$SETUP_LOG" "$SERVER_LOG"; do
  if [ -f "$_f" ] && [ "$(wc -c <"$_f")" -gt 5000000 ]; then mv -f "$_f" "$_f.1"; fi
done

T0=$(date +%s)
log "launch: Redact Your Docs engine $ENGINE_ID from $CONTENTS"
[ -n "$MIGRATED" ] && log "migrated from RedactLocal:$MIGRATED"

if running_server; then
  log "already running (pid $RUNNING_PID)"
  open_url "$RUNNING_URL"
  exit 0
fi

if [ "$(uname -m)" != "arm64" ] && [ "$(sysctl -n hw.optional.arm64 2>/dev/null)" != "1" ]; then
  fail "Redact Your Docs needs a Mac with Apple silicon (M1 or newer). This Mac has an Intel processor, which the AI components Redact Your Docs uses no longer support."
fi
if [ ! -f "$ENGINE/pyproject.toml" ] || [ ! -f "$ENGINE/ui/dist/index.html" ]; then
  fail "This copy of Redact Your Docs is incomplete. Please download it again."
fi

# one launcher at a time (a second double-click while setting up just says so)
if ! mkdir "$LOCK" 2>/dev/null; then
  _other=$(cat "$LOCK/pid" 2>/dev/null)
  if [ -n "$_other" ] && kill -0 "$_other" 2>/dev/null; then
    # LOCK/setup exists while the first launcher installs or updates (see below): that can take many minutes
    if [ -f "$LOCK/setup" ]; then
      log "second launch during setup (launcher pid $_other)"
      inform "Redact Your Docs is still setting up. Your browser will open by itself when it's ready."
    else
      notify "Redact Your Docs is already starting. Your browser will open when it is ready."
    fi
    exit 0
  fi
  rm -rf "$LOCK"
  mkdir "$LOCK" 2>/dev/null || fail "Redact Your Docs could not start (lock folder $LOCK)."
fi
echo $$ >"$LOCK/pid"
trap 'rm -rf "$LOCK"' EXIT
trap 'exit 130' INT TERM HUP

# another launcher may have started the server while we waited for the lock
if running_server; then
  open_url "$RUNNING_URL"
  exit 0
fi

# ------------------------------------------------------------------------------------------------ install / update
NEED_SYNC=""
[ -x "$VENV/bin/redactyourdocs" ] && [ -x "$VENV/bin/python" ] || NEED_SYNC=1
[ "$(cat "$ENGINE_STAMP" 2>/dev/null)" = "$ENGINE_ID" ] || NEED_SYNC=1
NEED_MODELS=""
[ "$(cat "$MODELS_STAMP" 2>/dev/null)" = "$ENGINE_ID" ] || NEED_MODELS=1

if [ -n "$NEED_SYNC$NEED_MODELS" ]; then
  : >"$LOCK/setup"   # tells a second double-click that setup is in progress
  if [ ! -f "$MODELS_STAMP" ]; then
    _kb=$(free_kb "$APP_HOME")
    if [ -n "$_kb" ] && [ "$_kb" -lt 4000000 ]; then
      fail "Redact Your Docs needs about 4 GB of free disk space to set itself up the first time. Free up some space, then open Redact Your Docs again."
    fi
    inform "Redact Your Docs is setting itself up. This happens only the first time: it downloads a local AI model and its tools (about 1.5 GB) and can take up to 20 minutes. After that, everything runs offline on this Mac.

No window and no Dock icon appear while it works — that's normal. If your Mac asks, allow notifications. Don't open the app again.

Your browser opens by itself when it's ready. You can keep using your Mac in the meantime."
  else
    notify "Updating Redact Your Docs… this can take a few minutes."
  fi
  log "setup: sync=${NEED_SYNC:-no} models=${NEED_MODELS:-no}"
fi

if [ -n "$NEED_SYNC" ]; then
  if ! find_uv; then
    install_uv || fail "Redact Your Docs could not download its installer tool. It needs an internet connection the first time it starts.

$RETRY_HINT"
  fi
  log "using uv at $UV ($("$UV" --version 2>/dev/null))"

  notify "Step 2 of 4: getting Python ${PY_VERSION}…"
  "$UV" python install "$PY_VERSION" >>"$SETUP_LOG" 2>&1 \
    || fail "Redact Your Docs could not download Python, which it needs to run.

$RETRY_HINT"

  notify "Step 3 of 4: installing the components (a few minutes)…"
  # --no-editable: the venv gets a copy of the package, so the app can be moved or replaced afterwards.
  # --reinstall-package: the engine changed (new ENGINE_ID) even if its version number did not.
  "$UV" sync --project "$ENGINE" --frozen --no-dev --no-editable --python "$PY_VERSION" \
      --reinstall-package redactyourdocs >>"$SETUP_LOG" 2>&1 \
    || fail "Redact Your Docs could not install its components.

$RETRY_HINT"
  [ -x "$VENV/bin/redactyourdocs" ] || fail "The installation is incomplete.

$RETRY_HINT"
  printf '%s\n' "$ENGINE_ID" >"$ENGINE_STAMP"
fi

if [ -n "$NEED_MODELS" ]; then
  if [ -f "$MODELS_STAMP" ]; then
    notify "Checking the detection models…"
  else
    notify "Step 4 of 4: downloading the local AI model, GLiNER2 PII (about 1.2 GB)…"
  fi
  REDACTYOURDOCS_CACHE="$CACHE" "$VENV/bin/python" -m redactyourdocs.setup_models >>"$SETUP_LOG" 2>&1 \
    || fail "Redact Your Docs could not download its detection models.

$RETRY_HINT"
  printf '%s\n' "$ENGINE_ID" >"$MODELS_STAMP"
fi

# ------------------------------------------------------------------------------------------------ serve
[ -n "${REDACTYOURDOCS_CACHE:-}" ] || export REDACTYOURDOCS_CACHE="$CACHE"
# the server loads the models from the local cache only, and Hugging Face gets no usage pings (serve sets these too)
export HF_HUB_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1
set --
[ -n "$NO_UI" ] && set -- --no-browser
printf '%s [launcher] starting server (engine %s)\n' "$(ts)" "$ENGINE_ID" >>"$SERVER_LOG"
# detached: no terminal, stdin closed, survives this script; `serve` opens the browser itself once it listens
nohup "$VENV/bin/redactyourdocs" serve "$@" >>"$SERVER_LOG" 2>&1 </dev/null &
SERVER_PID=$!
log "server pid $SERVER_PID"

_waited=0
_told=""
while :; do
  if ! kill -0 "$SERVER_PID" 2>/dev/null; then
    fail "Redact Your Docs stopped while starting.

$RETRY_HINT" "$SERVER_LOG"
  fi
  if running_server && [ "$RUNNING_PID" = "$SERVER_PID" ]; then
    log "ready at $RUNNING_URL after $(( $(date +%s) - T0 ))s"
    exit 0
  fi
  if [ $_waited -ge 30 ] && [ -z "$_told" ]; then   # ~3 s
    notify "Starting Redact Your Docs… your browser will open in a moment."
    _told=1
  fi
  if [ $_waited -ge 1800 ]; then   # ~3 min
    fail "Redact Your Docs is taking unusually long to start.

$RETRY_HINT" "$SERVER_LOG"
  fi
  sleep 0.1
  _waited=$((_waited + 1))
done
