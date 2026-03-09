#!/usr/bin/env python3
"""
Build a track-aware reference plan from curated ad-library captures.

Expected reference root example:

references/
  people/
    meta/
    google/
    commerce/
  icon/
    meta/
    google/
    commerce/
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Tuple


IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}
TRACK_SPECS = {
    "people": ("people", "person", "human", "model", "lifestyle", "real"),
    "icon": ("icon", "graphic", "badge", "coin", "coupon", "3d", "object"),
}
SOURCE_TOKENS = ("meta", "google", "commerce", "figma", "internal", "shared")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build a reference plan JSON for people/icon creative tracks."
    )
    parser.add_argument("--reference-root", required=True, help="Root folder containing curated references.")
    parser.add_argument(
        "--output-json",
        help="Optional output path. Defaults to <reference-root>/reference_plan.json.",
    )
    return parser.parse_args()


def collect_images(reference_root: Path) -> List[Path]:
    return sorted(
        path for path in reference_root.rglob("*") if path.is_file() and path.suffix.lower() in IMAGE_SUFFIXES
    )


def read_image_size(path: Path) -> Tuple[int, int]:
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


def infer_track(path: Path) -> str:
    haystack = " ".join(part.lower() for part in path.parts)
    for track, tokens in TRACK_SPECS.items():
        if any(token in haystack for token in tokens):
            return track
    return "unknown"


def infer_source(path: Path) -> str:
    haystack = " ".join(part.lower() for part in path.parts)
    for token in SOURCE_TOKENS:
        if token in haystack:
            return token
    return "unknown"


def score_reference(path: Path, variant: str, track: str) -> Tuple[int, float, str]:
    width, height = read_image_size(path)
    ratio_penalty = 999.0
    orientation_penalty = 4
    if width > 0 and height > 0:
        ratio = width / max(height, 1)
        target_ratio = 1.5 if variant == "landscape" else 1.0
        ratio_penalty = abs(ratio - target_ratio)
        if variant == "landscape":
            orientation_penalty = 0 if width >= height else 2
        else:
            orientation_penalty = 0 if abs(width - height) <= width * 0.2 else 1
    haystack = " ".join(part.lower() for part in path.parts)
    keyword_bonus = 0
    if any(token in haystack for token in TRACK_SPECS.get(track, ())):
        keyword_bonus -= 2
    if variant in haystack:
        keyword_bonus -= 1
    if variant == "landscape" and any(token in haystack for token in ("wide", "horizontal", "banner")):
        keyword_bonus -= 1
    if variant == "square" and any(token in haystack for token in ("square", "1x1", "1200x1200")):
        keyword_bonus -= 1
    if "commerce" in haystack:
        keyword_bonus -= 1
    return (orientation_penalty + keyword_bonus, ratio_penalty, path.name)


def classify_images(reference_root: Path) -> Dict[str, object]:
    images = collect_images(reference_root)
    if not images:
        raise FileNotFoundError(f"No images found under {reference_root}")

    grouped: Dict[str, List[dict]] = defaultdict(list)
    track_counts: Counter[str] = Counter()
    source_counts: Dict[str, Counter[str]] = defaultdict(Counter)
    unknown: List[dict] = []

    for path in images:
        track = infer_track(path)
        source = infer_source(path)
        width, height = read_image_size(path)
        record = {
            "path": str(path.resolve()),
            "filename": path.name,
            "source": source,
            "size": f"{width}x{height}" if width and height else "unknown",
        }
        if track == "unknown":
            unknown.append(record)
            continue
        grouped[track].append(record)
        track_counts[track] += 1
        source_counts[track][source] += 1

    if unknown:
        for track in TRACK_SPECS:
            if grouped.get(track):
                continue
            grouped[track] = list(unknown)
            track_counts[track] = len(unknown)
            source_counts[track]["shared"] = len(unknown)

    tracks_payload: Dict[str, object] = {}
    for track, records in grouped.items():
        variants_payload: Dict[str, dict] = {}
        paths = [Path(record["path"]) for record in records]
        for variant in ("landscape", "square"):
            ranked = sorted(paths, key=lambda path: score_reference(path, variant, track))
            candidates = [str(path.resolve()) for path in ranked[:8]]
            variants_payload[variant] = {
                "style": candidates[0] if candidates else "",
                "structure": candidates[1] if len(candidates) > 1 else (candidates[0] if candidates else ""),
                "candidates": candidates,
            }
        tracks_payload[track] = {
            "image_count": len(records),
            "sources": dict(source_counts[track]),
            "variants": variants_payload,
        }

    return {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "reference_root": str(reference_root.resolve()),
        "tracks": tracks_payload,
        "track_counts": dict(track_counts),
        "unclassified": [record["path"] for record in unknown],
    }


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> int:
    args = parse_args()
    reference_root = Path(args.reference_root).expanduser().resolve()
    if not reference_root.exists():
        raise FileNotFoundError(f"Reference root not found: {reference_root}")
    payload = classify_images(reference_root)
    output_path = (
        Path(args.output_json).expanduser().resolve()
        if args.output_json
        else reference_root / "reference_plan.json"
    )
    write_json(output_path, payload)
    print(f"reference_plan: {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
