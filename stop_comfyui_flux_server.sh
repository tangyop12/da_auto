#!/bin/zsh

set -euo pipefail

COMFY_PID_FILE="${COMFY_PID_FILE:-/tmp/comfyui_flux_server.pid}"

if [[ ! -f "$COMFY_PID_FILE" ]]; then
  echo "No ComfyUI pid file found at $COMFY_PID_FILE"
  exit 0
fi

PID="$(cat "$COMFY_PID_FILE" 2>/dev/null || true)"
if [[ -n "$PID" ]] && kill -0 "$PID" 2>/dev/null; then
  kill "$PID"
  echo "Stopped ComfyUI pid $PID"
else
  echo "No running ComfyUI process for pid file"
fi

rm -f "$COMFY_PID_FILE"
