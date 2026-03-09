#!/usr/bin/env python3
"""
Render final Google Ads-ready banners from a creative payload JSON.
"""

from __future__ import annotations

import argparse
import base64
import html
import json
import math
import re
from dataclasses import dataclass
from datetime import datetime
from io import BytesIO
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from PIL import Image, ImageColor, ImageDraw, ImageFilter, ImageFont


DEFAULT_OUTPUT_DIR = "agent_reports/rendered_creatives"
DEFAULT_STYLE_RULES = "creative_style_rules_ym_ads.json"
DEFAULT_FONT_PATH = "/System/Library/Fonts/AppleSDGothicNeo.ttc"
DEFAULT_FALLBACK_FONT_PATH = "/System/Library/Fonts/Supplemental/Arial Unicode.ttf"

VARIANT_SPECS = {
    "landscape": {
        "size": (1200, 628),
        "panel_box": (44, 34, 644, 594),
        "copy_left": 78,
        "copy_width": 520,
        "brand_y": 58,
        "headline_1_y": 128,
        "headline_1_h": 166,
        "headline_2_y": 286,
        "headline_2_h": 120,
        "body_y": 410,
        "body_h": 76,
        "chips_y": 492,
        "cta_y": 532,
        "badge_box": (924, 54, 1128, 132),
        "glow_center": (930, 432),
    },
    "square": {
        "size": (1200, 1200),
        "panel_box": (54, 54, 1108, 1118),
        "copy_left": 88,
        "copy_width": 820,
        "brand_y": 86,
        "headline_1_y": 188,
        "headline_1_h": 268,
        "headline_2_y": 470,
        "headline_2_h": 164,
        "body_y": 652,
        "body_h": 118,
        "chips_y": 800,
        "cta_y": 976,
        "badge_box": (864, 92, 1100, 186),
        "glow_center": (950, 980),
    },
}


@dataclass
class RenderedFrame:
    creative_id: str
    variant: str
    export_filename: str
    output_path: str
    editable_svg_path: str
    width: int
    height: int
    objects: List[dict]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Render final banner images from creative_payload.json."
    )
    parser.add_argument(
        "--creative-payload",
        required=True,
        help="Path to creative_payload.json.",
    )
    parser.add_argument(
        "--output-dir",
        default=DEFAULT_OUTPUT_DIR,
        help="Directory for rendered banner PNGs and metadata.",
    )
    parser.add_argument(
        "--style-rules-json",
        default=DEFAULT_STYLE_RULES,
        help="Optional style rules JSON derived from reference creatives.",
    )
    parser.add_argument(
        "--font-path",
        default=DEFAULT_FONT_PATH,
        help="Primary font path for Korean copy.",
    )
    parser.add_argument(
        "--fallback-font-path",
        default=DEFAULT_FALLBACK_FONT_PATH,
        help="Fallback font path if the primary font is unavailable.",
    )
    return parser.parse_args()


def read_json(path_value: str) -> dict:
    path = Path(path_value).expanduser().resolve()
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def xml_escape(value: str) -> str:
    return html.escape(value, quote=True)


def load_image_from_frame(frame: dict) -> Image.Image:
    background = frame.get("background_image") or {}
    image_path = background.get("path")
    if image_path:
        path = Path(image_path).expanduser().resolve()
        if path.exists():
            return Image.open(path).convert("RGBA")

    base64_data = background.get("base64")
    if base64_data:
        return Image.open(BytesIO(base64.b64decode(base64_data))).convert("RGBA")

    raise FileNotFoundError(f"Missing background image for frame: {frame.get('output_name')}")


def load_style_rules(path_value: str) -> Optional[dict]:
    if not path_value:
        return None
    path = Path(path_value).expanduser()
    if not path.is_absolute():
        path = (Path.cwd() / path).resolve()
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def font_path_candidates(primary_path: str, fallback_path: str) -> List[str]:
    seen: List[str] = []
    for value in (primary_path, fallback_path, DEFAULT_FONT_PATH, DEFAULT_FALLBACK_FONT_PATH):
        if value and value not in seen and Path(value).exists():
            seen.append(value)
    if not seen:
        raise FileNotFoundError("No usable font file found for banner rendering.")
    return seen


def load_font(paths: Sequence[str], size: int) -> ImageFont.FreeTypeFont:
    last_error: Optional[Exception] = None
    for path in paths:
        try:
            return ImageFont.truetype(path, size=size)
        except OSError as exc:
            last_error = exc
    raise RuntimeError(f"Failed to load any configured font: {last_error}")


def cover_resize(image: Image.Image, size: Tuple[int, int]) -> Image.Image:
    target_w, target_h = size
    src_w, src_h = image.size
    scale = max(target_w / src_w, target_h / src_h)
    resized = image.resize((int(src_w * scale), int(src_h * scale)), Image.Resampling.LANCZOS)
    left = max(0, (resized.width - target_w) // 2)
    top = max(0, (resized.height - target_h) // 2)
    return resized.crop((left, top, left + target_w, top + target_h))


def luminance(image: Image.Image) -> float:
    sample = image.convert("RGB").resize((1, 1), Image.Resampling.BILINEAR)
    red, green, blue = sample.getpixel((0, 0))
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def tokenize_color_palette(value: str) -> str:
    return re.sub(r"[^a-z0-9가-힣]+", " ", value.lower())


def rgba(value: str, alpha: Optional[int] = None) -> Tuple[int, int, int, int]:
    red, green, blue = ImageColor.getrgb(value)
    return red, green, blue, 255 if alpha is None else alpha


def choose_palette(entry: dict, style_rules: Optional[dict], background_luma: float) -> Dict[str, Tuple[int, int, int, int]]:
    palette_text = " ".join(
        [
            entry.get("color_palette", ""),
            entry.get("visual_style", ""),
            entry.get("mood", ""),
            " ".join((style_rules or {}).get("visual_direction", {}).get("palette", [])),
        ]
    )
    tokens = tokenize_color_palette(palette_text)

    accent = rgba("#1ddc78")
    accent_alt = rgba("#ffe34d")
    chip_fill = rgba("#ffffff", 228)
    text_primary = rgba("#ffffff")
    text_secondary = rgba("#e8f6ee")
    panel_fill = rgba("#07110f", 178 if background_luma > 145 else 156)
    panel_border = rgba("#67f0a7", 94)
    cta_fill = rgba("#050a09", 236)

    if "pink" in tokens or "magenta" in tokens:
        accent = rgba("#ff3f93")
        accent_alt = rgba("#ffd64d")
        panel_border = rgba("#ff8cc0", 86)
    elif "yellow" in tokens or "gold" in tokens:
        accent = rgba("#ffd84a")
        accent_alt = rgba("#18d96a")
    elif "blue" in tokens or "navy" in tokens:
        accent = rgba("#55d8ff")
        accent_alt = rgba("#9eff2f")
        panel_border = rgba("#8ce2ff", 88)

    if "cream" in tokens or "light neutral" in tokens:
        chip_fill = rgba("#fff8ea", 232)

    if background_luma < 88:
        panel_fill = rgba("#08110f", 132)
        panel_border = rgba("#8cf8b3", 110)

    return {
        "panel_fill": panel_fill,
        "panel_border": panel_border,
        "text_primary": text_primary,
        "text_secondary": text_secondary,
        "text_dark": rgba("#07100d"),
        "accent": accent,
        "accent_alt": accent_alt,
        "chip_fill": chip_fill,
        "chip_text": rgba("#07100d"),
        "badge_fill": accent_alt,
        "badge_text": rgba("#05110c"),
        "cta_fill": cta_fill,
        "cta_text": rgba("#ffffff"),
        "glow": accent,
    }


def wrap_text(text: str, font: ImageFont.FreeTypeFont, max_width: int, max_lines: int) -> List[str]:
    value = (text or "").strip()
    if not value:
        return []

    lines: List[str] = []
    current = ""
    for character in value:
        if character == "\n":
            if current:
                lines.append(current)
                current = ""
            continue
        candidate = current + character
        width = font.getbbox(candidate)[2] - font.getbbox(candidate)[0]
        if width <= max_width or not current:
            current = candidate
            continue
        lines.append(current)
        current = character

    if current:
        lines.append(current)

    if len(lines) <= max_lines:
        return lines

    clipped = lines[:max_lines]
    last_line = clipped[-1]
    while last_line and (font.getbbox(last_line + "…")[2] - font.getbbox(last_line + "…")[0]) > max_width:
        last_line = last_line[:-1]
    clipped[-1] = (last_line or clipped[-1]) + "…"
    return clipped


def text_block_size(lines: Sequence[str], font: ImageFont.FreeTypeFont, spacing: int) -> Tuple[int, int]:
    widths = []
    heights = []
    for line in lines:
        left, top, right, bottom = font.getbbox(line)
        widths.append(right - left)
        heights.append(bottom - top)
    width = max(widths, default=0)
    height = sum(heights) + spacing * max(0, len(lines) - 1)
    return width, height


def fit_text_block(
    text: str,
    font_paths: Sequence[str],
    max_width: int,
    max_height: int,
    start_size: int,
    min_size: int,
    max_lines: int,
) -> Tuple[ImageFont.FreeTypeFont, List[str], int]:
    fallback_font = load_font(font_paths, min_size)
    fallback_lines = wrap_text(text, fallback_font, max_width, max_lines)
    fallback_spacing = max(8, int(min_size * 0.14))

    for size in range(start_size, min_size - 1, -2):
        font = load_font(font_paths, size)
        lines = wrap_text(text, font, max_width, max_lines)
        spacing = max(10, int(size * 0.14))
        width, height = text_block_size(lines, font, spacing)
        if width <= max_width and height <= max_height:
            return font, lines, spacing

    return fallback_font, fallback_lines, fallback_spacing


def draw_shadowed_text(
    canvas: Image.Image,
    position: Tuple[int, int],
    lines: Sequence[str],
    font: ImageFont.FreeTypeFont,
    fill: Tuple[int, int, int, int],
    spacing: int,
    shadow_alpha: int,
) -> Tuple[int, int]:
    draw = ImageDraw.Draw(canvas)
    x, y = position
    max_width = 0
    total_height = 0
    shadow_fill = (0, 0, 0, shadow_alpha)
    for line in lines:
        left, top, right, bottom = font.getbbox(line)
        width = right - left
        height = bottom - top
        draw.text((x + 3, y + 4), line, font=font, fill=shadow_fill)
        draw.text((x, y), line, font=font, fill=fill)
        y += height + spacing
        total_height += height + spacing
        max_width = max(max_width, width)
    if lines:
        total_height -= spacing
    return max_width, total_height


def draw_round_rect(draw: ImageDraw.ImageDraw, box: Tuple[int, int, int, int], radius: int, fill, outline=None, width: int = 1) -> None:
    draw.rounded_rectangle(box, radius=radius, fill=fill, outline=outline, width=width)


def add_overlay_layers(
    base: Image.Image,
    spec: dict,
    palette: Dict[str, Tuple[int, int, int, int]],
) -> List[dict]:
    width, height = base.size
    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    panel_box = spec["panel_box"]
    draw_round_rect(draw, panel_box, radius=38, fill=palette["panel_fill"], outline=palette["panel_border"], width=2)

    gradient = Image.new("L", (width, height), 0)
    gradient_px = gradient.load()
    for y in range(height):
        for x in range(width):
            x_strength = 1.0 - min(1.0, x / max(1, int(width * 0.88)))
            y_strength = 1.0 - min(1.0, y / max(1, int(height * 0.74)))
            alpha = int(100 * max(x_strength, y_strength))
            gradient_px[x, y] = alpha
    left_overlay = Image.new("RGBA", (width, height), palette["panel_fill"])
    overlay = Image.alpha_composite(overlay, Image.composite(left_overlay, Image.new("RGBA", (width, height), (0, 0, 0, 0)), gradient))

    glow = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    glow_draw = ImageDraw.Draw(glow)
    center_x, center_y = spec["glow_center"]
    glow_draw.ellipse((center_x - 120, center_y - 120, center_x + 120, center_y + 120), fill=(palette["glow"][0], palette["glow"][1], palette["glow"][2], 58))
    glow = glow.filter(ImageFilter.GaussianBlur(36))
    overlay = Image.alpha_composite(overlay, glow)

    base.alpha_composite(overlay)
    return [
        {
            "type": "panel",
            "box": list(panel_box),
            "fill": list(palette["panel_fill"]),
            "outline": list(palette["panel_border"]),
        },
        {
            "type": "glow",
            "center": [center_x, center_y],
            "radius": 120,
            "fill": list((palette["glow"][0], palette["glow"][1], palette["glow"][2], 58)),
        },
    ]


def normalize_text(value: str) -> str:
    return re.sub(r"\s+", " ", (value or "").strip())


def infer_badge_text(entry: dict) -> str:
    mandatory = normalize_text(entry.get("mandatory_ad_text", ""))
    if mandatory:
        return mandatory[:16]

    joined = " ".join(
        [entry.get("usp", ""), *list(entry.get("headlines") or []), *list(entry.get("descriptions") or [])]
    )
    if "출석" in joined and "보너스" in joined:
        return "출석 보너스"
    if "리워드" in joined or "적립" in joined:
        return "리워드"
    if "혜택" in joined:
        return "혜택 집중"
    return "지금 주목"


def infer_cta_text(entry: dict) -> str:
    joined = " ".join(
        [entry.get("usp", ""), entry.get("mandatory_ad_text", ""), *list(entry.get("headlines") or [])]
    )
    if "출석" in joined and "보너스" in joined:
        return "보너스 받기"
    if "설치" in joined or "다운로드" in joined:
        return "지금 설치"
    if "리워드" in joined or "적립" in joined or "혜택" in joined:
        return "혜택 보기"
    return "지금 시작"


def choose_brand_anchor(entry: dict) -> str:
    for key in ("brand_name", "product_name", "campaign_name", "creative_id"):
        value = normalize_text(entry.get(key, ""))
        if value:
            return value[:18]
    return "APP CREATIVE"


def extract_display_copy(entry: dict) -> dict:
    headlines = [normalize_text(value) for value in entry.get("headlines") or [] if normalize_text(value)]
    descriptions = [normalize_text(value) for value in entry.get("descriptions") or [] if normalize_text(value)]

    primary = headlines[0] if headlines else normalize_text(entry.get("usp", "")) or entry["creative_id"]
    secondary = headlines[1] if len(headlines) > 1 else ""
    body = descriptions[0] if descriptions else normalize_text(entry.get("usp", ""))
    chips = headlines[2:5]
    if not chips:
        chips = []
        for description in descriptions[1:4]:
            compact = description[:16].rstrip(".")
            if compact:
                chips.append(compact)
    return {
        "brand": choose_brand_anchor(entry),
        "primary": primary,
        "secondary": secondary,
        "body": body,
        "chips": chips[:3],
        "badge": infer_badge_text(entry),
        "cta": infer_cta_text(entry),
    }


def render_brand_chip(
    image: Image.Image,
    draw: ImageDraw.ImageDraw,
    font_paths: Sequence[str],
    left: int,
    top: int,
    copy_width: int,
    text: str,
    palette: Dict[str, Tuple[int, int, int, int]],
) -> dict:
    font = load_font(font_paths, 24)
    text_w = font.getbbox(text)[2] - font.getbbox(text)[0]
    box = (left, top, min(left + text_w + 42, left + copy_width), top + 48)
    draw_round_rect(draw, box, radius=24, fill=(palette["chip_fill"][0], palette["chip_fill"][1], palette["chip_fill"][2], 220))
    draw.text((box[0] + 20, box[1] + 10), text, font=font, fill=palette["chip_text"])
    return {"type": "brand_chip", "text": text, "box": list(box)}


def render_badge(
    image: Image.Image,
    draw: ImageDraw.ImageDraw,
    font_paths: Sequence[str],
    box: Tuple[int, int, int, int],
    text: str,
    palette: Dict[str, Tuple[int, int, int, int]],
) -> dict:
    draw_round_rect(draw, box, radius=28, fill=(palette["badge_fill"][0], palette["badge_fill"][1], palette["badge_fill"][2], 236))
    font, lines, spacing = fit_text_block(text, font_paths, box[2] - box[0] - 32, box[3] - box[1] - 18, 28, 18, 2)
    block_w, block_h = text_block_size(lines, font, spacing)
    x = box[0] + (box[2] - box[0] - block_w) // 2
    y = box[1] + (box[3] - box[1] - block_h) // 2
    draw_shadowed_text(image, (x, y), lines, font, palette["badge_text"], spacing, 42)
    return {"type": "badge", "text": text, "box": list(box)}


def render_text_block(
    image: Image.Image,
    font_paths: Sequence[str],
    left: int,
    top: int,
    max_width: int,
    max_height: int,
    text: str,
    start_size: int,
    min_size: int,
    max_lines: int,
    fill: Tuple[int, int, int, int],
    shadow_alpha: int,
    object_type: str,
) -> Tuple[dict, int]:
    font, lines, spacing = fit_text_block(text, font_paths, max_width, max_height, start_size, min_size, max_lines)
    width, height = draw_shadowed_text(image, (left, top), lines, font, fill, spacing, shadow_alpha)
    return {
        "type": object_type,
        "text": text,
        "box": [left, top, left + width, top + height],
        "font_size": font.size,
        "lines": list(lines),
    }, height


def render_chip_row(
    draw: ImageDraw.ImageDraw,
    font_paths: Sequence[str],
    left: int,
    top: int,
    max_width: int,
    chips: Sequence[str],
    palette: Dict[str, Tuple[int, int, int, int]],
) -> List[dict]:
    font = load_font(font_paths, 22)
    x = left
    objects: List[dict] = []
    for chip in chips:
        label = chip[:18]
        text_w = font.getbbox(label)[2] - font.getbbox(label)[0]
        box = (x, top, x + text_w + 34, top + 44)
        if box[2] > left + max_width:
            break
        draw_round_rect(draw, box, radius=22, fill=(palette["chip_fill"][0], palette["chip_fill"][1], palette["chip_fill"][2], 234))
        draw.text((box[0] + 17, box[1] + 9), label, font=font, fill=palette["chip_text"])
        objects.append({"type": "chip", "text": label, "box": list(box)})
        x = box[2] + 12
    return objects


def render_cta(
    draw: ImageDraw.ImageDraw,
    font_paths: Sequence[str],
    left: int,
    top: int,
    text: str,
    palette: Dict[str, Tuple[int, int, int, int]],
) -> dict:
    font = load_font(font_paths, 30)
    label = f"{text}  >"
    text_w = font.getbbox(label)[2] - font.getbbox(label)[0]
    box = (left, top, left + text_w + 54, top + 66)
    draw_round_rect(draw, box, radius=30, fill=(palette["cta_fill"][0], palette["cta_fill"][1], palette["cta_fill"][2], 238))
    draw.text((box[0] + 28, box[1] + 15), label, font=font, fill=palette["cta_text"])
    return {"type": "cta", "text": text, "box": list(box)}


def rgba_css(color: Tuple[int, int, int, int]) -> str:
    red, green, blue, alpha = color
    if alpha >= 255:
        return f"rgb({red},{green},{blue})"
    return f"rgba({red},{green},{blue},{round(alpha / 255, 3)})"


def box_from_points(points: Sequence[int]) -> Tuple[int, int, int, int]:
    return int(points[0]), int(points[1]), int(points[2]), int(points[3])


def object_by_type(objects: Sequence[dict], object_type: str) -> Optional[dict]:
    for item in objects:
        if item.get("type") == object_type:
            return item
    return None


def objects_by_type(objects: Sequence[dict], object_type: str) -> List[dict]:
    return [item for item in objects if item.get("type") == object_type]


def text_line_y_positions(box: Tuple[int, int, int, int], font_size: int, lines: Sequence[str]) -> List[int]:
    line_height = max(int(font_size * 1.12), font_size + 4)
    top = box[1]
    return [top + (index * line_height) + font_size for index in range(len(lines))]


def svg_text_group(
    object_id: str,
    box: Tuple[int, int, int, int],
    font_size: int,
    lines: Sequence[str],
    fill: str,
    shadow_fill: str,
    font_family: str,
    font_weight: int,
) -> str:
    x = box[0]
    line_positions = text_line_y_positions(box, font_size, lines)
    shadow_lines = []
    main_lines = []
    for index, (line, baseline_y) in enumerate(zip(lines, line_positions), start=1):
        escaped = xml_escape(line)
        shadow_lines.append(
            f'<text id="{object_id}-shadow-{index}" x="{x + 3}" y="{baseline_y + 4}" '
            f'font-family="{font_family}" font-size="{font_size}px" font-weight="{font_weight}" '
            f'fill="{shadow_fill}">{escaped}</text>'
        )
        main_lines.append(
            f'<text id="{object_id}-{index}" x="{x}" y="{baseline_y}" '
            f'font-family="{font_family}" font-size="{font_size}px" font-weight="{font_weight}" '
            f'fill="{fill}">{escaped}</text>'
        )
    return "\n".join(shadow_lines + main_lines)


def save_editable_svg(
    svg_path: Path,
    entry: dict,
    frame: dict,
    objects: Sequence[dict],
    palette: Dict[str, Tuple[int, int, int, int]],
    size: Tuple[int, int],
    background_image: Image.Image,
) -> None:
    width, height = size
    font_family = "Apple SD Gothic Neo"
    png_buffer = BytesIO()
    background_image.convert("RGB").save(png_buffer, format="PNG")
    background_b64 = base64.b64encode(png_buffer.getvalue()).decode("ascii")

    panel = object_by_type(objects, "panel")
    glow = object_by_type(objects, "glow")
    brand_chip = object_by_type(objects, "brand_chip")
    badge = object_by_type(objects, "badge")
    headline_primary = object_by_type(objects, "headline_primary")
    headline_secondary = object_by_type(objects, "headline_secondary")
    body_copy = object_by_type(objects, "body_copy")
    cta = object_by_type(objects, "cta")
    chips = objects_by_type(objects, "chip")

    svg_parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        "<defs>",
        '<filter id="softBlur" x="-20%" y="-20%" width="140%" height="140%">',
        '<feGaussianBlur stdDeviation="26" />',
        "</filter>",
        "</defs>",
        f'<image id="background-image" href="data:image/png;base64,{background_b64}" x="0" y="0" width="{width}" height="{height}" preserveAspectRatio="xMidYMid slice" />',
    ]

    if panel:
        left, top, right, bottom = box_from_points(panel["box"])
        svg_parts.append(
            f'<rect id="panel" x="{left}" y="{top}" width="{right-left}" height="{bottom-top}" rx="38" '
            f'fill="{rgba_css(tuple(panel["fill"]))}" stroke="{rgba_css(tuple(panel["outline"]))}" stroke-width="2" />'
        )
    if glow:
        center_x, center_y = glow["center"]
        radius = glow["radius"]
        glow_fill = tuple(glow["fill"])
        svg_parts.append(
            f'<circle id="glow" cx="{center_x}" cy="{center_y}" r="{radius}" fill="{rgba_css(glow_fill)}" filter="url(#softBlur)" />'
        )
    if brand_chip:
        left, top, right, bottom = box_from_points(brand_chip["box"])
        svg_parts.append(
            f'<rect id="brand-chip-bg" x="{left}" y="{top}" width="{right-left}" height="{bottom-top}" rx="24" fill="{rgba_css((palette["chip_fill"][0], palette["chip_fill"][1], palette["chip_fill"][2], 220))}" />'
        )
        svg_parts.append(
            f'<text id="brand-chip-text" x="{left+20}" y="{top+31}" font-family="{font_family}" font-size="24px" font-weight="600" fill="{rgba_css(palette["chip_text"])}">{xml_escape(brand_chip["text"])}</text>'
        )
    if badge:
        left, top, right, bottom = box_from_points(badge["box"])
        svg_parts.append(
            f'<rect id="badge-bg" x="{left}" y="{top}" width="{right-left}" height="{bottom-top}" rx="28" fill="{rgba_css((palette["badge_fill"][0], palette["badge_fill"][1], palette["badge_fill"][2], 236))}" />'
        )
        svg_parts.append(
            f'<text id="badge-text" x="{left+36}" y="{top+52}" font-family="{font_family}" font-size="28px" font-weight="700" fill="{rgba_css(palette["badge_text"])}">{xml_escape(badge["text"])}</text>'
        )
    if headline_primary:
        svg_parts.append(
            svg_text_group(
                "headline-primary",
                box_from_points(headline_primary["box"]),
                int(headline_primary["font_size"]),
                headline_primary["lines"],
                rgba_css(palette["text_primary"]),
                "rgba(0,0,0,0.36)",
                font_family,
                700,
            )
        )
    if headline_secondary:
        svg_parts.append(
            svg_text_group(
                "headline-secondary",
                box_from_points(headline_secondary["box"]),
                int(headline_secondary["font_size"]),
                headline_secondary["lines"],
                rgba_css(palette["accent_alt"]),
                "rgba(0,0,0,0.34)",
                font_family,
                700,
            )
        )
    if body_copy:
        svg_parts.append(
            svg_text_group(
                "body-copy",
                box_from_points(body_copy["box"]),
                int(body_copy["font_size"]),
                body_copy["lines"],
                rgba_css(palette["text_secondary"]),
                "rgba(0,0,0,0.26)",
                font_family,
                500,
            )
        )
    for index, chip in enumerate(chips, start=1):
        left, top, right, bottom = box_from_points(chip["box"])
        svg_parts.append(
            f'<rect id="chip-bg-{index}" x="{left}" y="{top}" width="{right-left}" height="{bottom-top}" rx="22" fill="{rgba_css((palette["chip_fill"][0], palette["chip_fill"][1], palette["chip_fill"][2], 234))}" />'
        )
        svg_parts.append(
            f'<text id="chip-text-{index}" x="{left+17}" y="{top+29}" font-family="{font_family}" font-size="22px" font-weight="600" fill="{rgba_css(palette["chip_text"])}">{xml_escape(chip["text"])}</text>'
        )
    if cta:
        left, top, right, bottom = box_from_points(cta["box"])
        svg_parts.append(
            f'<rect id="cta-bg" x="{left}" y="{top}" width="{right-left}" height="{bottom-top}" rx="30" fill="{rgba_css((palette["cta_fill"][0], palette["cta_fill"][1], palette["cta_fill"][2], 238))}" />'
        )
        svg_parts.append(
            f'<text id="cta-text" x="{left+28}" y="{top+45}" font-family="{font_family}" font-size="30px" font-weight="700" fill="{rgba_css(palette["cta_text"])}">{xml_escape(cta["text"] + "  >")}</text>'
        )

    svg_parts.append("</svg>")
    svg_path.parent.mkdir(parents=True, exist_ok=True)
    svg_path.write_text("\n".join(svg_parts), encoding="utf-8")


def render_frame(
    entry: dict,
    frame: dict,
    output_dir: Path,
    font_paths: Sequence[str],
    style_rules: Optional[dict],
) -> RenderedFrame:
    variant = frame["variant"]
    spec = VARIANT_SPECS[variant]
    base = cover_resize(load_image_from_frame(frame), spec["size"])
    base_luma = luminance(base)
    palette = choose_palette(entry, style_rules, base_luma)
    objects = add_overlay_layers(base, spec, palette)
    draw = ImageDraw.Draw(base)

    copy = extract_display_copy(entry)
    objects.append(
        render_brand_chip(
            base,
            draw,
            font_paths,
            spec["copy_left"],
            spec["brand_y"],
            spec["copy_width"],
            copy["brand"],
            palette,
        )
    )
    objects.append(render_badge(base, draw, font_paths, spec["badge_box"], copy["badge"], palette))

    primary_obj, _ = render_text_block(
        base,
        font_paths,
        spec["copy_left"],
        spec["headline_1_y"],
        spec["copy_width"],
        spec["headline_1_h"],
        copy["primary"],
        96 if variant == "landscape" else 116,
        48 if variant == "landscape" else 54,
        3,
        palette["text_primary"],
        92,
        "headline_primary",
    )
    objects.append(primary_obj)

    if copy["secondary"]:
        secondary_obj, _ = render_text_block(
            base,
            font_paths,
            spec["copy_left"],
            spec["headline_2_y"],
            spec["copy_width"],
            spec["headline_2_h"],
            copy["secondary"],
            56 if variant == "landscape" else 68,
            28 if variant == "landscape" else 34,
            2,
            palette["accent_alt"],
            86,
            "headline_secondary",
        )
        objects.append(secondary_obj)

    if copy["body"]:
        body_obj, _ = render_text_block(
            base,
            font_paths,
            spec["copy_left"],
            spec["body_y"],
            spec["copy_width"],
            spec["body_h"],
            copy["body"],
            30 if variant == "landscape" else 36,
            20 if variant == "landscape" else 24,
            3,
            palette["text_secondary"],
            66,
            "body_copy",
        )
        objects.append(body_obj)

    objects.extend(
        render_chip_row(
            draw,
            font_paths,
            spec["copy_left"],
            spec["chips_y"],
            spec["copy_width"],
            copy["chips"],
            palette,
        )
    )
    objects.append(render_cta(draw, font_paths, spec["copy_left"], spec["cta_y"], copy["cta"], palette))

    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = output_dir / frame["export_filename"]
    svg_dir = output_dir.parent / "editable_svg"
    svg_path = svg_dir / f"{Path(frame['export_filename']).stem}.svg"
    base.convert("RGB").save(output_path, format="PNG")
    save_editable_svg(svg_path, entry, frame, objects, palette, spec["size"], base)
    return RenderedFrame(
        creative_id=entry["creative_id"],
        variant=variant,
        export_filename=frame["export_filename"],
        output_path=str(output_path.resolve()),
        editable_svg_path=str(svg_path.resolve()),
        width=spec["size"][0],
        height=spec["size"][1],
        objects=objects,
    )


def render_payload(payload: dict, output_dir: Path, font_paths: Sequence[str], style_rules: Optional[dict]) -> dict:
    rendered_entries = []
    render_root = output_dir.resolve()
    images_dir = render_root / "images"
    for entry in payload.get("entries", []):
        frames = []
        for frame in entry.get("frames", []):
            rendered = render_frame(entry, frame, images_dir, font_paths, style_rules)
            frames.append(
                {
                    "variant": rendered.variant,
                    "export_filename": rendered.export_filename,
                    "output_path": rendered.output_path,
                    "editable_svg_path": rendered.editable_svg_path,
                    "size": f"{rendered.width}x{rendered.height}",
                    "objects": rendered.objects,
                }
            )
        rendered_entries.append(
            {
                "creative_id": entry["creative_id"],
                "campaign_name": entry.get("campaign_name") or "",
                "campaign_id": entry.get("campaign_id") or "",
                "ad_group_names": entry.get("ad_group_names") or [],
                "asset_mode": entry.get("asset_mode") or "REPLACE",
                "headlines": entry.get("headlines") or [],
                "descriptions": entry.get("descriptions") or [],
                "frames": frames,
            }
        )

    report = {
        "version": 1,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "source": payload.get("source") or "",
        "images_dir": str(images_dir.resolve()),
        "entries": rendered_entries,
    }
    report_path = render_root / "render_report.json"
    write_json(report_path, report)
    return report


def main() -> int:
    args = parse_args()
    payload = read_json(args.creative_payload)
    style_rules = load_style_rules(args.style_rules_json)
    font_paths = font_path_candidates(args.font_path, args.fallback_font_path)
    report = render_payload(payload, Path(args.output_dir).expanduser(), font_paths, style_rules)
    print(Path(report["images_dir"]).resolve())
    print((Path(args.output_dir).expanduser().resolve() / "render_report.json").resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
