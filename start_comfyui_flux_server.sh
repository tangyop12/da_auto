#!/bin/zsh

set -euo pipefail

COMFY_PY="/Users/yanadoo/Documents/ComfyUI/.venv/bin/python"
COMFY_ROOT="/Applications/ComfyUI.app/Contents/Resources/ComfyUI"
COMFY_BASE="/Users/yanadoo/Documents/ComfyUI"
COMFY_USER="/Users/yanadoo/Documents/ComfyUI/user"
COMFY_INPUT="/Users/yanadoo/Documents/ComfyUI/input"
COMFY_OUTPUT="/Users/yanadoo/Documents/ComfyUI/output"
COMFY_FRONTEND="/Applications/ComfyUI.app/Contents/Resources/ComfyUI/web_custom_versions/desktop_app"
COMFY_DB="sqlite:////Users/yanadoo/Documents/ComfyUI/user/comfyui.db"
COMFY_EXTRA_MODELS="/Users/yanadoo/Library/Application Support/ComfyUI/extra_models_config.yaml"
COMFY_SHIMS_SRC="/Users/yanadoo/Desktop/4:4분기 UA 회고/vendor/comfyui_shims"
COMFY_SHIMS="/tmp/comfyui_shims"
COMFY_PORT="${COMFY_PORT:-8188}"
COMFY_HOST="${COMFY_HOST:-127.0.0.1}"
COMFY_LOG="${COMFY_LOG:-/tmp/comfyui_flux_server.log}"
COMFY_PID_FILE="${COMFY_PID_FILE:-/tmp/comfyui_flux_server.pid}"
COMFY_DEVICE_MODE="${COMFY_DEVICE_MODE:-mps}"

mkdir -p "$COMFY_INPUT" "$COMFY_OUTPUT" "$COMFY_USER"
mkdir -p "$COMFY_SHIMS"
cp "$COMFY_SHIMS_SRC/sitecustomize.py" "$COMFY_SHIMS/sitecustomize.py"

export AIOHTTP_NO_EXTENSIONS=1
export DISABLE_SQLALCHEMY_CEXT_RUNTIME=1
export PYTORCH_ENABLE_MPS_FALLBACK="${PYTORCH_ENABLE_MPS_FALLBACK:-1}"
export PYTHONPATH="${COMFY_SHIMS}${PYTHONPATH:+:$PYTHONPATH}"

if [[ -f "$COMFY_PID_FILE" ]]; then
  OLD_PID="$(cat "$COMFY_PID_FILE" 2>/dev/null || true)"
  if [[ -n "$OLD_PID" ]] && kill -0 "$OLD_PID" 2>/dev/null; then
    echo "ComfyUI already running on PID $OLD_PID"
    exit 0
  fi
fi

COMMAND=(
  "$COMFY_PY" "$COMFY_ROOT/main.py"
  --listen "$COMFY_HOST"
  --port "$COMFY_PORT"
  --base-directory "$COMFY_BASE"
  --user-directory "$COMFY_USER"
  --input-directory "$COMFY_INPUT"
  --output-directory "$COMFY_OUTPUT"
  --database-url "$COMFY_DB"
  --front-end-root "$COMFY_FRONTEND"
  --disable-auto-launch
  --disable-assets-autoscan
  --disable-api-nodes
  --log-stdout
)

if [[ "$COMFY_DEVICE_MODE" == "cpu" ]]; then
  COMMAND+=(--cpu)
else
  COMMAND+=(--force-fp16 --lowvram --cpu-vae)
fi

nohup "${COMMAND[@]}" > "$COMFY_LOG" 2>&1 &

echo $! > "$COMFY_PID_FILE"
echo "Started ComfyUI on ${COMFY_HOST}:${COMFY_PORT}"
echo "PID: $(cat "$COMFY_PID_FILE")"
echo "Log: $COMFY_LOG"
echo "Device mode: $COMFY_DEVICE_MODE"
