#!/usr/bin/env bash
# Time to first successful call (TTFSC) from a FRESH clone: clone -> install -> start -> first useful API response.
set -euo pipefail
REPO="${1:-https://github.com/pushkarc20/ledgerhound.git}"
PORT="${PORT:-8765}"
WORK="$(mktemp -d)"
SERVER=""
cleanup() { [ -n "$SERVER" ] && kill "$SERVER" 2>/dev/null || true; rm -rf "$WORK"; }
trap cleanup EXIT

t0=$(date +%s)
git clone --quiet --depth 1 "$REPO" "$WORK/ledgerhound"
cd "$WORK/ledgerhound"
uv sync --quiet
t_install=$(date +%s)

uv run python -m ledgerhound.api serve --port "$PORT" > "$WORK/server.log" 2>&1 &
SERVER=$!
until curl -sf "http://127.0.0.1:$PORT/v1/health" > /dev/null; do sleep 0.2; done
t_ready=$(date +%s)

DS=$(curl -sf -X POST "http://127.0.0.1:$PORT/v1/datasets/sample" \
  -H 'Content-Type: application/json' -H 'X-Ledgerhound-Client: quickstart' -d '{"seed": 42}' \
  | python3 -c 'import sys, json; print(json.load(sys.stdin)["dataset_id"])')
curl -sf "http://127.0.0.1:$PORT/v1/datasets/$DS/findings?kind=price_increase" > /dev/null
t_done=$(date +%s)

echo "clone + install:          $((t_install - t0))s"
echo "server ready:             $((t_ready - t0))s"
echo "first successful call:    $((t_done - t0))s  (time to first successful call)"
