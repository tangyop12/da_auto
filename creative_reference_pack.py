#!/usr/bin/env python3
"""
Summarize a directory of ad-reference images for the creative generation pipeline.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from collections import Counter
from pathlib import Path
from typing import Dict, List


IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Inspect a directory of reference ad images and emit a compact JSON summary."
    )
    parser.add_argument("--reference-dir", required=True, help="Directory containing reference ad images.")
    parser.add_argument(
        "--output-json",
        help="Optional output JSON path. Defaults to <reference-dir>/reference_pack_summary.json.",
    )
    parser.add_argument(
        "--source-label",
        default="manual_reference_pack",
        help="Human-readable source label such as meta_ad_library or google_transparency_center.",
    )
    return parser.parse_args()


def collect_images(reference_dir: Path) -> List[Path]:
    return sorted(
        path for path in reference_dir.rglob("*") if path.is_file() and path.suffix.lower() in IMAGE_SUFFIXES
    )


def describe_orientation(width: int, height: int) -> str:
    if width == height:
        return "square"
    return "landscape" if width > height else "portrait"


def read_image_size(path: Path) -> tuple[int, int]:
    process = subprocess.run(
        ["sips", "-g", "pixelWidth", "-g", "pixelHeight", str(path)],
        text=True,
        capture_output=True,
        check=False,
    )
    if process.returncode != 0:
        return (0, 0)
    width_match = re.search(r"pixelWidth:\s+(\d+)", process.stdout)
    height_match = re.search(r"pixelHeight:\s+(\d+)", process.stdout)
    if not width_match or not height_match:
        return (0, 0)
    return (int(width_match.group(1)), int(height_match.group(1)))


def summarize(reference_dir: Path, source_label: str) -> Dict[str, object]:
    images = collect_images(reference_dir)
    if not images:
        raise FileNotFoundError(f"No image files found under {reference_dir}")

    orientation_counter: Counter[str] = Counter()
    size_counter: Counter[str] = Counter()
    records = []

    for image_path in images:
        width, height = read_image_size(image_path)
        orientation = describe_orientation(width, height) if width and height else "unknown"
        size = f"{width}x{height}" if width and height else "unknown"

        orientation_counter[orientation] += 1
        size_counter[size] += 1
        records.append(
            {
                "path": str(image_path.resolve()),
                "filename": image_path.name,
                "size": size,
                "orientation": orientation,
            }
        )

    return {
        "generated_at": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
        "source_label": source_label,
        "reference_dir": str(reference_dir.resolve()),
        "image_count": len(records),
        "orientations": dict(orientation_counter),
        "sizes": dict(size_counter),
        "images": records,
    }


def write_json(path: Path, payload: Dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> int:
    args = parse_args()
    reference_dir = Path(args.reference_dir).expanduser().resolve()
    if not reference_dir.exists():
        raise FileNotFoundError(f"Reference directory not found: {reference_dir}")
    payload = summarize(reference_dir, args.source_label)
    output_path = (
        Path(args.output_json).expanduser().resolve()
        if args.output_json
        else reference_dir / "reference_pack_summary.json"
    )
    write_json(output_path, payload)
    print(f"reference_pack_summary: {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
