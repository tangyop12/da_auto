#!/bin/zsh

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"

USER_DATA_DIR="${CHATGPT_CHROME_USER_DATA_DIR:-$HOME/Library/Application Support/Google/Chrome}"
PROFILE_DIR="${CHATGPT_CHROME_PROFILE_DIR:-Profile 1}"

exec "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
  --user-data-dir="$USER_DATA_DIR" \
  --profile-directory="$PROFILE_DIR" \
  --remote-debugging-port=9222 \
  --new-window \
  https://chatgpt.com
