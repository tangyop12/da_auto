#!/bin/zsh

set -euo pipefail

TARGET_DIR="/Users/yanadoo/Documents/ComfyUI/models/checkpoints/FLUX1"
TARGET_FILE="$TARGET_DIR/flux1-schnell-fp8.safetensors"
SOURCE_URL="https://huggingface.co/Comfy-Org/flux1-schnell/resolve/main/flux1-schnell-fp8.safetensors"

mkdir -p "$TARGET_DIR"
curl -L -C - -o "$TARGET_FILE" "$SOURCE_URL"
