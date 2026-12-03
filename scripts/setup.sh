#!/bin/sh
# Setup: uv (if missing) -> Python 3.12 -> dependencies -> models -> UI build. Everything stays local.
# Safe to re-run: every step is a no-op when already done (cached models, up-to-date venv, built UI).
set -eu
cd "$(dirname "$0")/.."
export PATH="$HOME/.local/bin:$PATH"

if ! command -v uv >/dev/null 2>&1; then
  echo "==> Installing uv (standalone installer, no Homebrew needed)..."
  curl -LsSf https://astral.sh/uv/install.sh | sh
  export PATH="$HOME/.local/bin:$PATH"
fi

echo "==> Python 3.12"
uv python install 3.12 --quiet

echo "==> Python dependencies"
uv sync --python 3.12 --all-groups --quiet
# Some Mac setups flag everything under dot-folders as "hidden"; Python 3.12.15+ then ignores the .pth file that
# makes `uv run redactyourdocs` importable. Clearing the flag is harmless everywhere else.
chflags -R nohidden .venv 2>/dev/null || true

echo "==> Models (first run downloads ~1-2 GB; later runs use the cache)"
uv run --quiet python -m redactyourdocs.setup_models

if [ -f ui/dist/index.html ]; then
  echo "==> UI already built"
elif command -v npm >/dev/null 2>&1; then
  echo "==> Building the UI"
  (cd ui && npm ci --silent && npm run build --silent)
else
  echo "!!  UI is not built and npm (Node.js) was not found. Install Node.js from https://nodejs.org and re-run this script." >&2
fi

echo
echo "Done. Start it with:  uv run redactyourdocs serve   (or double-click 'Start Redact Your Docs.command')"
