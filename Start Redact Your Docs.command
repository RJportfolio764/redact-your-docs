#!/bin/sh
# Developer launcher: runs Redact Your Docs from this source checkout in a Terminal window. Path-independent.
# End users get Redact Your Docs.app instead (built by packaging/mac/build_app.sh), which needs no Terminal.
cd "$(dirname "$0")" || exit 1
export PATH="$HOME/.local/bin:$PATH"

echo "Redact Your Docs"
echo "================"

if [ ! -d .venv ] || [ ! -f ui/dist/index.html ]; then
  echo "First-time setup: installing everything Redact Your Docs needs."
  echo "This takes a few minutes and about 2 GB, once. Please wait..."
  echo
  if [ -n "${REDACTYOURDOCS_DRY_RUN:-}" ]; then
    echo "[dry run] would run: sh scripts/setup.sh"
  else
    sh scripts/setup.sh || {
      echo
      echo "Setup did not finish. Scroll up for the error, then close this window and double-click again to retry."
      printf "Press Return to close... "; read -r _
      exit 1
    }
  fi
fi

if ! command -v uv >/dev/null 2>&1; then
  echo
  echo "Could not find 'uv', the tool that runs Redact Your Docs."
  echo "Fix: open Terminal and run:  curl -LsSf https://astral.sh/uv/install.sh | sh"
  echo "Then double-click 'Start Redact Your Docs.command' again."
  if [ -z "${REDACTYOURDOCS_DRY_RUN:-}" ]; then
    printf "Press Return to close... "; read -r _
  fi
  exit 1
fi

chflags -R nohidden .venv 2>/dev/null || true   # see scripts/setup.sh

echo
echo "Starting Redact Your Docs... keep this window open; close it (or click Quit Redact Your Docs in the page) to stop."
echo "Your browser will open at http://127.0.0.1:8731"
echo

if [ -n "${REDACTYOURDOCS_DRY_RUN:-}" ]; then
  echo "[dry run] would run: uv run redactyourdocs serve"
  exit 0
fi
exec uv run redactyourdocs serve
