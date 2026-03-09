#!/usr/bin/env python3
"""
Generate ad-safe background images and package them for downstream creative rendering.

Flow:
1. Read a creative brief CSV or Google Sheet.
2. Build prompt(s) for square / landscape background images.
3. Call the configured image generation backend when not in dry-run mode.
4. Save generated PNGs and emit reusable payload JSON for rendering or Figma.
"""

from __future__ import annotations

import argparse
import base64
import csv
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple


DEFAULT_OUTPUT_DIR = "agent_reports/creative_background_pipeline"
DEFAULT_RESPONSE_MODEL = "gpt-5-nano"
DEFAULT_GEMINI_MODEL = "gemini-2.5-flash-image"
DEFAULT_QUALITY = "medium"
DEFAULT_BACKGROUND = "opaque"
DEFAULT_BRAND_NAME = "YAFIT MOVE"
DEFAULT_BACKEND = "firefly"
DEFAULT_FALLBACK_BACKENDS = "comfyui_flux,mlx_flux_local,openai"
DEFAULT_LOCAL_PYTHON = "/tmp/yanadoo_mlx_flux_venv312/bin/python"
DEFAULT_COMFYUI_URL = "http://127.0.0.1:8188"
DEFAULT_PARALLEL_BACKENDS = "firefly,comfyui_flux"
DEFAULT_CHATGPT_AUTOMATION_SCRIPT = "browser_automation/chatgpt_generate_active_tab.js"
DEFAULT_CREATIVE_TRACKS = "people,icon"
STATUS_READY_VALUES = {"", "1", "true", "yes", "y", "ready", "active"}
STATUS_SKIP_VALUES = {"0", "false", "no", "n", "skip", "hold", "paused"}
CURRENT_STYLE_RULES: Optional[dict] = None
FIREFLY_UPLOAD_CACHE: Dict[str, str] = {}
REFERENCE_PLAN_CACHE: Dict[str, dict] = {}
TRACK_SPECS = {
    "people": {
        "prompt_opening": "realistic people-led commerce photography direction",
        "prompt_rules": [
            "If people appear, use believable Korean adults in their 20s to 40s with natural skin texture, realistic facial proportions, and non-stock commercial-photography energy.",
            "Keep wardrobe contemporary and everyday. Prefer Seoul-like commute, cafe, park, or lifestyle contexts over generic western stock-photo scenes.",
            "Do not stylize faces into illustration, doll-like beauty filters, or uncanny AI skin.",
        ],
        "local_keywords": [
            "real korean adult",
            "commercial lifestyle photo",
            "seoul commute mood",
            "believable face",
        ],
        "negative_keywords": [
            "cartoon",
            "anime",
            "uncanny face",
            "plastic skin",
            "wax face",
            "stock photo stiffness",
            "doll face",
            "extra fingers",
        ],
        "reference_tokens": ("people", "person", "human", "model", "lifestyle", "commute", "real"),
    },
    "icon": {
        "prompt_opening": "bold commerce icon-based key visual direction",
        "prompt_rules": [
            "Do not show people. Build the concept with polished 3D icon objects, benefit badges, reward coins, arrows, coupons, package shapes, or commerce UI metaphors without readable text.",
            "The scene should feel like a high-performing Korean commerce ad key visual, using intentional object composition instead of photography.",
            "Prefer tactile materials, clean gradients, premium shadows, and simple object grouping over noisy collage layouts.",
        ],
        "local_keywords": [
            "3d icon ad visual",
            "reward badge objects",
            "commerce graphic composition",
            "no people",
        ],
        "negative_keywords": [
            "person",
            "human",
            "face",
            "hands",
            "photo background",
            "messy collage",
            "clip art",
            "cheap icon pack",
        ],
        "reference_tokens": ("icon", "graphic", "badge", "coin", "coupon", "3d", "object"),
    },
}
VARIANT_SPECS = {
    "landscape": {
        "size": "1536x1024",
        "template_name": "template_landscape",
        "background_target_name": "slot_bg_image",
        "safe_zone_hint": (
            "Keep the main focal subject off-center and preserve generous clean "
            "negative space on the left and upper-left area for later text overlay."
        ),
    },
    "square": {
        "size": "1024x1024",
        "template_name": "template_square",
        "background_target_name": "slot_bg_image",
        "safe_zone_hint": (
            "Keep the center visually calm and leave clean negative space on the "
            "upper half for later text overlay."
        ),
    },
}


@dataclass
class VariantResult:
    variant: str
    size: str
    prompt: str
    backend_used: Optional[str]
    output_path: str
    template_name: str
    background_target_name: str
    export_filename: str
    mime_type: str = "image/png"
    base64_data: Optional[str] = None
    revised_prompt: Optional[str] = None
    response_id: Optional[str] = None
    reference_images: Dict[str, str] = field(default_factory=dict)
    candidate_images: Dict[str, str] = field(default_factory=dict)
    candidate_errors: Dict[str, str] = field(default_factory=dict)


@dataclass
class BackendGenerationResult:
    backend: str
    prompt: str
    size: str
    output_path: Path
    mime_type: str
    image_bytes: bytes
    revised_prompt: Optional[str] = None
    response_id: Optional[str] = None
    reference_images: Dict[str, str] = field(default_factory=dict)


@dataclass
class CreativeBrief:
    row_number: int
    creative_id: str
    source_creative_id: str
    creative_track: str
    status: str
    campaign_name: Optional[str]
    campaign_id: Optional[str]
    ad_group_names: List[str]
    asset_mode: str
    brand_name: str
    brand_name_en: str
    product_name: str
    product_name_en: str
    usp: str
    usp_en: str
    situation: str
    situation_en: str
    audience: str
    audience_en: str
    visual_style: str
    visual_style_en: str
    color_palette: str
    color_palette_en: str
    mood: str
    mood_en: str
    must_include: str
    must_include_en: str
    avoid: str
    avoid_en: str
    text_safe_zone: str
    template_landscape_name: str
    template_square_name: str
    background_target_name: str
    headlines: List[str]
    descriptions: List[str]
    mandatory_ad_text: str
    variants: List[str]


@dataclass
class ManifestContext:
    rows: List[dict]
    source_label: str


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate background images and Figma payloads for ad creative."
    )
    source_group = parser.add_mutually_exclusive_group(required=True)
    source_group.add_argument("--csv", help="Local creative brief CSV.")
    source_group.add_argument("--sheet-url", help="Google Sheets URL for the brief.")
    source_group.add_argument("--sheet-id", help="Google Sheets id for the brief.")
    parser.add_argument("--gid", help="Google Sheets gid when using --sheet-id.")
    parser.add_argument(
        "--output-dir",
        default=DEFAULT_OUTPUT_DIR,
        help="Directory for generated images and payload files.",
    )
    parser.add_argument(
        "--style-rules-json",
        default="creative_style_rules_ym_ads.json",
        help="Optional style rules JSON derived from reference creatives.",
    )
    parser.add_argument(
        "--backend",
        default=DEFAULT_BACKEND,
        choices=[
            "firefly",
            "gemini",
            "openai",
            "chatgpt_web",
            "comfyui_flux",
            "mlx_flux_local",
            "mlx_sdxl_local",
        ],
        help="Primary image generation backend.",
    )
    parser.add_argument(
        "--fallback-backends",
        default=DEFAULT_FALLBACK_BACKENDS,
        help="Comma-separated fallback backends tried after --backend fails.",
    )
    parser.add_argument(
        "--parallel-backends",
        default=DEFAULT_PARALLEL_BACKENDS,
        help="Comma-separated backends to attempt concurrently before the remaining fallback chain.",
    )
    parser.add_argument(
        "--creative-tracks",
        default=DEFAULT_CREATIVE_TRACKS,
        help="Comma-separated creative tracks to generate in parallel. Supported: people, icon.",
    )
    parser.add_argument(
        "--brief-workers",
        type=int,
        default=2,
        help="Number of brief/track jobs to generate concurrently.",
    )
    parser.add_argument(
        "--gemini-api-key",
        help="Gemini API key. Falls back to GEMINI_API_KEY.",
    )
    parser.add_argument(
        "--gemini-model",
        default=DEFAULT_GEMINI_MODEL,
        help="Gemini image-capable model name.",
    )
    parser.add_argument(
        "--api-key",
        help="OpenAI API key. Falls back to OPENAI_API_KEY.",
    )
    parser.add_argument(
        "--chatgpt-automation-script",
        default=DEFAULT_CHATGPT_AUTOMATION_SCRIPT,
        help="Node script that injects prompts into the real logged-in ChatGPT Chrome tab and saves generated images.",
    )
    parser.add_argument(
        "--chatgpt-timeout-seconds",
        type=int,
        default=360,
        help="Maximum time to wait for ChatGPT web image generation and browser download.",
    )
    parser.add_argument(
        "--chatgpt-poll-seconds",
        type=float,
        default=4.0,
        help="Polling interval while waiting for a new ChatGPT-generated image.",
    )
    parser.add_argument(
        "--chatgpt-no-reset-chat",
        action="store_true",
        help="Do not reset the active ChatGPT tab to a fresh root page before each generation.",
    )
    parser.add_argument(
        "--firefly-access-token",
        help="Adobe Firefly access token. Falls back to FIREFLY_ACCESS_TOKEN or FIREFLY_SERVICES_ACCESS_TOKEN.",
    )
    parser.add_argument(
        "--firefly-client-id",
        help="Adobe Firefly client id. Falls back to FIREFLY_CLIENT_ID or ADOBE_CLIENT_ID.",
    )
    parser.add_argument(
        "--firefly-client-secret",
        help="Adobe Firefly client secret. Falls back to FIREFLY_CLIENT_SECRET or ADOBE_CLIENT_SECRET.",
    )
    parser.add_argument(
        "--firefly-style-strength",
        type=int,
        default=65,
        help="Adobe Firefly style reference strength (0-100).",
    )
    parser.add_argument(
        "--firefly-structure-strength",
        type=int,
        default=55,
        help="Adobe Firefly structure reference strength (0-100).",
    )
    parser.add_argument(
        "--response-model",
        default=DEFAULT_RESPONSE_MODEL,
        help="Mainline model used with the Responses API image_generation tool.",
    )
    parser.add_argument(
        "--quality",
        default=DEFAULT_QUALITY,
        choices=["low", "medium", "high", "auto"],
        help="Image generation quality.",
    )
    parser.add_argument(
        "--background",
        default=DEFAULT_BACKGROUND,
        choices=["opaque", "transparent", "auto"],
        help="Image background mode.",
    )
    parser.add_argument(
        "--creative-id",
        action="append",
        dest="creative_ids",
        help="Restrict generation to one or more creative_id values.",
    )
    parser.add_argument(
        "--reference-dir",
        help="Directory of reference ad images captured from Figma, Meta Ad Library, Google Transparency Center, etc.",
    )
    parser.add_argument(
        "--reference-plan-json",
        help="Optional reference plan JSON created by creative_reference_plan.py.",
    )
    parser.add_argument(
        "--style-reference-image",
        help="Explicit style reference image path. Overrides auto-selection from --reference-dir.",
    )
    parser.add_argument(
        "--structure-reference-image",
        help="Explicit structure reference image path. Overrides auto-selection from --reference-dir.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Do not call OpenAI. Only emit prompt preview + Figma payload skeleton.",
    )
    parser.add_argument(
        "--local-python",
        default=DEFAULT_LOCAL_PYTHON,
        help="Python interpreter for the local MLX FLUX runtime.",
    )
    parser.add_argument(
        "--local-model",
        default="schnell",
        choices=["schnell", "dev", "sdxl", "sd"],
        help="Local FLUX model variant.",
    )
    parser.add_argument(
        "--local-steps",
        type=int,
        default=2,
        help="Sampling steps for the local FLUX backend.",
    )
    parser.add_argument(
        "--local-max-edge",
        type=int,
        default=1024,
        help="Scale local output so the longest edge does not exceed this value.",
    )
    parser.add_argument(
        "--local-no-quantize",
        action="store_true",
        help="Disable FLUX quantization for the local backend.",
    )
    parser.add_argument(
        "--comfyui-url",
        default=DEFAULT_COMFYUI_URL,
        help="Base URL for the local ComfyUI API server.",
    )
    parser.add_argument(
        "--comfyui-workflow-json",
        help="API workflow JSON exported from ComfyUI. Supports placeholders like {{PROMPT}}, {{WIDTH}}, {{STYLE_REFERENCE_IMAGE}}.",
    )
    parser.add_argument(
        "--comfyui-timeout-seconds",
        type=int,
        default=300,
        help="Maximum time to wait for a ComfyUI prompt run.",
    )
    parser.add_argument(
        "--comfyui-poll-seconds",
        type=float,
        default=2.0,
        help="Polling interval used while waiting for ComfyUI history results.",
    )
    return parser.parse_args()


def normalize_header(value: str) -> str:
    if value is None:
        return ""
    lowered = value.strip().lower().replace("\ufeff", "")
    lowered = re.sub(r"[^a-z0-9]+", "_", lowered)
    return lowered.strip("_")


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
    return list(csv.DictReader(csv_text.splitlines()))


def load_manifest(args: argparse.Namespace) -> ManifestContext:
    if args.csv:
        csv_path = Path(args.csv).expanduser().resolve()
        if not csv_path.exists():
            raise FileNotFoundError(f"Brief CSV not found: {csv_path}")
        return ManifestContext(
            rows=read_csv_rows(csv_path.read_text(encoding="utf-8-sig")),
            source_label=f"csv:{csv_path}",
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
        raise RuntimeError(f"Failed to download brief sheet: {exc}") from exc

    return ManifestContext(
        rows=read_csv_rows(csv_text),
        source_label=f"google_sheet:{sheet_id}#gid={gid}",
    )


def load_style_rules(path_value: str) -> Optional[dict]:
    if not path_value:
        return None
    path = Path(path_value).expanduser()
    if not path.is_absolute():
        path = (Path.cwd() / path).resolve()
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def split_values(raw_value: str) -> List[str]:
    if not raw_value:
        return []
    values = re.split(r"[|,]", raw_value)
    return [value.strip() for value in values if value.strip()]


def ordered_slot_values(row: dict, prefix: str) -> List[str]:
    slots: List[Tuple[int, str]] = []
    for key, value in row.items():
        normalized = normalize_header(key)
        match = re.fullmatch(rf"{prefix}_?(\d+)", normalized)
        if match:
            slots.append((int(match.group(1)), (value or "").strip()))
    return [value for _, value in sorted(slots) if value]


def parse_variants(raw_value: str) -> List[str]:
    if not raw_value:
        return ["landscape", "square"]
    variants = [value.strip().lower() for value in re.split(r"[|,]", raw_value) if value.strip()]
    invalid = [variant for variant in variants if variant not in VARIANT_SPECS]
    if invalid:
        raise ValueError(f"Unsupported variants: {', '.join(invalid)}")
    return variants


def parse_brief_row(row: dict, row_number: int) -> Optional[CreativeBrief]:
    normalized = {
        normalize_header(key): (value or "").strip()
        for key, value in row.items()
        if normalize_header(key)
    }
    status = normalized.get("status", "").lower()
    if status in STATUS_SKIP_VALUES:
        return None
    if status and status not in STATUS_READY_VALUES:
        raise ValueError(f"Row {row_number}: unsupported status '{normalized.get('status', '')}'.")

    creative_id = normalized.get("creative_id") or normalized.get("id")
    if not creative_id:
        raise ValueError(f"Row {row_number}: creative_id is required.")

    usp = normalized.get("usp")
    situation = normalized.get("situation")
    if not usp or not situation:
        raise ValueError(f"Row {row_number} ({creative_id}): usp and situation are required.")

    return CreativeBrief(
        row_number=row_number,
        creative_id=creative_id,
        source_creative_id=creative_id,
        creative_track="people",
        status=normalized.get("status", "") or "READY",
        campaign_name=(normalized.get("campaign_name") or normalized.get("campaign")) or None,
        campaign_id=normalized.get("campaign_id") or None,
        ad_group_names=split_values(
            normalized.get("ad_group_names") or normalized.get("ad_groups", "")
        ),
        asset_mode=(normalized.get("asset_mode") or "REPLACE").upper(),
        brand_name=normalized.get("brand_name") or DEFAULT_BRAND_NAME,
        brand_name_en=normalized.get("brand_name_en", ""),
        product_name=normalized.get("product_name") or normalized.get("product") or "mobile app",
        product_name_en=normalized.get("product_name_en", ""),
        usp=usp,
        usp_en=normalized.get("usp_en", ""),
        situation=situation,
        situation_en=normalized.get("situation_en", ""),
        audience=normalized.get("audience") or "broad mobile users",
        audience_en=normalized.get("audience_en", ""),
        visual_style=normalized.get("visual_style") or "clean lifestyle advertising",
        visual_style_en=normalized.get("visual_style_en", ""),
        color_palette=normalized.get("color_palette") or "brand-safe natural tones",
        color_palette_en=normalized.get("color_palette_en", ""),
        mood=normalized.get("mood") or "fresh, motivating, premium but approachable",
        mood_en=normalized.get("mood_en", ""),
        must_include=normalized.get("must_include", ""),
        must_include_en=normalized.get("must_include_en", ""),
        avoid=normalized.get("avoid") or "visible text, logos, UI screenshots, watermarks",
        avoid_en=normalized.get("avoid_en", ""),
        text_safe_zone=normalized.get("text_safe_zone") or "upper-left",
        template_landscape_name=(
            normalized.get("template_landscape_name")
            or VARIANT_SPECS["landscape"]["template_name"]
        ),
        template_square_name=(
            normalized.get("template_square_name")
            or VARIANT_SPECS["square"]["template_name"]
        ),
        background_target_name=(
            normalized.get("background_target_name")
            or VARIANT_SPECS["landscape"]["background_target_name"]
        ),
        headlines=ordered_slot_values(row, "headline"),
        descriptions=ordered_slot_values(row, "description"),
        mandatory_ad_text=normalized.get("mandatory_ad_text", ""),
        variants=parse_variants(normalized.get("variants", "")),
    )


def load_briefs(context: ManifestContext) -> List[CreativeBrief]:
    briefs: List[CreativeBrief] = []
    for row_number, row in enumerate(context.rows, start=2):
        parsed = parse_brief_row(row, row_number)
        if parsed:
            briefs.append(parsed)
    return briefs


def filter_briefs(args: argparse.Namespace, briefs: Sequence[CreativeBrief]) -> List[CreativeBrief]:
    filtered = list(briefs)
    if args.creative_ids:
        allowed = set(args.creative_ids)
        filtered = [brief for brief in filtered if brief.creative_id in allowed]
    return filtered


def parse_creative_tracks(raw_value: str) -> List[str]:
    aliases = {
        "people": "people",
        "person": "people",
        "human": "people",
        "real": "people",
        "icon": "icon",
        "icons": "icon",
        "graphic": "icon",
        "object": "icon",
    }
    requested = split_values(raw_value) or split_values(DEFAULT_CREATIVE_TRACKS)
    resolved: List[str] = []
    invalid: List[str] = []
    for value in requested:
        normalized = aliases.get(value.lower())
        if not normalized:
            invalid.append(value)
            continue
        if normalized not in resolved:
            resolved.append(normalized)
    if invalid:
        raise ValueError(f"Unsupported creative track(s): {', '.join(invalid)}")
    return resolved or ["people"]


def expand_briefs_for_tracks(
    briefs: Sequence[CreativeBrief],
    tracks: Sequence[str],
) -> List[CreativeBrief]:
    expanded: List[CreativeBrief] = []
    use_suffix = len(tracks) > 1
    for brief in briefs:
        for track in tracks:
            creative_id = brief.source_creative_id
            if use_suffix:
                creative_id = f"{brief.source_creative_id}__{track}"
            expanded.append(
                replace(
                    brief,
                    creative_id=creative_id,
                    source_creative_id=brief.source_creative_id,
                    creative_track=track,
                )
            )
    return expanded


def build_prompt(brief: CreativeBrief, variant: str) -> str:
    def prefer_english(english_value: str, fallback_value: str) -> str:
        return english_value or fallback_value

    variant_spec = VARIANT_SPECS[variant]
    variant_phrase = "wide horizontal background" if variant == "landscape" else "square background"
    safe_zone_text = (
        f"Reserve clear negative space in the {brief.text_safe_zone} area for Figma typography."
    )
    brand_name = prefer_english(brief.brand_name_en, brief.brand_name)
    product_name = prefer_english(brief.product_name_en, brief.product_name)
    usp = prefer_english(brief.usp_en, brief.usp)
    situation = prefer_english(brief.situation_en, brief.situation)
    audience = prefer_english(brief.audience_en, brief.audience)
    visual_style = prefer_english(brief.visual_style_en, brief.visual_style)
    color_palette = prefer_english(brief.color_palette_en, brief.color_palette)
    mood = prefer_english(brief.mood_en, brief.mood)
    avoid = prefer_english(brief.avoid_en, brief.avoid)
    must_include_text = prefer_english(brief.must_include_en, brief.must_include)
    must_include = (
        f"Must visually suggest: {must_include_text}."
        if must_include_text
        else ""
    )
    track_spec = TRACK_SPECS.get(brief.creative_track, TRACK_SPECS["people"])
    track_rules = "\n".join(f"- {rule}" for rule in track_spec["prompt_rules"])
    prompt = f"""
Create a single polished {variant_phrase} for a mobile app ad background in a {track_spec["prompt_opening"]}.

Brand: {brand_name}
Product: {product_name}
Core USP: {usp}
Situation or scene: {situation}
Audience: {audience}
Visual style: {visual_style}
Color palette: {color_palette}
Mood: {mood}

Composition rules:
- This is background art only. Do not render any readable text, letters, numbers, logos, UI screens, app store badges, or watermarks.
- Keep the image visually clean and ad-ready with one clear focal idea.
- {variant_spec["safe_zone_hint"]}
- {safe_zone_text}
- Use natural lighting and realistic or highly polished commercial-art direction suitable for performance marketing.
- Avoid clutter, collage layouts, split screens, stock-photo stiffness, awkward hands, distorted anatomy, and over-detailed busy backgrounds.
- Avoid: {avoid}.
{track_rules}
{must_include}

Deliver a premium, conversion-oriented ad background that communicates the USP through the scene itself, while leaving space for later text overlay in Figma.
""".strip()
    return prompt


def style_append(style_rules: Optional[dict]) -> str:
    if not style_rules:
        return ""
    return ((style_rules.get("prompt_overrides") or {}).get("background_style_append") or "").strip()


def negative_append(style_rules: Optional[dict]) -> str:
    if not style_rules:
        return ""
    return ((style_rules.get("prompt_overrides") or {}).get("negative_append") or "").strip()


def apply_style_append(prompt: str, style_rules: Optional[dict]) -> str:
    extra = style_append(style_rules)
    if not extra:
        return prompt
    return f"{prompt}\n\nStyle reference: {extra}".strip()


def build_local_prompt(brief: CreativeBrief, variant: str, style_rules: Optional[dict]) -> str:
    def prefer_english(english_value: str, fallback_value: str) -> str:
        return english_value or fallback_value

    def compact_phrase(value: str, max_words: int) -> str:
        words = value.replace(",", " ").split()
        return " ".join(words[:max_words])

    variant_phrase = "wide horizontal" if variant == "landscape" else "square"
    usp = compact_phrase(prefer_english(brief.usp_en, brief.usp), 5)
    situation = compact_phrase(prefer_english(brief.situation_en, brief.situation), 6)
    visual_style = compact_phrase(prefer_english(brief.visual_style_en, brief.visual_style), 3)
    color_palette = compact_phrase(prefer_english(brief.color_palette_en, brief.color_palette), 4)
    mood = compact_phrase(prefer_english(brief.mood_en, brief.mood), 3)
    must_include_text = compact_phrase(prefer_english(brief.must_include_en, brief.must_include), 4)
    safe_zone = brief.text_safe_zone.replace("-", " ")
    track_keywords = TRACK_SPECS.get(brief.creative_track, TRACK_SPECS["people"])["local_keywords"]
    keywords = [
        variant_phrase,
        "premium lifestyle ad background",
        "pedestrian street scene background only",
        situation,
        usp,
        visual_style,
        color_palette,
        mood,
        f"negative space {safe_zone}",
        "no text",
        "no logo",
        "no UI",
        "no watermark",
        "no clutter",
        *track_keywords,
    ]
    if must_include_text:
        keywords.append(must_include_text)
    prompt = ", ".join(part.strip().rstrip(".") for part in keywords if part)
    extra = style_append(style_rules)
    if extra:
        prompt = f"{prompt}, {extra}"
    words = prompt.split()
    if len(words) > 34:
        prompt = " ".join(words[:34])
    if len(prompt) > 220:
        prompt = prompt[:220].rsplit(" ", 1)[0]
    return prompt.strip(" ,.")


def build_local_negative_prompt(brief: CreativeBrief, style_rules: Optional[dict]) -> str:
    def prefer_english(english_value: str, fallback_value: str) -> str:
        return english_value or fallback_value

    def compact_phrase(value: str, max_words: int) -> str:
        words = value.replace(",", " ").split()
        return " ".join(words[:max_words])

    avoid = compact_phrase(prefer_english(brief.avoid_en, brief.avoid), 8)
    keywords = [
        "text",
        "letters",
        "numbers",
        "logo",
        "watermark",
        "UI",
        "app screen",
        "smartphone",
        "device frame",
        "hand holding phone",
        "phone mockup",
        "floating phone",
        "signboard text",
        "collage",
        "clutter",
        avoid,
    ]
    keywords.extend(TRACK_SPECS.get(brief.creative_track, TRACK_SPECS["people"])["negative_keywords"])
    extra = negative_append(style_rules)
    if extra:
        keywords.append(extra)
    return ", ".join(part.strip().rstrip(".") for part in keywords if part)


def contains_non_ascii(value: str) -> bool:
    return any(ord(char) > 127 for char in value)


def validate_local_prompt_language(brief: CreativeBrief) -> None:
    fields = [
        ("brand_name", brief.brand_name, brief.brand_name_en),
        ("product_name", brief.product_name, brief.product_name_en),
        ("usp", brief.usp, brief.usp_en),
        ("situation", brief.situation, brief.situation_en),
        ("audience", brief.audience, brief.audience_en),
        ("visual_style", brief.visual_style, brief.visual_style_en),
        ("color_palette", brief.color_palette, brief.color_palette_en),
        ("mood", brief.mood, brief.mood_en),
        ("must_include", brief.must_include, brief.must_include_en),
        ("avoid", brief.avoid, brief.avoid_en),
    ]
    missing = [
        name
        for name, original_value, english_value in fields
        if original_value and contains_non_ascii(original_value) and not english_value
    ]
    if missing:
        raise ValueError(
            f"{brief.creative_id}: local MLX generation needs English prompt fields for {', '.join(missing)}. "
            "Fill the *_en columns in the brief CSV."
        )


def parse_image_size(size: str) -> Tuple[int, int]:
    width, height = size.split("x")
    return int(width), int(height)


def format_image_size(width: int, height: int) -> str:
    return f"{width}x{height}"


def clamp_to_multiple(value: int, multiple: int) -> int:
    return max(multiple, (value // multiple) * multiple)


def local_backend_size(size: str, max_edge: int, multiple: int) -> str:
    width, height = parse_image_size(size)
    longest = max(width, height)
    if longest <= max_edge:
        return format_image_size(
            clamp_to_multiple(width, multiple),
            clamp_to_multiple(height, multiple),
        )
    scale = max_edge / longest
    scaled_width = clamp_to_multiple(int(width * scale), multiple)
    scaled_height = clamp_to_multiple(int(height * scale), multiple)
    return format_image_size(scaled_width, scaled_height)


def get_api_key(args: argparse.Namespace) -> Optional[str]:
    return args.api_key or os.environ.get("OPENAI_API_KEY")


def get_gemini_api_key(args: argparse.Namespace) -> Optional[str]:
    return args.gemini_api_key or os.environ.get("GEMINI_API_KEY")


def get_firefly_access_token(args: argparse.Namespace) -> Optional[str]:
    return (
        args.firefly_access_token
        or os.environ.get("FIREFLY_ACCESS_TOKEN")
        or os.environ.get("FIREFLY_SERVICES_ACCESS_TOKEN")
    )


def get_firefly_client_id(args: argparse.Namespace) -> Optional[str]:
    return (
        args.firefly_client_id
        or os.environ.get("FIREFLY_CLIENT_ID")
        or os.environ.get("ADOBE_CLIENT_ID")
    )


def get_firefly_client_secret(args: argparse.Namespace) -> Optional[str]:
    return (
        args.firefly_client_secret
        or os.environ.get("FIREFLY_CLIENT_SECRET")
        or os.environ.get("ADOBE_CLIENT_SECRET")
    )


def parse_backend_chain(args: argparse.Namespace) -> List[str]:
    chain = [args.backend]
    if args.fallback_backends:
        for backend in split_values(args.fallback_backends):
            normalized = backend.strip()
            if normalized and normalized not in chain:
                chain.append(normalized)
    invalid = [
        backend
        for backend in chain
        if backend
        not in {"firefly", "gemini", "openai", "chatgpt_web", "comfyui_flux", "mlx_flux_local", "mlx_sdxl_local"}
    ]
    if invalid:
        raise ValueError(f"Unsupported backend(s): {', '.join(invalid)}")
    return chain


def parse_parallel_backends(args: argparse.Namespace, chain: Sequence[str]) -> List[str]:
    requested = split_values(args.parallel_backends)
    invalid = [
        backend
        for backend in requested
        if backend not in {"firefly", "gemini", "openai", "chatgpt_web", "comfyui_flux", "mlx_flux_local", "mlx_sdxl_local"}
    ]
    if invalid:
        raise ValueError(f"Unsupported parallel backend(s): {', '.join(invalid)}")
    ordered = []
    for backend in requested:
        if backend in chain and backend not in ordered:
            ordered.append(backend)
    return ordered


def prompt_for_backend(brief: CreativeBrief, variant: str, backend: str) -> str:
    if backend in {"mlx_flux_local", "mlx_sdxl_local"}:
        return build_local_prompt(brief, variant, CURRENT_STYLE_RULES)
    return apply_style_append(build_prompt(brief, variant), CURRENT_STYLE_RULES)


def size_for_backend(args: argparse.Namespace, variant: str, backend: str) -> str:
    variant_spec = VARIANT_SPECS[variant]
    if backend == "mlx_flux_local":
        return local_backend_size(variant_spec["size"], args.local_max_edge, 16)
    if backend == "mlx_sdxl_local":
        return local_backend_size(variant_spec["size"], args.local_max_edge, 64)
    if backend == "comfyui_flux":
        return local_backend_size(variant_spec["size"], args.local_max_edge, 16)
    return variant_spec["size"]


def load_reference_plan(path_value: Optional[str]) -> Optional[dict]:
    if not path_value:
        return None
    path = Path(path_value).expanduser()
    if not path.is_absolute():
        path = (Path.cwd() / path).resolve()
    cache_key = str(path)
    if cache_key in REFERENCE_PLAN_CACHE:
        return REFERENCE_PLAN_CACHE[cache_key]
    if not path.exists():
        return None
    payload = json.loads(path.read_text(encoding="utf-8"))
    REFERENCE_PLAN_CACHE[cache_key] = payload
    return payload


def candidate_image_files(reference_dir: Path) -> List[Path]:
    return sorted(
        path
        for path in reference_dir.rglob("*")
        if path.is_file() and path.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}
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


def score_reference_image(path: Path, variant: str, track: str) -> Tuple[int, float, str]:
    width, height = read_image_size(path)
    orientation_penalty = 4
    ratio_penalty = 999.0
    if width > 0 and height > 0:
        ratio = width / max(height, 1)
        target_ratio = 1.5 if variant == "landscape" else 1.0
        ratio_penalty = abs(ratio - target_ratio)
        if variant == "landscape":
            orientation_penalty = 0 if width >= height else 2
        else:
            orientation_penalty = 0 if abs(width - height) <= width * 0.2 else 1
    name = path.name.lower()
    path_tokens = " ".join(part.lower() for part in path.parts)
    keyword_penalty = 0
    if variant in name:
        keyword_penalty -= 1
    if variant == "landscape" and any(token in name for token in ("wide", "horizontal", "banner")):
        keyword_penalty -= 1
    if variant == "square" and any(token in name for token in ("square", "1x1", "1200x1200")):
        keyword_penalty -= 1
    if any(token in path_tokens for token in TRACK_SPECS.get(track, TRACK_SPECS["people"])["reference_tokens"]):
        keyword_penalty -= 2
    return (orientation_penalty + keyword_penalty, ratio_penalty, path.name)


def reference_candidates_for_track(reference_dir: Path, track: str) -> List[Path]:
    track_dir = reference_dir / track
    if track_dir.exists():
        return candidate_image_files(track_dir)
    return candidate_image_files(reference_dir)


def resolve_reference_images(args: argparse.Namespace, variant: str, track: str) -> Dict[str, str]:
    references: Dict[str, str] = {}
    explicit_style = args.style_reference_image
    explicit_structure = args.structure_reference_image
    if explicit_style:
        references["style"] = str(Path(explicit_style).expanduser().resolve())
    if explicit_structure:
        references["structure"] = str(Path(explicit_structure).expanduser().resolve())

    if references.get("style") and references.get("structure"):
        return references
    reference_plan = load_reference_plan(getattr(args, "reference_plan_json", None))
    if reference_plan:
        track_payload = ((reference_plan.get("tracks") or {}).get(track) or {})
        variant_payload = ((track_payload.get("variants") or {}).get(variant) or {})
        if "style" not in references and variant_payload.get("style"):
            references["style"] = variant_payload["style"]
        if "structure" not in references and variant_payload.get("structure"):
            references["structure"] = variant_payload["structure"]
        if references.get("style") and references.get("structure"):
            return references
    if not args.reference_dir:
        return references

    reference_dir = Path(args.reference_dir).expanduser().resolve()
    if not reference_dir.exists():
        return references

    candidates = sorted(
        reference_candidates_for_track(reference_dir, track),
        key=lambda path: score_reference_image(path, variant, track),
    )
    if not candidates:
        return references
    if "style" not in references:
        references["style"] = str(candidates[0].resolve())
    if "structure" not in references:
        if len(candidates) > 1:
            references["structure"] = str(candidates[1].resolve())
        else:
            references["structure"] = str(candidates[0].resolve())
    return references


def call_gemini_image_generation(
    api_key: str,
    model: str,
    prompt: str,
) -> Tuple[bytes, dict]:
    payload = {
        "contents": [
            {
                "parts": [
                    {
                        "text": prompt,
                    }
                ]
            }
        ],
        "generationConfig": {
            "responseModalities": ["TEXT", "IMAGE"],
        },
    }
    request = urllib.request.Request(
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "x-goog-api-key": api_key,
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=180) as response:
            response_json = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Gemini API error {exc.code}: {body}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Gemini API request failed: {exc}") from exc

    image_part = None
    text_parts: List[str] = []
    for candidate in response_json.get("candidates", []):
        content = candidate.get("content") or {}
        for part in content.get("parts", []):
            inline_data = part.get("inlineData") or part.get("inline_data")
            if inline_data and inline_data.get("data") and image_part is None:
                image_part = inline_data
            if part.get("text"):
                text_parts.append(part["text"])

    if image_part is None:
        raise RuntimeError(f"No inline image returned by Gemini: {response_json}")

    return base64.b64decode(image_part["data"]), {
        "id": response_json.get("responseId"),
        "revised_prompt": "\n".join(text_parts).strip() or None,
        "mime_type": image_part.get("mimeType") or image_part.get("mime_type") or "image/png",
    }


def call_openai_image_generation(
    api_key: str,
    response_model: str,
    prompt: str,
    size: str,
    quality: str,
    background: str,
) -> Tuple[bytes, dict]:
    payload = {
        "model": response_model,
        "input": prompt,
        "tool_choice": {"type": "image_generation"},
        "tools": [
            {
                "type": "image_generation",
                "action": "generate",
                "size": size,
                "quality": quality,
                "background": background,
            }
        ],
    }
    request = urllib.request.Request(
        "https://api.openai.com/v1/responses",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=180) as response:
            response_json = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"OpenAI API error {exc.code}: {body}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"OpenAI API request failed: {exc}") from exc

    image_calls = [
        output for output in response_json.get("output", []) if output.get("type") == "image_generation_call"
    ]
    if not image_calls:
        raise RuntimeError(f"No image_generation_call found in response: {response_json}")
    image_call = image_calls[0]
    result_b64 = image_call.get("result")
    if not result_b64:
        raise RuntimeError(f"Image generation returned no result payload: {image_call}")
    return base64.b64decode(result_b64), image_call


def call_chatgpt_web_image_generation(
    args: argparse.Namespace,
    prompt: str,
    output_path: Path,
) -> dict:
    script_path = Path(args.chatgpt_automation_script).expanduser().resolve()
    if not script_path.exists():
        raise FileNotFoundError(f"ChatGPT automation script not found: {script_path}")

    command = [
        "node",
        str(script_path),
        prompt,
        str(output_path),
        "--timeout-seconds",
        str(max(args.chatgpt_timeout_seconds, 60)),
        "--poll-seconds",
        str(max(args.chatgpt_poll_seconds, 1.0)),
    ]
    if not args.chatgpt_no_reset_chat:
        command.append("--reset-chat")

    process = subprocess.run(
        command,
        cwd=str(Path.cwd()),
        text=True,
        capture_output=True,
        check=False,
    )
    if process.returncode != 0:
        raise RuntimeError(
            "ChatGPT web image generation failed.\n"
            f"stdout:\n{process.stdout}\n"
            f"stderr:\n{process.stderr}"
        )
    if not output_path.exists():
        raise RuntimeError(
            "ChatGPT web generation completed without creating the output image.\n"
            f"stdout:\n{process.stdout}\n"
            f"stderr:\n{process.stderr}"
        )
    return {
        "stdout": process.stdout,
        "stderr": process.stderr,
    }


def request_firefly_access_token(client_id: str, client_secret: str) -> str:
    body = urllib.parse.urlencode(
        {
            "grant_type": "client_credentials",
            "client_id": client_id,
            "client_secret": client_secret,
            "scope": "openid,AdobeID,firefly_api,ff_apis",
        }
    ).encode("utf-8")
    request = urllib.request.Request(
        "https://ims-na1.adobelogin.com/ims/token/v3",
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body_text = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Adobe IMS token error {exc.code}: {body_text}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Adobe IMS token request failed: {exc}") from exc
    token = payload.get("access_token")
    if not token:
        raise RuntimeError(f"Adobe IMS token response missing access_token: {payload}")
    return token


def firefly_auth_headers(client_id: str, access_token: str, content_type: Optional[str] = None) -> Dict[str, str]:
    headers = {
        "x-api-key": client_id,
        "Authorization": f"Bearer {access_token}",
    }
    if content_type:
        headers["Content-Type"] = content_type
    return headers


def upload_firefly_reference_image(client_id: str, access_token: str, image_path: Path) -> str:
    cache_key = str(image_path.resolve())
    if cache_key in FIREFLY_UPLOAD_CACHE:
        return FIREFLY_UPLOAD_CACHE[cache_key]
    if not image_path.exists():
        raise FileNotFoundError(f"Firefly reference image not found: {image_path}")
    mime_type = mimetypes.guess_type(image_path.name)[0] or "image/png"
    request = urllib.request.Request(
        "https://firefly-api.adobe.io/v2/storage/image",
        data=image_path.read_bytes(),
        headers=firefly_auth_headers(client_id, access_token, mime_type),
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body_text = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Firefly storage upload error {exc.code}: {body_text}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Firefly storage upload failed: {exc}") from exc

    image_id = payload.get("images", [{}])[0].get("id") if isinstance(payload.get("images"), list) else None
    if not image_id:
        image_id = payload.get("id") or payload.get("imageId")
    if not image_id:
        raise RuntimeError(f"Firefly storage upload response missing image id: {payload}")
    FIREFLY_UPLOAD_CACHE[cache_key] = image_id
    return image_id


def walk_urls(payload: object) -> List[str]:
    urls: List[str] = []
    if isinstance(payload, dict):
        for value in payload.values():
            urls.extend(walk_urls(value))
    elif isinstance(payload, list):
        for value in payload:
            urls.extend(walk_urls(value))
    elif isinstance(payload, str) and payload.startswith("http"):
        urls.append(payload)
    return urls


def download_binary(url: str, headers: Optional[Dict[str, str]] = None) -> bytes:
    request = urllib.request.Request(url, headers=headers or {}, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=180) as response:
            return response.read()
    except urllib.error.HTTPError as exc:
        body_text = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Download error {exc.code} for {url}: {body_text}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Download failed for {url}: {exc}") from exc


def first_image_url(payload: dict) -> Optional[str]:
    for url in walk_urls(payload):
        lowered = url.lower()
        if any(token in lowered for token in (".png", ".jpg", ".jpeg", ".webp", "image", "download")):
            return url
    urls = walk_urls(payload)
    return urls[0] if urls else None


def firefly_generate_payload(
    prompt: str,
    size: str,
    style_reference_id: Optional[str],
    structure_reference_id: Optional[str],
    style_strength: int,
    structure_strength: int,
) -> dict:
    width, height = parse_image_size(size)
    payload = {
        "prompt": prompt,
        "numVariations": 1,
        "size": {"width": width, "height": height},
        "contentClass": "photo",
    }
    if style_reference_id:
        payload["style"] = {
            "imageReference": {"source": {"uploadId": style_reference_id}},
            "strength": max(0, min(100, style_strength)),
        }
    if structure_reference_id:
        payload["structure"] = {
            "imageReference": {"source": {"uploadId": structure_reference_id}},
            "strength": max(0, min(100, structure_strength)),
        }
    return payload


def call_firefly_image_generation(
    args: argparse.Namespace,
    prompt: str,
    size: str,
    reference_images: Dict[str, str],
) -> Tuple[bytes, dict]:
    client_id = get_firefly_client_id(args)
    if not client_id:
        raise ValueError("FIREFLY_CLIENT_ID or --firefly-client-id is required for the Firefly backend.")
    access_token = get_firefly_access_token(args)
    if not access_token:
        client_secret = get_firefly_client_secret(args)
        if not client_secret:
            raise ValueError(
                "Provide either --firefly-access-token or both --firefly-client-id and --firefly-client-secret."
            )
        access_token = request_firefly_access_token(client_id, client_secret)

    style_reference_id = None
    structure_reference_id = None
    if reference_images.get("style"):
        style_reference_id = upload_firefly_reference_image(
            client_id,
            access_token,
            Path(reference_images["style"]).expanduser().resolve(),
        )
    if reference_images.get("structure"):
        structure_reference_id = upload_firefly_reference_image(
            client_id,
            access_token,
            Path(reference_images["structure"]).expanduser().resolve(),
        )

    request = urllib.request.Request(
        "https://firefly-api.adobe.io/v3/images/generate-async",
        data=json.dumps(
            firefly_generate_payload(
                prompt,
                size,
                style_reference_id,
                structure_reference_id,
                args.firefly_style_strength,
                args.firefly_structure_strength,
            )
        ).encode("utf-8"),
        headers=firefly_auth_headers(client_id, access_token, "application/json"),
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            kickoff_payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body_text = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Firefly generation error {exc.code}: {body_text}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Firefly generation request failed: {exc}") from exc

    status_url = kickoff_payload.get("statusUrl") or kickoff_payload.get("_links", {}).get("self", {}).get("href")
    if not status_url:
        image_url = first_image_url(kickoff_payload)
        if image_url:
            return download_binary(image_url), {
                "id": kickoff_payload.get("jobId") or kickoff_payload.get("id"),
                "revised_prompt": None,
                "mime_type": "image/png",
            }
        raise RuntimeError(f"Firefly kickoff response missing statusUrl: {kickoff_payload}")

    deadline = time.time() + max(args.comfyui_timeout_seconds, 180)
    last_payload = kickoff_payload
    while time.time() < deadline:
        status_request = urllib.request.Request(
            status_url,
            headers=firefly_auth_headers(client_id, access_token),
            method="GET",
        )
        try:
            with urllib.request.urlopen(status_request, timeout=60) as response:
                last_payload = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body_text = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"Firefly status error {exc.code}: {body_text}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"Firefly status request failed: {exc}") from exc

        status = (last_payload.get("status") or last_payload.get("state") or "").lower()
        if status in {"succeeded", "success", "done", "completed"}:
            break
        if status in {"failed", "error", "cancelled", "canceled"}:
            raise RuntimeError(f"Firefly job failed: {last_payload}")
        time.sleep(2)

    image_url = first_image_url(last_payload)
    if not image_url:
        raise RuntimeError(f"Firefly completed without an image URL: {last_payload}")
    return download_binary(image_url), {
        "id": last_payload.get("jobId") or last_payload.get("id"),
        "revised_prompt": None,
        "mime_type": "image/png",
    }


def substitute_workflow_placeholders(payload: object, mapping: Dict[str, object]) -> object:
    if isinstance(payload, dict):
        return {key: substitute_workflow_placeholders(value, mapping) for key, value in payload.items()}
    if isinstance(payload, list):
        return [substitute_workflow_placeholders(value, mapping) for value in payload]
    if isinstance(payload, str):
        full_match = re.fullmatch(r"\{\{([A-Z0-9_]+)\}\}", payload)
        if full_match:
            token = full_match.group(1)
            return mapping.get(token, "")
        rendered = payload
        for key, value in mapping.items():
            rendered = rendered.replace(f"{{{{{key}}}}}", str(value))
        return rendered
    return payload


def parse_comfyui_history_images(payload: dict) -> List[dict]:
    entries: List[dict] = []
    candidate = payload
    if isinstance(payload, dict) and len(payload) == 1:
        candidate = next(iter(payload.values()))
    outputs = candidate.get("outputs") if isinstance(candidate, dict) else None
    if not isinstance(outputs, dict):
        return entries
    for node_data in outputs.values():
        if not isinstance(node_data, dict):
            continue
        for image in node_data.get("images", []):
            if isinstance(image, dict) and image.get("filename"):
                entries.append(image)
    return entries


def call_comfyui_flux(
    args: argparse.Namespace,
    prompt: str,
    negative_prompt: str,
    output_path: Path,
    size: str,
    reference_images: Dict[str, str],
) -> dict:
    if not args.comfyui_workflow_json:
        raise ValueError(
            "ComfyUI backend requires --comfyui-workflow-json exported from the ComfyUI API format."
        )
    workflow_path = Path(args.comfyui_workflow_json).expanduser().resolve()
    if not workflow_path.exists():
        raise FileNotFoundError(f"ComfyUI workflow JSON not found: {workflow_path}")

    width, height = parse_image_size(size)
    workflow = json.loads(workflow_path.read_text(encoding="utf-8"))
    output_prefix = f"creative_{output_path.stem}_{uuid.uuid4().hex[:8]}"
    seed = int.from_bytes(uuid.uuid4().bytes[:4], byteorder="big", signed=False)
    comfy_input_dir = Path("/Users/yanadoo/Documents/ComfyUI/input").resolve()
    comfy_input_dir.mkdir(parents=True, exist_ok=True)

    def stage_reference(path_value: str, label: str) -> str:
        if not path_value:
            return ""
        source_path = Path(path_value).expanduser().resolve()
        if not source_path.exists():
            raise FileNotFoundError(f"ComfyUI reference image not found: {source_path}")
        staged_name = f"{label}_{uuid.uuid4().hex[:8]}_{source_path.name}"
        staged_path = comfy_input_dir / staged_name
        shutil.copy2(source_path, staged_path)
        return staged_name

    style_reference_name = stage_reference(reference_images.get("style", ""), "style")
    structure_reference_name = stage_reference(reference_images.get("structure", ""), "structure")
    prompt_payload = substitute_workflow_placeholders(
        workflow,
        {
            "PROMPT": prompt,
            "NEGATIVE_PROMPT": negative_prompt,
            "WIDTH": width,
            "HEIGHT": height,
            "STEPS": max(args.local_steps, 1),
            "SEED": seed,
            "OUTPUT_PREFIX": output_prefix,
            "STYLE_REFERENCE_IMAGE": style_reference_name,
            "STRUCTURE_REFERENCE_IMAGE": structure_reference_name,
        },
    )

    submit_request = urllib.request.Request(
        f"{args.comfyui_url.rstrip('/')}/prompt",
        data=json.dumps({"prompt": prompt_payload, "client_id": "creative-background-generator"}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(submit_request, timeout=60) as response:
            submit_payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body_text = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"ComfyUI submit error {exc.code}: {body_text}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"ComfyUI submit failed: {exc}") from exc

    prompt_id = submit_payload.get("prompt_id")
    if not prompt_id:
        raise RuntimeError(f"ComfyUI submit response missing prompt_id: {submit_payload}")

    deadline = time.time() + max(args.comfyui_timeout_seconds, 30)
    history_payload = None
    while time.time() < deadline:
        history_request = urllib.request.Request(
            f"{args.comfyui_url.rstrip('/')}/history/{prompt_id}",
            method="GET",
        )
        try:
            with urllib.request.urlopen(history_request, timeout=30) as response:
                history_payload = json.loads(response.read().decode("utf-8"))
        except urllib.error.URLError as exc:
            raise RuntimeError(f"ComfyUI history request failed: {exc}") from exc

        images = parse_comfyui_history_images(history_payload)
        if images:
            image_meta = images[0]
            query = urllib.parse.urlencode(
                {
                    "filename": image_meta["filename"],
                    "subfolder": image_meta.get("subfolder", ""),
                    "type": image_meta.get("type", "output"),
                }
            )
            image_bytes = download_binary(f"{args.comfyui_url.rstrip('/')}/view?{query}")
            save_bytes(output_path, image_bytes)
            return {
                "stdout": json.dumps(history_payload, ensure_ascii=False),
                "stderr": "",
            }
        time.sleep(max(args.comfyui_poll_seconds, 0.5))

    raise RuntimeError(
        f"ComfyUI timed out waiting for prompt {prompt_id}. Last history payload: {history_payload}"
    )


def call_local_mlx_flux(
    local_python: str,
    prompt: str,
    output_path: Path,
    size: str,
    model: str,
    steps: int,
    quantize: bool,
) -> dict:
    local_python_path = Path(local_python).expanduser()
    if not local_python_path.exists():
        raise FileNotFoundError(
            f"Local MLX python not found: {local_python_path}. "
            "Set --local-python or set up the runtime first."
        )
    script_path = (Path.cwd() / "vendor" / "mlx_flux" / "txt2image.py").resolve()
    if not script_path.exists():
        raise FileNotFoundError(f"Vendored MLX FLUX script not found: {script_path}")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    command = [
        str(local_python_path),
        str(script_path),
        prompt,
        "--model",
        model,
        "--n-images",
        "1",
        "--n-rows",
        "1",
        "--image-size",
        size,
        "--steps",
        str(steps),
        "--output",
        str(output_path),
    ]
    if quantize:
        command.append("--quantize")

    process = subprocess.run(
        command,
        cwd=str(script_path.parent),
        text=True,
        capture_output=True,
        check=False,
    )
    if process.returncode != 0:
        raise RuntimeError(
            "Local MLX FLUX generation failed.\n"
            f"stdout:\n{process.stdout}\n"
            f"stderr:\n{process.stderr}"
        )

    if not output_path.exists():
        raise RuntimeError(
            "Local MLX FLUX completed without creating the output image.\n"
            f"stdout:\n{process.stdout}\n"
            f"stderr:\n{process.stderr}"
        )

    return {
        "stdout": process.stdout,
        "stderr": process.stderr,
    }


def call_local_mlx_sdxl(
    local_python: str,
    prompt: str,
    negative_prompt: str,
    output_path: Path,
    size: str,
    model: str,
    steps: int,
    quantize: bool,
) -> dict:
    local_python_path = Path(local_python).expanduser()
    if not local_python_path.exists():
        raise FileNotFoundError(
            f"Local MLX python not found: {local_python_path}. "
            "Set --local-python or set up the runtime first."
        )
    script_path = (Path.cwd() / "mlx_stable_diffusion_generate.py").resolve()
    if not script_path.exists():
        raise FileNotFoundError(f"Local MLX SDXL helper not found: {script_path}")
    width, height = parse_image_size(size)
    command = [
        str(local_python_path),
        str(script_path),
        prompt,
        "--model",
        model,
        "--width",
        str(width),
        "--height",
        str(height),
        "--steps",
        str(steps),
        "--negative-prompt",
        negative_prompt,
        "--output",
        str(output_path),
    ]
    if quantize:
        command.append("--quantize")

    process = subprocess.run(
        command,
        cwd=str(Path.cwd()),
        text=True,
        capture_output=True,
        check=False,
    )
    if process.returncode != 0:
        raise RuntimeError(
            "Local MLX SDXL generation failed.\n"
            f"stdout:\n{process.stdout}\n"
            f"stderr:\n{process.stderr}"
        )
    if not output_path.exists():
        raise RuntimeError(
            "Local MLX SDXL completed without creating the output image.\n"
            f"stdout:\n{process.stdout}\n"
            f"stderr:\n{process.stderr}"
        )
    return {
        "stdout": process.stdout,
        "stderr": process.stderr,
    }


def candidate_output_path(output_dir: Path, creative_id: str, variant: str, backend: str) -> Path:
    return output_dir / "images_candidates" / creative_id / f"{variant}__{backend}.png"


def variant_output_path(output_dir: Path, creative_id: str, variant: str) -> Path:
    return output_dir / "images" / creative_id / f"{variant}.png"


def save_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def generate_with_backend(
    args: argparse.Namespace,
    brief: CreativeBrief,
    variant: str,
    backend: str,
    output_path: Path,
    openai_api_key: Optional[str],
    gemini_api_key: Optional[str],
) -> BackendGenerationResult:
    prompt = prompt_for_backend(brief, variant, backend)
    size = size_for_backend(args, variant, backend)
    reference_images = (
        resolve_reference_images(args, variant, brief.creative_track)
        if backend in {"firefly", "comfyui_flux"}
        else {}
    )

    if backend == "firefly":
        image_bytes, image_call = call_firefly_image_generation(
            args=args,
            prompt=prompt,
            size=size,
            reference_images=reference_images,
        )
        save_bytes(output_path, image_bytes)
        return BackendGenerationResult(
            backend=backend,
            prompt=prompt,
            size=size,
            output_path=output_path,
            mime_type=image_call.get("mime_type") or "image/png",
            image_bytes=image_bytes,
            revised_prompt=image_call.get("revised_prompt"),
            response_id=image_call.get("id"),
            reference_images=reference_images,
        )

    if backend == "gemini":
        if not gemini_api_key:
            raise ValueError("GEMINI_API_KEY is required for the Gemini backend.")
        image_bytes, image_call = call_gemini_image_generation(
            api_key=gemini_api_key,
            model=args.gemini_model,
            prompt=prompt,
        )
        save_bytes(output_path, image_bytes)
        return BackendGenerationResult(
            backend=backend,
            prompt=prompt,
            size=size,
            output_path=output_path,
            mime_type=image_call.get("mime_type") or "image/png",
            image_bytes=image_bytes,
            revised_prompt=image_call.get("revised_prompt"),
            response_id=image_call.get("id"),
            reference_images=reference_images,
        )

    if backend == "openai":
        if not openai_api_key:
            raise ValueError("OPENAI_API_KEY is required for the OpenAI backend.")
        image_bytes, image_call = call_openai_image_generation(
            api_key=openai_api_key,
            response_model=args.response_model,
            prompt=prompt,
            size=VARIANT_SPECS[variant]["size"],
            quality=args.quality,
            background=args.background,
        )
        save_bytes(output_path, image_bytes)
        return BackendGenerationResult(
            backend=backend,
            prompt=prompt,
            size=size,
            output_path=output_path,
            mime_type="image/png",
            image_bytes=image_bytes,
            revised_prompt=image_call.get("revised_prompt"),
            response_id=image_call.get("id"),
            reference_images=reference_images,
        )

    if backend == "chatgpt_web":
        backend_meta = call_chatgpt_web_image_generation(
            args=args,
            prompt=prompt,
            output_path=output_path,
        )
        image_bytes = output_path.read_bytes()
        return BackendGenerationResult(
            backend=backend,
            prompt=prompt,
            size=size,
            output_path=output_path,
            mime_type="image/png",
            image_bytes=image_bytes,
            revised_prompt=backend_meta["stdout"].strip() or None,
            response_id=None,
            reference_images=reference_images,
        )

    validate_local_prompt_language(brief)
    if backend == "comfyui_flux":
        backend_meta = call_comfyui_flux(
            args=args,
            prompt=prompt,
            negative_prompt=build_local_negative_prompt(brief, CURRENT_STYLE_RULES),
            output_path=output_path,
            size=size,
            reference_images=reference_images,
        )
    elif backend == "mlx_flux_local":
        backend_meta = call_local_mlx_flux(
            local_python=args.local_python,
            prompt=prompt,
            output_path=output_path,
            size=size,
            model=args.local_model,
            steps=args.local_steps,
            quantize=not args.local_no_quantize,
        )
    else:
        backend_meta = call_local_mlx_sdxl(
            local_python=args.local_python,
            prompt=prompt,
            negative_prompt=build_local_negative_prompt(brief, CURRENT_STYLE_RULES),
            output_path=output_path,
            size=size,
            model="sdxl" if args.local_model in {"schnell", "dev", "sdxl"} else "sd",
            steps=args.local_steps,
            quantize=not args.local_no_quantize,
        )
    image_bytes = output_path.read_bytes()
    return BackendGenerationResult(
        backend=backend,
        prompt=prompt,
        size=size,
        output_path=output_path,
        mime_type="image/png",
        image_bytes=image_bytes,
        revised_prompt=backend_meta["stdout"].strip() or None,
        response_id=None,
        reference_images=reference_images,
    )


def generate_for_brief(
    args: argparse.Namespace,
    output_dir: Path,
    brief: CreativeBrief,
    openai_api_key: Optional[str],
    gemini_api_key: Optional[str],
) -> Tuple[List[VariantResult], List[str]]:
    results: List[VariantResult] = []
    warnings: List[str] = []
    backend_chain = parse_backend_chain(args)
    parallel_backends = parse_parallel_backends(args, backend_chain)
    for variant in brief.variants:
        output_path = variant_output_path(output_dir, brief.creative_id, variant)
        template_name = (
            brief.template_landscape_name if variant == "landscape" else brief.template_square_name
        )
        primary_backend = backend_chain[0]
        result = VariantResult(
            variant=variant,
            size=size_for_backend(args, variant, primary_backend),
            prompt=prompt_for_backend(brief, variant, primary_backend),
            backend_used=None,
            output_path=str(output_path),
            template_name=template_name,
            background_target_name=brief.background_target_name,
            export_filename=f"{brief.creative_id}_{variant}.png",
        )

        if args.dry_run:
            results.append(result)
            continue

        last_error: Optional[Exception] = None
        successes: Dict[str, BackendGenerationResult] = {}
        if parallel_backends:
            max_workers = max(1, len(parallel_backends))
            with ThreadPoolExecutor(max_workers=max_workers) as executor:
                future_map = {
                    executor.submit(
                        generate_with_backend,
                        args,
                        brief,
                        variant,
                        backend,
                        candidate_output_path(output_dir, brief.creative_id, variant, backend),
                        openai_api_key,
                        gemini_api_key,
                    ): backend
                    for backend in parallel_backends
                }
                for future in as_completed(future_map):
                    backend = future_map[future]
                    try:
                        candidate = future.result()
                        successes[backend] = candidate
                        result.candidate_images[backend] = str(candidate.output_path.resolve())
                    except Exception as exc:  # noqa: BLE001
                        last_error = exc
                        result.candidate_errors[backend] = str(exc)
                        warnings.append(f"{brief.creative_id}/{variant}: {backend} failed: {exc}")

        selected_candidate: Optional[BackendGenerationResult] = None
        for backend in parallel_backends:
            if backend in successes:
                selected_candidate = successes[backend]
                break

        if selected_candidate:
            output_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(selected_candidate.output_path, output_path)
            result.size = selected_candidate.size
            result.prompt = selected_candidate.prompt
            result.backend_used = selected_candidate.backend
            result.mime_type = selected_candidate.mime_type
            result.base64_data = base64.b64encode(selected_candidate.image_bytes).decode("ascii")
            result.revised_prompt = selected_candidate.revised_prompt
            result.response_id = selected_candidate.response_id
            result.reference_images = selected_candidate.reference_images
            results.append(result)
            continue

        sequential_backends = [backend for backend in backend_chain if backend not in parallel_backends]
        for backend in sequential_backends:
            try:
                candidate = generate_with_backend(
                    args=args,
                    brief=brief,
                    variant=variant,
                    backend=backend,
                    output_path=output_path,
                    openai_api_key=openai_api_key,
                    gemini_api_key=gemini_api_key,
                )
                result.prompt = candidate.prompt
                result.size = candidate.size
                result.backend_used = candidate.backend
                result.mime_type = candidate.mime_type
                result.base64_data = base64.b64encode(candidate.image_bytes).decode("ascii")
                result.revised_prompt = candidate.revised_prompt
                result.response_id = candidate.response_id
                result.reference_images = candidate.reference_images
                results.append(result)
                last_error = None
                break
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                warnings.append(f"{brief.creative_id}/{variant}: {backend} failed: {exc}")
        if last_error is not None:
            chain_text = " -> ".join(backend_chain)
            raise RuntimeError(
                f"All background backends failed for {brief.creative_id}/{variant} ({chain_text}). "
                f"Last error: {last_error}"
            ) from last_error
    return results, warnings


def generate_results_for_briefs(
    args: argparse.Namespace,
    output_dir: Path,
    briefs: Sequence[CreativeBrief],
    openai_api_key: Optional[str],
    gemini_api_key: Optional[str],
) -> Tuple[Dict[str, List[VariantResult]], List[str]]:
    generated_results: Dict[str, List[VariantResult]] = {}
    all_warnings: List[str] = []
    max_workers = max(1, min(getattr(args, "brief_workers", 1), len(briefs)))
    if max_workers == 1:
        for brief in briefs:
            results, warnings = generate_for_brief(
                args, output_dir, brief, openai_api_key, gemini_api_key
            )
            generated_results[brief.creative_id] = results
            all_warnings.extend(warnings)
        return generated_results, all_warnings

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        future_map = {
            executor.submit(
                generate_for_brief,
                args,
                output_dir,
                brief,
                openai_api_key,
                gemini_api_key,
            ): brief
            for brief in briefs
        }
        for future in as_completed(future_map):
            brief = future_map[future]
            results, warnings = future.result()
            generated_results[brief.creative_id] = results
            all_warnings.extend(warnings)
    return generated_results, all_warnings


def build_creative_payload(
    source_label: str,
    briefs: Sequence[CreativeBrief],
    generated_results: Dict[str, List[VariantResult]],
) -> dict:
    entries = []
    for brief in briefs:
        text_slots = {
            "slot_creative_id": brief.creative_id,
        }
        for index in range(1, 6):
            text_slots[f"slot_headline_{index}"] = (
                brief.headlines[index - 1] if index <= len(brief.headlines) else ""
            )
            text_slots[f"slot_description_{index}"] = (
                brief.descriptions[index - 1] if index <= len(brief.descriptions) else ""
            )

        frames = []
        for variant_result in generated_results[brief.creative_id]:
            frames.append(
                {
                    "variant": variant_result.variant,
                    "template_name": variant_result.template_name,
                    "background_target_name": variant_result.background_target_name,
                    "output_name": f"{brief.creative_id}_{variant_result.variant}",
                    "export_filename": variant_result.export_filename,
                    "background_image": {
                        "mime_type": variant_result.mime_type,
                        "base64": variant_result.base64_data,
                        "path": variant_result.output_path,
                    },
                    "reference_images": variant_result.reference_images,
                    "candidate_images": variant_result.candidate_images,
                    "candidate_errors": variant_result.candidate_errors,
                    "text_slots": dict(text_slots),
                    "prompt": variant_result.prompt,
                    "revised_prompt": variant_result.revised_prompt,
                }
            )

        entries.append(
            {
                "creative_id": brief.creative_id,
                "source_creative_id": brief.source_creative_id,
                "creative_track": brief.creative_track,
                "campaign_name": brief.campaign_name,
                "campaign_id": brief.campaign_id,
                "ad_group_names": brief.ad_group_names,
                "asset_mode": brief.asset_mode,
                "mandatory_ad_text": brief.mandatory_ad_text,
                "brand_name": brief.brand_name,
                "brand_name_en": brief.brand_name_en,
                "product_name": brief.product_name,
                "product_name_en": brief.product_name_en,
                "usp": brief.usp,
                "usp_en": brief.usp_en,
                "situation": brief.situation,
                "situation_en": brief.situation_en,
                "audience": brief.audience,
                "audience_en": brief.audience_en,
                "visual_style": brief.visual_style,
                "visual_style_en": brief.visual_style_en,
                "color_palette": brief.color_palette,
                "color_palette_en": brief.color_palette_en,
                "mood": brief.mood,
                "mood_en": brief.mood_en,
                "must_include": brief.must_include,
                "must_include_en": brief.must_include_en,
                "avoid": brief.avoid,
                "avoid_en": brief.avoid_en,
                "text_safe_zone": brief.text_safe_zone,
                "headlines": brief.headlines,
                "descriptions": brief.descriptions,
                "frames": frames,
            }
        )

    return {
        "version": 1,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "source": source_label,
        "entries": entries,
    }


def build_figma_payload(
    source_label: str,
    briefs: Sequence[CreativeBrief],
    generated_results: Dict[str, List[VariantResult]],
) -> dict:
    return build_creative_payload(source_label, briefs, generated_results)


def build_prompt_preview(briefs: Sequence[CreativeBrief], generated_results: Dict[str, List[VariantResult]]) -> dict:
    return {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "entries": [
            {
                "creative_id": brief.creative_id,
                "variants": [asdict(result) for result in generated_results[brief.creative_id]],
            }
            for brief in briefs
        ],
    }


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> int:
    global CURRENT_STYLE_RULES
    args = parse_args()
    output_dir = Path(args.output_dir).expanduser().resolve()
    context = load_manifest(args)
    CURRENT_STYLE_RULES = load_style_rules(args.style_rules_json)
    briefs = filter_briefs(args, load_briefs(context))
    briefs = expand_briefs_for_tracks(briefs, parse_creative_tracks(args.creative_tracks))
    if not briefs:
        raise ValueError("No creative briefs matched the current filters.")

    openai_api_key = get_api_key(args)
    gemini_api_key = get_gemini_api_key(args)
    generated_results, all_warnings = generate_results_for_briefs(
        args,
        output_dir,
        briefs,
        openai_api_key,
        gemini_api_key,
    )

    prompt_preview_path = output_dir / "prompt_preview.json"
    creative_payload_path = output_dir / "creative_payload.json"
    figma_payload_path = output_dir / "figma_payload.json"
    write_json(prompt_preview_path, build_prompt_preview(briefs, generated_results))
    creative_payload = build_creative_payload(context.source_label, briefs, generated_results)
    write_json(creative_payload_path, creative_payload)
    write_json(figma_payload_path, creative_payload)

    print(f"prompt_preview: {prompt_preview_path}")
    print(f"creative_payload: {creative_payload_path}")
    print(f"figma_payload: {figma_payload_path}")
    if args.dry_run:
        print("mode: dry-run")
    else:
        print("mode: generated")
    for warning in all_warnings:
        print(f"warning: {warning}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit(130)
