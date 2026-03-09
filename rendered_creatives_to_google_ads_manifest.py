#!/usr/bin/env python3
"""
Convert rendered creative PNGs into a Google Ads creative sync manifest.
"""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import Dict, List


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build a Google Ads manifest from creative_payload.json + rendered PNGs."
    )
    parser.add_argument("--creative-payload", required=True, help="Path to creative_payload.json.")
    parser.add_argument("--renders-dir", required=True, help="Directory containing rendered PNGs.")
    parser.add_argument(
        "--output-csv",
        default="agent_reports/google_ads_creative_from_renderer.csv",
        help="Output CSV path for google_ads_creative_sync.py.",
    )
    return parser.parse_args()


def find_rendered_images(renders_dir: Path, frame_entries: List[dict]) -> List[str]:
    image_paths: List[str] = []
    for frame in frame_entries:
        export_filename = frame["export_filename"]
        render_path = renders_dir / export_filename
        if render_path.exists():
            image_paths.append(str(render_path.resolve()))
    return image_paths


def build_rows(payload: dict, renders_dir: Path) -> List[Dict[str, str]]:
    rows: List[Dict[str, str]] = []
    for entry in payload["entries"]:
        images = find_rendered_images(renders_dir, entry["frames"])
        row: Dict[str, str] = {
            "creative_id": entry["creative_id"],
            "status": "READY",
            "asset_mode": entry.get("asset_mode", "REPLACE"),
            "campaign_name": entry.get("campaign_name") or "",
            "campaign_id": entry.get("campaign_id") or "",
            "ad_group_names": "|".join(entry.get("ad_group_names") or []),
            "mandatory_ad_text": entry.get("mandatory_ad_text") or "",
        }

        for index, headline in enumerate(entry.get("headlines") or [], start=1):
            row[f"headline_{index}"] = headline
        for index, description in enumerate(entry.get("descriptions") or [], start=1):
            row[f"description_{index}"] = description
        for index, image_path in enumerate(images, start=1):
            row[f"image_{index}"] = image_path

        rows.append(row)
    return rows


def write_rows(output_csv: Path, rows: List[Dict[str, str]]) -> Path:
    fieldnames = [
        "creative_id",
        "status",
        "asset_mode",
        "campaign_name",
        "campaign_id",
        "ad_group_names",
        "mandatory_ad_text",
    ]
    fieldnames.extend([f"headline_{index}" for index in range(1, 6)])
    fieldnames.extend([f"description_{index}" for index in range(1, 6)])
    fieldnames.extend([f"image_{index}" for index in range(1, 21)])

    output_csv.parent.mkdir(parents=True, exist_ok=True)
    with output_csv.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    return output_csv


def main() -> int:
    args = parse_args()
    payload_path = Path(args.creative_payload).expanduser().resolve()
    renders_dir = Path(args.renders_dir).expanduser().resolve()
    output_csv = Path(args.output_csv).expanduser().resolve()

    payload = json.loads(payload_path.read_text(encoding="utf-8"))
    rows = build_rows(payload, renders_dir)
    write_rows(output_csv, rows)
    print(output_csv)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
