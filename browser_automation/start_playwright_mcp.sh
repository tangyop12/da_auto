#!/bin/zsh

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
export PLAYWRIGHT_BROWSERS_PATH="${ROOT_DIR}/.playwright"

USER_DATA_DIR="${ROOT_DIR}/.auth/google-chrome-profile"
OUTPUT_DIR="${ROOT_DIR}/output"

mkdir -p "$USER_DATA_DIR" "$OUTPUT_DIR"

exec "${ROOT_DIR}/node_modules/.bin/playwright-mcp" \
  --browser chrome \
  --user-data-dir "$USER_DATA_DIR" \
  --output-dir "$OUTPUT_DIR" \
  --save-session \
  --save-trace \
  --shared-browser-context \
  --viewport-size "1440x960" \
  --timeout-action 15000 \
  --timeout-navigation 120000
