#!/bin/zsh

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"

exec codex mcp add playwright-local -- "${ROOT_DIR}/start_playwright_mcp.sh"
