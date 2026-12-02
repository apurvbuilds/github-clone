#!/bin/sh
# Start Gitea and the MCP server from this repository.
set -eu

ROOT=$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)
cd "$ROOT"

if [ ! -f gitea/public/assets/img/svg/gitea-empty-checkbox.svg ]; then
  echo "Generating SVG assets..."
  make -C gitea svg
fi

if [ ! -x gitea/gitea ]; then
  echo "Building Gitea..."
  make -C gitea build
fi

mkdir -p gitea/custom/conf gitea/data
if [ ! -f gitea/custom/conf/app.ini ]; then
  cp gitea/custom/conf/app.example.ini gitea/custom/conf/app.ini
fi

if [ -f mcp/uv.lock ]; then
  (cd mcp && uv sync --locked)
fi

if [ -f .env.local ]; then
  set -a
  # shellcheck disable=SC1091
  . ./.env.local
  set +a
fi

echo "Gitea:  http://127.0.0.1:3000  (demo / demo-pass)"
echo "MCP:    http://127.0.0.1:8765/mcp"

mkdir -p gitea/data
(cd gitea && ./gitea web >>data/gitea-local.log 2>&1) &
web_pid=$!
trap 'kill "$web_pid" 2>/dev/null || true' EXIT INT TERM

i=0
until curl -fsS http://127.0.0.1:3000/api/v1/version >/dev/null 2>&1; do
  i=$((i + 1))
  if [ "$i" -gt 90 ]; then
    echo "Gitea did not become ready. See gitea/data/gitea-local.log" >&2
    exit 1
  fi
  sleep 1
done

sh mcp/seed.sh
echo "Open http://127.0.0.1:3000 as demo / demo-pass"
echo "Pull request: http://127.0.0.1:3000/demo/payments/pulls/1"
wait "$web_pid"
