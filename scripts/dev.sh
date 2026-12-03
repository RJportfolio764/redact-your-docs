#!/bin/sh
# Development: backend on 8731 (no auto-browser) + Vite dev server with /api proxy on 5173.
set -eu
cd "$(dirname "$0")/.."
export PATH="$HOME/.local/bin:$PATH"
uv run redactyourdocs serve --port 8731 --no-browser &
BACK=$!
trap 'kill $BACK 2>/dev/null' EXIT INT TERM
cd ui && npm run dev -- --port 5173
