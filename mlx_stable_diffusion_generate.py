#!/usr/bin/env python3
"""
Generate a single image with the vendored Apple MLX stable diffusion example,
while allowing explicit output width and height.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import mlx.core as mx
import mlx.nn as nn
import numpy as np
from PIL import Image
from tqdm import tqdm


ROOT = Path(__file__).resolve().parent
VENDOR_SD = ROOT / "vendor" / "mlx_stable_diffusion"
sys.path.insert(0, str(VENDOR_SD))

from stable_diffusion import StableDiffusion, StableDiffusionXL  # noqa: E402


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate an image with MLX SD/SDXL.")
    parser.add_argument("prompt")
    parser.add_argument("--model", choices=["sdxl", "sd"], default="sdxl")
    parser.add_argument("--width", type=int, required=True)
    parser.add_argument("--height", type=int, required=True)
    parser.add_argument("--steps", type=int)
    parser.add_argument("--cfg", type=float)
    parser.add_argument("--negative-prompt", default="")
    parser.add_argument("--float16", action="store_true", default=True)
    parser.add_argument("--quantize", action="store_true")
    parser.add_argument("--output", required=True)
    parser.add_argument("--seed", type=int)
    parser.add_argument("--verbose", action="store_true")
    return parser.parse_args()


def clamp_pixels(value: int) -> int:
    return max(64, (value // 64) * 64)


def main() -> int:
    args = parse_args()
    width = clamp_pixels(args.width)
    height = clamp_pixels(args.height)
    latent_size = (height // 8, width // 8)

    if args.model == "sdxl":
        sd = StableDiffusionXL("stabilityai/sdxl-turbo", float16=args.float16)
        if args.quantize:
            nn.quantize(sd.text_encoder_1, class_predicate=lambda _, m: isinstance(m, nn.Linear))
            nn.quantize(sd.text_encoder_2, class_predicate=lambda _, m: isinstance(m, nn.Linear))
            nn.quantize(sd.unet, group_size=32, bits=8)
        cfg = args.cfg or 0.0
        steps = args.steps or 2
    else:
        sd = StableDiffusion("stabilityai/stable-diffusion-2-1-base", float16=args.float16)
        if args.quantize:
            nn.quantize(sd.text_encoder, class_predicate=lambda _, m: isinstance(m, nn.Linear))
            nn.quantize(sd.unet, group_size=32, bits=8)
        cfg = args.cfg or 7.5
        steps = args.steps or 50

    latents = sd.generate_latents(
        args.prompt,
        n_images=1,
        cfg_weight=cfg,
        num_steps=steps,
        seed=args.seed,
        negative_text=args.negative_prompt,
        latent_size=latent_size,
    )
    for x_t in tqdm(latents, total=steps):
        mx.eval(x_t)

    decoded = sd.decode(x_t)
    mx.eval(decoded)
    image = Image.fromarray(np.array((decoded[0] * 255).astype(mx.uint8)))
    output_path = Path(args.output).expanduser().resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    image.save(output_path)

    if args.verbose:
        print(f"output={output_path}")
        print(f"size={width}x{height}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
