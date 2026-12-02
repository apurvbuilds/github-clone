#!/bin/sh
set -eu
ROOT=$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)
cd "$ROOT/gitea"
if [ ! -x ./gitea ]; then
  make build
fi
exec ./gitea web
