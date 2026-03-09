#!/usr/bin/env python3
"""
Bulk-create Google App ads from a local CSV or Google Sheet manifest.

The workflow is designed for App campaigns already running in Google Ads:
- one manifest row = one creative pack
- one creative pack fan-outs into one new APP_AD per target ad group
- image refs can be local files or existing Google Ads asset resource names
- dry-run uses GoogleAdsService.mutate(validate_only=True) so the live API
  validates the full asset + ad payload without changing the account
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from google.api_core import protobuf_helpers


STATUS_READY_VALUES = {"", "1", "true", "yes", "y", "ready", "active"}
STATUS_SKIP_VALUES = {"0", "false", "no", "n", "skip", "hold", "paused"}
HEADLINE_LIMIT = 30
DESCRIPTION_LIMIT = 90
MANDATORY_TEXT_LIMIT = 80
DEFAULT_STATE_PATH = "agent_reports/google_ads_creative_state.json"
DEFAULT_OUTPUT_DIR = "agent_reports/google_ads_creative_sync"
MAX_HEADLINES = 5
MAX_DESCRIPTIONS = 5
MAX_IMAGES = 20
ASSET_MODES = {"REPLACE", "MERGE"}


@dataclass
class ManifestContext:
    rows: List[dict]
    source_label: str
    asset_root: Path


@dataclass
class ImageSpec:
    raw_value: str
    kind: str
    path: Optional[Path] = None
    resource_name: Optional[str] = None
    mime_type: Optional[str] = None
    width: Optional[int] = None
    height: Optional[int] = None
    file_size: Optional[int] = None
    sha256: Optional[str] = None
    data: Optional[bytes] = None

    @property
    def dedupe_key(self) -> str:
        if self.kind == "existing_asset":
            return self.resource_name or self.raw_value
        return self.sha256 or self.raw_value


@dataclass
class CreativeRow:
    row_number: int
    creative_id: str
    status: str
    asset_mode: str
    campaign_name: Optional[str]
    campaign_id: Optional[str]
    ad_group_names: List[str]
    mandatory_ad_text: str
    headlines: List[str]
    descriptions: List[str]
    image_specs: List[ImageSpec]
    warnings: List[str] = field(default_factory=list)


@dataclass
class AdGroupTarget:
    campaign_id: str
    campaign_name: str
    campaign_status: str
    ad_group_id: str
    ad_group_name: str
    ad_group_status: str
    ad_group_resource_name: str


@dataclass
class ExistingAppAd:
    ad_group_id: str
    ad_group_name: str
    ad_group_ad_resource_name: str
    ad_group_ad_status: str
    ad_id: str
    ad_resource_name: str
    mandatory_ad_text: str
    headlines: List[str]
    descriptions: List[str]
    image_asset_resource_names: List[str]


@dataclass
class RowExecutionResult:
    creative_id: str
    row_number: int
    campaign_name: Optional[str]
    campaign_id: Optional[str]
    dry_run: bool
    skipped: bool
    status: str
    targeted_ad_groups: List[str]
    uploaded_ad_resource_names: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    error: Optional[str] = None


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Sync image/text creative packs into Google App campaigns."
    )
    source_group = parser.add_mutually_exclusive_group(required=True)
    source_group.add_argument("--csv", help="Local manifest CSV path.")
    source_group.add_argument("--sheet-url", help="Google Sheets URL for the manifest.")
    source_group.add_argument("--sheet-id", help="Google Sheets id for the manifest.")
    parser.add_argument("--gid", help="Google Sheets gid when using --sheet-id.")
    parser.add_argument(
        "--asset-root",
        help="Base directory for local image paths. Defaults to CSV parent or cwd.",
    )
    parser.add_argument(
        "--customer-id",
        required=True,
        help="Google Ads customer ID that owns the app campaigns.",
    )
    parser.add_argument(
        "--google-ads-yaml",
        default=str(Path("~/google-ads.yaml").expanduser()),
        help="Path to google-ads.yaml.",
    )
    parser.add_argument(
        "--state-path",
        default=DEFAULT_STATE_PATH,
        help="JSON file used to prevent duplicate re-uploads.",
    )
    parser.add_argument(
        "--output-dir",
        default=DEFAULT_OUTPUT_DIR,
        help="Directory for JSON execution reports.",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Actually create assets + ads. Without this flag the script runs validate-only.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Ignore duplicate protection in the local state file.",
    )
    parser.add_argument(
        "--creative-id",
        action="append",
        dest="creative_ids",
        help="Run only the specified creative_id. Repeat the flag to target multiple ids.",
    )
    parser.add_argument(
        "--campaign-filter",
        action="append",
        help="Restrict execution to exact campaign names after manifest parsing.",
    )
    parser.add_argument(
        "--list-targets",
        action="store_true",
        help="Print current campaign/ad group inventory and exit.",
    )
    return parser.parse_args()


def normalize_header(value: str) -> str:
    lowered = value.strip().lower().replace("\ufeff", "")
    lowered = re.sub(r"[^a-z0-9]+", "_", lowered)
    return lowered.strip("_")


def split_values(raw_value: str) -> List[str]:
    if not raw_value:
        return []
    values = re.split(r"[|,]", raw_value)
    return [value.strip() for value in values if value.strip()]


def fetch_google_sheet_csv(sheet_id: str, gid: str) -> str:
    url = f"https://docs.google.com/spreadsheets/d/{sheet_id}/export?format=csv&gid={gid}"
    with urllib.request.urlopen(url, timeout=30) as response:
        return response.read().decode("utf-8-sig")


def extract_sheet_id_and_gid(sheet_url: str) -> Tuple[str, str]:
    sheet_id_match = re.search(r"/spreadsheets/d/([a-zA-Z0-9-_]+)", sheet_url)
    if not sheet_id_match:
        raise ValueError(f"Could not parse sheet id from URL: {sheet_url}")
    parsed = urllib.parse.urlparse(sheet_url)
    query_params = urllib.parse.parse_qs(parsed.query)
    gid = ""
    if "gid" in query_params and query_params["gid"]:
        gid = query_params["gid"][0]
    else:
        gid_match = re.search(r"#gid=(\d+)", sheet_url)
        if gid_match:
            gid = gid_match.group(1)
    if not gid:
        raise ValueError("Could not determine gid from --sheet-url.")
    return sheet_id_match.group(1), gid


def read_csv_rows(csv_text: str) -> List[dict]:
    reader = csv.DictReader(csv_text.splitlines())
    return list(reader)


def load_manifest(args: argparse.Namespace) -> ManifestContext:
    if args.csv:
        csv_path = Path(args.csv).expanduser().resolve()
        if not csv_path.exists():
            raise FileNotFoundError(f"Manifest CSV not found: {csv_path}")
        csv_text = csv_path.read_text(encoding="utf-8-sig")
        asset_root = (
            Path(args.asset_root).expanduser().resolve()
            if args.asset_root
            else csv_path.parent
        )
        return ManifestContext(
            rows=read_csv_rows(csv_text),
            source_label=f"csv:{csv_path}",
            asset_root=asset_root,
        )

    if args.sheet_url:
        sheet_id, gid = extract_sheet_id_and_gid(args.sheet_url)
    else:
        if not args.gid:
            raise ValueError("--gid is required when using --sheet-id.")
        sheet_id = args.sheet_id
        gid = args.gid

    try:
        csv_text = fetch_google_sheet_csv(sheet_id, gid)
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Failed to download manifest sheet: {exc}") from exc

    asset_root = (
        Path(args.asset_root).expanduser().resolve()
        if args.asset_root
        else Path.cwd()
    )
    return ManifestContext(
        rows=read_csv_rows(csv_text),
        source_label=f"google_sheet:{sheet_id}#gid={gid}",
        asset_root=asset_root,
    )


def ordered_slot_values(row: dict, prefix: str) -> List[str]:
    slots: List[Tuple[int, str]] = []
    for key, value in row.items():
        normalized = normalize_header(key)
        match = re.fullmatch(rf"{prefix}_?(\d+)", normalized)
        if match:
            slots.append((int(match.group(1)), (value or "").strip()))
    return [value for _, value in sorted(slots) if value]


def detect_png_dimensions(data: bytes) -> Optional[Tuple[int, int]]:
    if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    width = int.from_bytes(data[16:20], "big")
    height = int.from_bytes(data[20:24], "big")
    return width, height


def detect_jpeg_dimensions(data: bytes) -> Optional[Tuple[int, int]]:
    if len(data) < 4 or data[0:2] != b"\xff\xd8":
        return None
    index = 2
    while index + 9 < len(data):
        if data[index] != 0xFF:
            index += 1
            continue
        while index < len(data) and data[index] == 0xFF:
            index += 1
        if index >= len(data):
            break
        marker = data[index]
        index += 1
        if marker in {0xD8, 0xD9}:
            continue
        if index + 1 >= len(data):
            break
        segment_length = int.from_bytes(data[index : index + 2], "big")
        if segment_length < 2 or index + segment_length > len(data):
            break
        if marker in {
            0xC0,
            0xC1,
            0xC2,
            0xC3,
            0xC5,
            0xC6,
            0xC7,
            0xC9,
            0xCA,
            0xCB,
            0xCD,
            0xCE,
            0xCF,
        }:
            if index + 7 >= len(data):
                break
            height = int.from_bytes(data[index + 3 : index + 5], "big")
            width = int.from_bytes(data[index + 5 : index + 7], "big")
            return width, height
        index += segment_length
    return None


def detect_image_metadata(path: Path) -> ImageSpec:
    data = path.read_bytes()
    sha256 = hashlib.sha256(data).hexdigest()
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        dimensions = detect_png_dimensions(data)
        mime_type = "IMAGE_PNG"
    elif data.startswith(b"\xff\xd8"):
        dimensions = detect_jpeg_dimensions(data)
        mime_type = "IMAGE_JPEG"
    else:
        raise ValueError(f"Only PNG and JPEG are supported for local images: {path}")
    if not dimensions:
        raise ValueError(f"Could not determine image dimensions for: {path}")
    width, height = dimensions
    return ImageSpec(
        raw_value=str(path),
        kind="local_file",
        path=path,
        mime_type=mime_type,
        width=width,
        height=height,
        file_size=len(data),
        sha256=sha256,
        data=data,
    )


def resolve_image_specs(raw_values: Sequence[str], asset_root: Path) -> List[ImageSpec]:
    resolved: List[ImageSpec] = []
    seen: set[str] = set()
    for raw_value in raw_values:
        stripped = raw_value.strip()
        if not stripped:
            continue
        if stripped.startswith("customers/") and "/assets/" in stripped:
            image_spec = ImageSpec(
                raw_value=stripped,
                kind="existing_asset",
                resource_name=stripped,
            )
        else:
            path = Path(stripped).expanduser()
            if not path.is_absolute():
                path = (asset_root / path).resolve()
            if not path.exists():
                raise FileNotFoundError(f"Image not found: {path}")
            image_spec = detect_image_metadata(path)
        if image_spec.dedupe_key in seen:
            continue
        seen.add(image_spec.dedupe_key)
        resolved.append(image_spec)
    return resolved


def parse_manifest_row(row: dict, row_number: int, asset_root: Path) -> Optional[CreativeRow]:
    normalized = {normalize_header(key): (value or "").strip() for key, value in row.items()}
    status = normalized.get("status", "").lower()
    if status in STATUS_SKIP_VALUES:
        return None
    if status and status not in STATUS_READY_VALUES:
        raise ValueError(
            f"Row {row_number}: unsupported status '{normalized.get('status', '')}'."
        )

    creative_id = normalized.get("creative_id") or normalized.get("id")
    if not creative_id:
        raise ValueError(f"Row {row_number}: creative_id is required.")

    asset_mode = (normalized.get("asset_mode") or "REPLACE").upper()
    if asset_mode not in ASSET_MODES:
        raise ValueError(
            f"Row {row_number} ({creative_id}): asset_mode must be one of {sorted(ASSET_MODES)}."
        )

    headlines = ordered_slot_values(row, "headline")
    descriptions = ordered_slot_values(row, "description")
    raw_images = ordered_slot_values(row, "image")

    if not headlines:
        raise ValueError(f"Row {row_number} ({creative_id}): at least one headline is required.")
    if not descriptions:
        raise ValueError(
            f"Row {row_number} ({creative_id}): at least one description is required."
        )

    image_specs = resolve_image_specs(raw_images, asset_root)
    warnings: List[str] = []
    if len(headlines) > MAX_HEADLINES and asset_mode == "REPLACE":
        raise ValueError(
            f"Row {row_number} ({creative_id}): REPLACE mode supports up to {MAX_HEADLINES} headlines."
        )
    if len(descriptions) > MAX_DESCRIPTIONS and asset_mode == "REPLACE":
        raise ValueError(
            f"Row {row_number} ({creative_id}): REPLACE mode supports up to {MAX_DESCRIPTIONS} descriptions."
        )
    if len(image_specs) > MAX_IMAGES and asset_mode == "REPLACE":
        raise ValueError(
            f"Row {row_number} ({creative_id}): REPLACE mode supports up to {MAX_IMAGES} images."
        )
    for headline in headlines:
        if len(headline) > HEADLINE_LIMIT:
            raise ValueError(
                f"Row {row_number} ({creative_id}): headline exceeds {HEADLINE_LIMIT} chars: {headline}"
            )
    for description in descriptions:
        if len(description) > DESCRIPTION_LIMIT:
            raise ValueError(
                f"Row {row_number} ({creative_id}): description exceeds {DESCRIPTION_LIMIT} chars: {description}"
            )
    mandatory_ad_text = normalized.get("mandatory_ad_text", "")
    if mandatory_ad_text and len(mandatory_ad_text) > MANDATORY_TEXT_LIMIT:
        raise ValueError(
            f"Row {row_number} ({creative_id}): mandatory_ad_text exceeds "
            f"{MANDATORY_TEXT_LIMIT} chars: {mandatory_ad_text}"
        )

    campaign_name = normalized.get("campaign_name") or normalized.get("campaign")
    campaign_id = normalized.get("campaign_id")
    if not campaign_name and not campaign_id:
        raise ValueError(
            f"Row {row_number} ({creative_id}): campaign_name or campaign_id is required."
        )

    ad_group_names = split_values(
        normalized.get("ad_group_names") or normalized.get("ad_groups", "")
    )

    return CreativeRow(
        row_number=row_number,
        creative_id=creative_id,
        status=normalized.get("status", "") or "READY",
        asset_mode=asset_mode,
        campaign_name=campaign_name or None,
        campaign_id=campaign_id or None,
        ad_group_names=ad_group_names,
        mandatory_ad_text=mandatory_ad_text,
        headlines=headlines,
        descriptions=descriptions,
        image_specs=image_specs,
        warnings=warnings,
    )


def load_creative_rows(context: ManifestContext) -> List[CreativeRow]:
    parsed_rows: List[CreativeRow] = []
    for index, row in enumerate(context.rows, start=2):
        creative_row = parse_manifest_row(row, index, context.asset_root)
        if creative_row:
            parsed_rows.append(creative_row)
    return parsed_rows


def load_google_ads_client(yaml_path: str):
    from google.ads.googleads.client import GoogleAdsClient

    return GoogleAdsClient.load_from_storage(yaml_path, version="v21")


def fetch_ad_group_inventory(client, customer_id: str) -> List[AdGroupTarget]:
    google_ads_service = client.get_service("GoogleAdsService")
    query = """
        SELECT
          campaign.id,
          campaign.name,
          campaign.status,
          ad_group.id,
          ad_group.name,
          ad_group.status,
          ad_group.resource_name
        FROM ad_group
        WHERE campaign.status != REMOVED
          AND ad_group.status != REMOVED
        ORDER BY campaign.id, ad_group.id
    """
    rows = google_ads_service.search(customer_id=customer_id, query=query)
    inventory: List[AdGroupTarget] = []
    for row in rows:
        inventory.append(
            AdGroupTarget(
                campaign_id=str(row.campaign.id),
                campaign_name=row.campaign.name,
                campaign_status=row.campaign.status.name,
                ad_group_id=str(row.ad_group.id),
                ad_group_name=row.ad_group.name,
                ad_group_status=row.ad_group.status.name,
                ad_group_resource_name=row.ad_group.resource_name,
            )
        )
    return inventory


def print_inventory(inventory: Sequence[AdGroupTarget]) -> None:
    print("campaign_id,campaign_name,campaign_status,ad_group_id,ad_group_name,ad_group_status")
    for target in inventory:
        print(
            ",".join(
                [
                    target.campaign_id,
                    target.campaign_name,
                    target.campaign_status,
                    target.ad_group_id,
                    target.ad_group_name,
                    target.ad_group_status,
                ]
            )
        )


def build_inventory_indexes(
    inventory: Sequence[AdGroupTarget],
) -> Tuple[Dict[str, List[AdGroupTarget]], Dict[str, List[AdGroupTarget]]]:
    by_campaign_id: Dict[str, List[AdGroupTarget]] = {}
    by_campaign_name: Dict[str, List[AdGroupTarget]] = {}
    for target in inventory:
        by_campaign_id.setdefault(target.campaign_id, []).append(target)
        by_campaign_name.setdefault(target.campaign_name.casefold(), []).append(target)
    return by_campaign_id, by_campaign_name


def resolve_targets(
    creative_row: CreativeRow,
    inventory_by_campaign_id: Dict[str, List[AdGroupTarget]],
    inventory_by_campaign_name: Dict[str, List[AdGroupTarget]],
) -> List[AdGroupTarget]:
    if creative_row.campaign_id:
        campaign_targets = inventory_by_campaign_id.get(creative_row.campaign_id, [])
    else:
        campaign_targets = inventory_by_campaign_name.get(
            (creative_row.campaign_name or "").casefold(),
            [],
        )
    if not campaign_targets:
        identifier = creative_row.campaign_id or creative_row.campaign_name
        raise ValueError(f"{creative_row.creative_id}: campaign not found: {identifier}")

    if creative_row.ad_group_names:
        wanted = {name.casefold() for name in creative_row.ad_group_names}
        selected = [
            target
            for target in campaign_targets
            if target.ad_group_name.casefold() in wanted
        ]
        missing = wanted - {target.ad_group_name.casefold() for target in selected}
        if missing:
            missing_display = ", ".join(sorted(missing))
            raise ValueError(
                f"{creative_row.creative_id}: ad groups not found in campaign: {missing_display}"
            )
        return selected

    enabled_targets = [
        target for target in campaign_targets if target.ad_group_status == "ENABLED"
    ]
    if enabled_targets:
        return enabled_targets
    return campaign_targets


def load_state(path: Path) -> dict:
    if not path.exists():
        return {"version": 1, "entries": {}}
    return json.loads(path.read_text(encoding="utf-8"))


def save_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def state_key(customer_id: str, creative_id: str, ad_group_id: str) -> str:
    return f"{customer_id}:{creative_id}:{ad_group_id}"


def create_ad_text_asset(client, text: str):
    ad_text_asset = client.get_type("AdTextAsset")
    ad_text_asset.text = text
    return ad_text_asset


def create_ad_image_asset(client, resource_name: str):
    ad_image_asset = client.get_type("AdImageAsset")
    ad_image_asset.asset = resource_name
    return ad_image_asset


def fetch_existing_app_ads(
    client,
    customer_id: str,
    targets: Sequence[AdGroupTarget],
) -> Dict[str, ExistingAppAd]:
    if not targets:
        return {}

    google_ads_service = client.get_service("GoogleAdsService")
    ad_group_ids = ",".join(target.ad_group_id for target in targets)
    query = f"""
        SELECT
          ad_group.id,
          ad_group.name,
          ad_group_ad.resource_name,
          ad_group_ad.status,
          ad_group_ad.ad.id,
          ad_group_ad.ad.resource_name,
          ad_group_ad.ad.app_ad.mandatory_ad_text,
          ad_group_ad.ad.app_ad.headlines,
          ad_group_ad.ad.app_ad.descriptions,
          ad_group_ad.ad.app_ad.images
        FROM ad_group_ad
        WHERE ad_group.id IN ({ad_group_ids})
          AND ad_group_ad.status != REMOVED
          AND ad_group_ad.ad.type = APP_AD
    """
    rows = google_ads_service.search(customer_id=customer_id, query=query)
    best_by_ad_group: Dict[str, Tuple[int, ExistingAppAd]] = {}
    status_rank = {"ENABLED": 0, "PAUSED": 1}

    for row in rows:
        ad_group_id = str(row.ad_group.id)
        current = ExistingAppAd(
            ad_group_id=ad_group_id,
            ad_group_name=row.ad_group.name,
            ad_group_ad_resource_name=row.ad_group_ad.resource_name,
            ad_group_ad_status=row.ad_group_ad.status.name,
            ad_id=str(row.ad_group_ad.ad.id),
            ad_resource_name=row.ad_group_ad.ad.resource_name,
            mandatory_ad_text=row.ad_group_ad.ad.app_ad.mandatory_ad_text.text,
            headlines=[asset.text for asset in row.ad_group_ad.ad.app_ad.headlines if asset.text],
            descriptions=[
                asset.text for asset in row.ad_group_ad.ad.app_ad.descriptions if asset.text
            ],
            image_asset_resource_names=[
                asset.asset for asset in row.ad_group_ad.ad.app_ad.images if asset.asset
            ],
        )
        rank = status_rank.get(current.ad_group_ad_status, 99)
        existing = best_by_ad_group.get(ad_group_id)
        if existing is None or rank < existing[0]:
            best_by_ad_group[ad_group_id] = (rank, current)

    return {ad_group_id: pair[1] for ad_group_id, pair in best_by_ad_group.items()}


def merge_preserving_order(existing_values: Sequence[str], new_values: Sequence[str]) -> List[str]:
    merged: List[str] = []
    seen: set[str] = set()
    for value in list(existing_values) + list(new_values):
        if not value or value in seen:
            continue
        seen.add(value)
        merged.append(value)
    return merged


def finalized_assets(
    creative_row: CreativeRow,
    existing_app_ad: Optional[ExistingAppAd],
    image_resource_names: Sequence[str],
) -> Tuple[List[str], List[str], List[str], str]:
    existing_headlines = existing_app_ad.headlines if existing_app_ad else []
    existing_descriptions = existing_app_ad.descriptions if existing_app_ad else []
    existing_images = existing_app_ad.image_asset_resource_names if existing_app_ad else []

    if creative_row.asset_mode == "MERGE":
        headlines = merge_preserving_order(existing_headlines, creative_row.headlines)
        descriptions = merge_preserving_order(existing_descriptions, creative_row.descriptions)
        images = merge_preserving_order(existing_images, image_resource_names)
    else:
        headlines = list(creative_row.headlines)
        descriptions = list(creative_row.descriptions)
        images = list(image_resource_names) if image_resource_names else list(existing_images)

    if len(headlines) > MAX_HEADLINES:
        raise ValueError(
            f"{creative_row.creative_id}: resulting headline count {len(headlines)} exceeds {MAX_HEADLINES}."
        )
    if len(descriptions) > MAX_DESCRIPTIONS:
        raise ValueError(
            f"{creative_row.creative_id}: resulting description count {len(descriptions)} exceeds {MAX_DESCRIPTIONS}."
        )
    if len(images) > MAX_IMAGES:
        raise ValueError(
            f"{creative_row.creative_id}: resulting image count {len(images)} exceeds {MAX_IMAGES}."
        )

    mandatory_ad_text = creative_row.mandatory_ad_text
    if not mandatory_ad_text and existing_app_ad:
        mandatory_ad_text = existing_app_ad.mandatory_ad_text

    return headlines, descriptions, images, mandatory_ad_text


def build_mutate_request(
    client,
    customer_id: str,
    creative_row: CreativeRow,
    targets: Sequence[AdGroupTarget],
    existing_ads_by_ad_group: Dict[str, ExistingAppAd],
):
    request = client.get_type("MutateGoogleAdsRequest")
    request.customer_id = customer_id
    request.partial_failure = False

    asset_temp_ids: Dict[str, str] = {}
    next_temp_id = -1
    operation_metadata: List[dict] = []

    for image_spec in creative_row.image_specs:
        if image_spec.kind != "local_file":
            continue
        if image_spec.dedupe_key in asset_temp_ids:
            continue

        temp_resource_name = f"customers/{customer_id}/assets/{next_temp_id}"
        next_temp_id -= 1
        asset_temp_ids[image_spec.dedupe_key] = temp_resource_name

        mutate_operation = client.get_type("MutateOperation")
        asset_operation = mutate_operation.asset_operation
        asset = asset_operation.create
        asset.resource_name = temp_resource_name
        asset.type_ = client.enums.AssetTypeEnum.IMAGE
        asset.name = (
            f"{creative_row.creative_id[:40]}__"
            f"{(image_spec.path.name if image_spec.path else 'asset')[:40]}__"
            f"{(image_spec.sha256 or 'local')[:8]}"
        )
        asset.image_asset.data = image_spec.data
        asset.image_asset.file_size = image_spec.file_size
        mime_enum = getattr(client.enums.MimeTypeEnum, image_spec.mime_type or "IMAGE_PNG")
        asset.image_asset.mime_type = mime_enum
        asset.image_asset.full_size.width_pixels = image_spec.width
        asset.image_asset.full_size.height_pixels = image_spec.height
        request.mutate_operations.append(mutate_operation)
        operation_metadata.append(
            {
                "kind": "asset",
                "raw_value": image_spec.raw_value,
                "temp_resource_name": temp_resource_name,
            }
        )

    image_resource_names: List[str] = []
    for image_spec in creative_row.image_specs:
        if image_spec.kind == "existing_asset":
            image_resource_names.append(image_spec.resource_name or "")
        else:
            image_resource_names.append(asset_temp_ids[image_spec.dedupe_key])

    for target in targets:
        existing_app_ad = existing_ads_by_ad_group.get(target.ad_group_id)
        headlines, descriptions, final_images, mandatory_ad_text = finalized_assets(
            creative_row=creative_row,
            existing_app_ad=existing_app_ad,
            image_resource_names=image_resource_names,
        )

        if existing_app_ad:
            mutate_operation = client.get_type("MutateOperation")
            ad_operation = mutate_operation.ad_operation
            ad = ad_operation.update
            ad.resource_name = existing_app_ad.ad_resource_name
            if mandatory_ad_text:
                ad.app_ad.mandatory_ad_text.text = mandatory_ad_text
            ad.app_ad.headlines.extend(
                [create_ad_text_asset(client, text) for text in headlines]
            )
            ad.app_ad.descriptions.extend(
                [create_ad_text_asset(client, text) for text in descriptions]
            )
            ad.app_ad.images.extend(
                [create_ad_image_asset(client, resource_name) for resource_name in final_images]
            )
            client.copy_from(
                ad_operation.update_mask,
                protobuf_helpers.field_mask(None, ad._pb),
            )
            request.mutate_operations.append(mutate_operation)
            operation_metadata.append(
                {
                    "kind": "ad",
                    "ad_group_id": target.ad_group_id,
                    "ad_group_name": target.ad_group_name,
                }
            )
            continue

        mutate_operation = client.get_type("MutateOperation")
        ad_group_ad_operation = mutate_operation.ad_group_ad_operation
        ad_group_ad = ad_group_ad_operation.create
        ad_group_ad.ad_group = target.ad_group_resource_name
        ad_group_ad.status = client.enums.AdGroupAdStatusEnum.ENABLED
        if mandatory_ad_text:
            ad_group_ad.ad.app_ad.mandatory_ad_text.text = mandatory_ad_text
        ad_group_ad.ad.app_ad.headlines.extend(
            [create_ad_text_asset(client, text) for text in headlines]
        )
        ad_group_ad.ad.app_ad.descriptions.extend(
            [create_ad_text_asset(client, text) for text in descriptions]
        )
        ad_group_ad.ad.app_ad.images.extend(
            [create_ad_image_asset(client, resource_name) for resource_name in final_images]
        )
        request.mutate_operations.append(mutate_operation)
        operation_metadata.append(
            {
                "kind": "ad_group_ad",
                "ad_group_id": target.ad_group_id,
                "ad_group_name": target.ad_group_name,
            }
        )

    return request, operation_metadata


def execute_creative_row(
    client,
    customer_id: str,
    creative_row: CreativeRow,
    targets: Sequence[AdGroupTarget],
    dry_run: bool,
    state: dict,
    force: bool,
) -> RowExecutionResult:
    skipped_targets: List[AdGroupTarget] = []
    active_targets: List[AdGroupTarget] = []
    for target in targets:
        key = state_key(customer_id, creative_row.creative_id, target.ad_group_id)
        if not dry_run and not force and key in state["entries"]:
            skipped_targets.append(target)
        else:
            active_targets.append(target)

    if not active_targets:
        return RowExecutionResult(
            creative_id=creative_row.creative_id,
            row_number=creative_row.row_number,
            campaign_name=creative_row.campaign_name,
            campaign_id=creative_row.campaign_id,
            dry_run=dry_run,
            skipped=True,
            status="skipped_existing",
            targeted_ad_groups=[target.ad_group_name for target in skipped_targets],
            warnings=creative_row.warnings[:],
        )

    existing_ads_by_ad_group = fetch_existing_app_ads(
        client=client,
        customer_id=customer_id,
        targets=active_targets,
    )

    request, operation_metadata = build_mutate_request(
        client=client,
        customer_id=customer_id,
        creative_row=creative_row,
        targets=active_targets,
        existing_ads_by_ad_group=existing_ads_by_ad_group,
    )
    request.validate_only = dry_run

    google_ads_service = client.get_service("GoogleAdsService")
    response = google_ads_service.mutate(request=request)

    uploaded_ad_resource_names: List[str] = []
    for response_item, metadata in zip(response.mutate_operation_responses, operation_metadata):
        if metadata["kind"] == "ad_group_ad" and response_item.ad_group_ad_result.resource_name:
            uploaded_ad_resource_names.append(response_item.ad_group_ad_result.resource_name)
        if metadata["kind"] == "ad" and response_item.ad_result.resource_name:
            uploaded_ad_resource_names.append(response_item.ad_result.resource_name)

    if not dry_run:
        ad_index = 0
        for target in active_targets:
            key = state_key(customer_id, creative_row.creative_id, target.ad_group_id)
            state["entries"][key] = {
                "creative_id": creative_row.creative_id,
                "campaign_name": target.campaign_name,
                "campaign_id": target.campaign_id,
                "ad_group_name": target.ad_group_name,
                "ad_group_id": target.ad_group_id,
                "asset_mode": creative_row.asset_mode,
                "uploaded_at": datetime.now().isoformat(timespec="seconds"),
                "ad_group_ad_resource_name": (
                    uploaded_ad_resource_names[ad_index]
                    if ad_index < len(uploaded_ad_resource_names)
                    else None
                ),
            }
            ad_index += 1

    warnings = creative_row.warnings[:]
    if skipped_targets:
        skipped_names = ", ".join(target.ad_group_name for target in skipped_targets)
        warnings.append(f"Skipped existing state entries for ad groups: {skipped_names}")

    return RowExecutionResult(
        creative_id=creative_row.creative_id,
        row_number=creative_row.row_number,
        campaign_name=active_targets[0].campaign_name if active_targets else creative_row.campaign_name,
        campaign_id=active_targets[0].campaign_id if active_targets else creative_row.campaign_id,
        dry_run=dry_run,
        skipped=False,
        status="validated" if dry_run else "applied",
        targeted_ad_groups=[target.ad_group_name for target in active_targets],
        uploaded_ad_resource_names=uploaded_ad_resource_names,
        warnings=warnings,
    )


def filter_creative_rows(args: argparse.Namespace, creative_rows: Sequence[CreativeRow]) -> List[CreativeRow]:
    filtered = list(creative_rows)
    if args.creative_ids:
        allowed = set(args.creative_ids)
        filtered = [row for row in filtered if row.creative_id in allowed]
    if args.campaign_filter:
        wanted = {name.casefold() for name in args.campaign_filter}
        filtered = [
            row
            for row in filtered
            if row.campaign_name and row.campaign_name.casefold() in wanted
        ]
    return filtered


def ensure_output_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)


def write_report(output_dir: Path, payload: dict) -> Path:
    ensure_output_dir(output_dir)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    report_path = output_dir / f"google_ads_creative_sync_{stamp}.json"
    report_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return report_path


def main() -> int:
    args = parse_args()
    context = load_manifest(args)
    creative_rows = load_creative_rows(context)

    client = load_google_ads_client(args.google_ads_yaml)
    inventory = fetch_ad_group_inventory(client, args.customer_id)

    if args.list_targets:
        print_inventory(inventory)
        return 0

    creative_rows = filter_creative_rows(args, creative_rows)
    if not creative_rows:
        raise ValueError("No manifest rows matched the current filters.")

    inventory_by_campaign_id, inventory_by_campaign_name = build_inventory_indexes(inventory)
    state_path = Path(args.state_path).expanduser().resolve()
    state = load_state(state_path)

    execution_results: List[RowExecutionResult] = []
    dry_run = not args.apply

    for creative_row in creative_rows:
        try:
            targets = resolve_targets(
                creative_row=creative_row,
                inventory_by_campaign_id=inventory_by_campaign_id,
                inventory_by_campaign_name=inventory_by_campaign_name,
            )
            result = execute_creative_row(
                client=client,
                customer_id=args.customer_id,
                creative_row=creative_row,
                targets=targets,
                dry_run=dry_run,
                state=state,
                force=args.force,
            )
        except Exception as exc:  # noqa: BLE001
            result = RowExecutionResult(
                creative_id=creative_row.creative_id,
                row_number=creative_row.row_number,
                campaign_name=creative_row.campaign_name,
                campaign_id=creative_row.campaign_id,
                dry_run=dry_run,
                skipped=False,
                status="failed",
                targeted_ad_groups=[],
                warnings=creative_row.warnings[:],
                error=str(exc),
            )
        execution_results.append(result)

    if args.apply:
        save_state(state_path, state)

    summary = {
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "mode": "apply" if args.apply else "validate_only",
        "manifest_source": context.source_label,
        "customer_id": args.customer_id,
        "row_count": len(creative_rows),
        "success_count": len([row for row in execution_results if row.status in {"validated", "applied"}]),
        "failure_count": len([row for row in execution_results if row.status == "failed"]),
        "results": [asdict(row) for row in execution_results],
    }
    report_path = write_report(Path(args.output_dir).expanduser().resolve(), summary)

    for result in execution_results:
        label = f"[{result.status}] {result.creative_id}"
        if result.error:
            print(f"{label}: {result.error}")
        else:
            ad_groups = ", ".join(result.targeted_ad_groups) or "-"
            print(f"{label}: {ad_groups}")
            for warning in result.warnings:
                print(f"  warning: {warning}")
            for resource_name in result.uploaded_ad_resource_names:
                print(f"  ad_group_ad: {resource_name}")

    print(f"report: {report_path}")
    return 0 if summary["failure_count"] == 0 else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit(130)
