#!/usr/bin/env python3
"""
Run the chat-native creative pipeline end-to-end without Figma.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import List, Optional

import creative_background_generator as bg
import creative_banner_renderer as renderer
import rendered_creatives_to_google_ads_manifest as manifest_builder


DEFAULT_OUTPUT_DIR = "agent_reports/chat_creative_pipeline"
DEFAULT_GOOGLE_ADS_PYTHON = "../../google-ads-stable-env/bin/python"
DEFAULT_GOOGLE_ADS_YAML = "../../google-ads.yaml"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate background art, render final banners, and build a Google Ads manifest."
    )
    source_group = parser.add_mutually_exclusive_group(required=True)
    source_group.add_argument("--csv", help="Local creative brief CSV.")
    source_group.add_argument("--sheet-url", help="Google Sheets URL for the brief.")
    source_group.add_argument("--sheet-id", help="Google Sheets id for the brief.")
    parser.add_argument("--gid", help="Google Sheets gid when using --sheet-id.")
    parser.add_argument(
        "--output-dir",
        default=DEFAULT_OUTPUT_DIR,
        help="Directory for background images, rendered banners, payloads, and manifests.",
    )
    parser.add_argument(
        "--style-rules-json",
        default="creative_style_rules_ym_ads.json",
        help="Optional style rules JSON derived from reference creatives.",
    )
    parser.add_argument(
        "--creative-id",
        action="append",
        dest="creative_ids",
        help="Restrict generation to one or more creative_id values.",
    )
    parser.add_argument(
        "--backend",
        default=bg.DEFAULT_BACKEND,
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
        default=bg.DEFAULT_FALLBACK_BACKENDS,
        help="Comma-separated fallback backends tried after --backend fails.",
    )
    parser.add_argument(
        "--parallel-backends",
        default=bg.DEFAULT_PARALLEL_BACKENDS,
        help="Comma-separated backends to attempt concurrently before the remaining fallback chain.",
    )
    parser.add_argument(
        "--creative-tracks",
        default=bg.DEFAULT_CREATIVE_TRACKS,
        help="Comma-separated creative tracks to generate. Supported: people, icon.",
    )
    parser.add_argument(
        "--brief-workers",
        type=int,
        default=2,
        help="Number of brief/track jobs to generate concurrently.",
    )
    parser.add_argument("--gemini-api-key", help="Gemini API key. Falls back to GEMINI_API_KEY.")
    parser.add_argument(
        "--gemini-model",
        default=bg.DEFAULT_GEMINI_MODEL,
        help="Gemini image-capable model name.",
    )
    parser.add_argument("--api-key", help="OpenAI API key. Falls back to OPENAI_API_KEY.")
    parser.add_argument(
        "--chatgpt-automation-script",
        default=bg.DEFAULT_CHATGPT_AUTOMATION_SCRIPT,
        help="Node script that controls the real logged-in ChatGPT Chrome tab and saves generated images.",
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
    parser.add_argument("--firefly-access-token", help="Adobe Firefly access token.")
    parser.add_argument("--firefly-client-id", help="Adobe Firefly client id.")
    parser.add_argument("--firefly-client-secret", help="Adobe Firefly client secret.")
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
        default=bg.DEFAULT_RESPONSE_MODEL,
        help="Mainline model used with the OpenAI Responses image_generation tool.",
    )
    parser.add_argument(
        "--quality",
        default=bg.DEFAULT_QUALITY,
        choices=["low", "medium", "high", "auto"],
        help="Image generation quality for the OpenAI backend.",
    )
    parser.add_argument(
        "--background",
        default=bg.DEFAULT_BACKGROUND,
        choices=["opaque", "transparent", "auto"],
        help="Image background mode for the OpenAI backend.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Skip background image generation and only emit payload structure.",
    )
    parser.add_argument(
        "--reference-dir",
        help="Directory of reference ad images captured from Figma, Meta Ad Library, Google Transparency Center, etc.",
    )
    parser.add_argument(
        "--reference-plan-json",
        help="Optional reference plan JSON created by creative_reference_plan.py.",
    )
    parser.add_argument("--style-reference-image", help="Explicit style reference image path.")
    parser.add_argument("--structure-reference-image", help="Explicit structure reference image path.")
    parser.add_argument(
        "--local-python",
        default=bg.DEFAULT_LOCAL_PYTHON,
        help="Python interpreter for the local MLX runtime.",
    )
    parser.add_argument(
        "--local-model",
        default="schnell",
        choices=["schnell", "dev", "sdxl", "sd"],
        help="Local image model variant.",
    )
    parser.add_argument(
        "--local-steps",
        type=int,
        default=2,
        help="Sampling steps for the local backend.",
    )
    parser.add_argument(
        "--local-max-edge",
        type=int,
        default=1024,
        help="Scale local background output so the longest edge does not exceed this value.",
    )
    parser.add_argument(
        "--local-no-quantize",
        action="store_true",
        help="Disable quantization for the local backend.",
    )
    parser.add_argument(
        "--comfyui-url",
        default=bg.DEFAULT_COMFYUI_URL,
        help="Base URL for the local ComfyUI API server.",
    )
    parser.add_argument(
        "--comfyui-workflow-json",
        help="API workflow JSON exported from ComfyUI.",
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
    parser.add_argument(
        "--font-path",
        default=renderer.DEFAULT_FONT_PATH,
        help="Primary font path for rendered banners.",
    )
    parser.add_argument(
        "--fallback-font-path",
        default=renderer.DEFAULT_FALLBACK_FONT_PATH,
        help="Fallback font path for rendered banners.",
    )
    parser.add_argument(
        "--customer-id",
        help="Google Ads customer ID. Used only when --google-ads-mode is validate or apply.",
    )
    parser.add_argument(
        "--google-ads-yaml",
        default=DEFAULT_GOOGLE_ADS_YAML,
        help="Path to google-ads.yaml for Google Ads sync.",
    )
    parser.add_argument(
        "--google-ads-python",
        default=DEFAULT_GOOGLE_ADS_PYTHON,
        help="Python interpreter used to run google_ads_creative_sync.py.",
    )
    parser.add_argument(
        "--google-ads-mode",
        default="skip",
        choices=["skip", "validate", "apply"],
        help="Google Ads behavior. Default skip keeps uploads on hold until explicitly enabled.",
    )
    parser.add_argument(
        "--apply-google-ads",
        action="store_true",
        help="Deprecated alias for --google-ads-mode apply.",
    )
    parser.add_argument(
        "--force-google-ads",
        action="store_true",
        help="Pass --force to google_ads_creative_sync.py.",
    )
    parser.add_argument(
        "--reuse-background-root",
        help="Optional directory that already contains <creative_id>/<variant>.png background files.",
    )
    parser.add_argument(
        "--enqueue-figma",
        action="store_true",
        help="Queue the generated figma_payload.json into the local Figma bridge.",
    )
    parser.add_argument(
        "--figma-project",
        default="creative_pipeline_project.json",
        help="Project config JSON used by figma_bridge.py.",
    )
    parser.add_argument(
        "--figma-output-page-name",
        help="Override the Figma output page name used when queueing the payload.",
    )
    return parser.parse_args()


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def build_bg_namespace(args: argparse.Namespace) -> SimpleNamespace:
    return SimpleNamespace(
        csv=args.csv,
        sheet_url=args.sheet_url,
        sheet_id=args.sheet_id,
        gid=args.gid,
        creative_ids=args.creative_ids,
        output_dir=args.output_dir,
        style_rules_json=args.style_rules_json,
        backend=args.backend,
        fallback_backends=args.fallback_backends,
        parallel_backends=args.parallel_backends,
        creative_tracks=args.creative_tracks,
        brief_workers=args.brief_workers,
        gemini_api_key=args.gemini_api_key,
        gemini_model=args.gemini_model,
        api_key=args.api_key,
        chatgpt_automation_script=args.chatgpt_automation_script,
        chatgpt_timeout_seconds=args.chatgpt_timeout_seconds,
        chatgpt_poll_seconds=args.chatgpt_poll_seconds,
        chatgpt_no_reset_chat=args.chatgpt_no_reset_chat,
        firefly_access_token=args.firefly_access_token,
        firefly_client_id=args.firefly_client_id,
        firefly_client_secret=args.firefly_client_secret,
        firefly_style_strength=args.firefly_style_strength,
        firefly_structure_strength=args.firefly_structure_strength,
        response_model=args.response_model,
        quality=args.quality,
        background=args.background,
        dry_run=args.dry_run,
        reference_dir=args.reference_dir,
        reference_plan_json=args.reference_plan_json,
        style_reference_image=args.style_reference_image,
        structure_reference_image=args.structure_reference_image,
        local_python=args.local_python,
        local_model=args.local_model,
        local_steps=args.local_steps,
        local_max_edge=args.local_max_edge,
        local_no_quantize=args.local_no_quantize,
        comfyui_url=args.comfyui_url,
        comfyui_workflow_json=args.comfyui_workflow_json,
        comfyui_timeout_seconds=args.comfyui_timeout_seconds,
        comfyui_poll_seconds=args.comfyui_poll_seconds,
    )


def run_background_generation(args: argparse.Namespace, output_dir: Path) -> dict:
    bg_args = build_bg_namespace(args)
    context = bg.load_manifest(bg_args)
    style_rules = bg.load_style_rules(args.style_rules_json)
    bg.CURRENT_STYLE_RULES = style_rules
    briefs = bg.filter_briefs(bg_args, bg.load_briefs(context))
    briefs = bg.expand_briefs_for_tracks(briefs, bg.parse_creative_tracks(args.creative_tracks))
    if not briefs:
        raise ValueError("No creative briefs matched the current filters.")

    openai_api_key = bg.get_api_key(bg_args)
    gemini_api_key = bg.get_gemini_api_key(bg_args)
    generated_results, warnings = bg.generate_results_for_briefs(
        bg_args,
        output_dir,
        briefs,
        openai_api_key,
        gemini_api_key,
    )

    prompt_preview = bg.build_prompt_preview(briefs, generated_results)
    creative_payload = bg.build_creative_payload(context.source_label, briefs, generated_results)
    prompt_preview_path = output_dir / "prompt_preview.json"
    creative_payload_path = output_dir / "creative_payload.json"
    figma_payload_path = output_dir / "figma_payload.json"
    bg.write_json(prompt_preview_path, prompt_preview)
    bg.write_json(creative_payload_path, creative_payload)
    bg.write_json(figma_payload_path, creative_payload)
    if args.reuse_background_root:
        hydrate_existing_backgrounds(Path(args.reuse_background_root).expanduser().resolve(), creative_payload)
    return {
        "context": context.source_label,
        "warnings": warnings,
        "prompt_preview_path": str(prompt_preview_path.resolve()),
        "creative_payload_path": str(creative_payload_path.resolve()),
    }


def hydrate_existing_backgrounds(source_root: Path, creative_payload: dict) -> None:
    for entry in creative_payload.get("entries", []):
        creative_id = entry["creative_id"]
        for frame in entry.get("frames", []):
            target_path = Path((frame.get("background_image") or {}).get("path") or "")
            if not target_path:
                continue
            target_path = target_path.expanduser().resolve()
            if target_path.exists():
                continue
            candidate = source_root / creative_id / f"{frame['variant']}.png"
            if not candidate.exists():
                continue
            target_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(candidate, target_path)


def run_render_step(args: argparse.Namespace, output_dir: Path, creative_payload_path: Path) -> dict:
    payload = json.loads(creative_payload_path.read_text(encoding="utf-8"))
    font_paths = renderer.font_path_candidates(args.font_path, args.fallback_font_path)
    style_rules = renderer.load_style_rules(args.style_rules_json)
    return renderer.render_payload(payload, output_dir / "rendered_banners", font_paths, style_rules)


def run_manifest_step(output_dir: Path, creative_payload_path: Path, renders_dir: Path) -> Path:
    payload = json.loads(creative_payload_path.read_text(encoding="utf-8"))
    rows = manifest_builder.build_rows(payload, renders_dir)
    return manifest_builder.write_rows(output_dir / "google_ads_creative_manifest.csv", rows)


def resolved_google_ads_mode(args: argparse.Namespace) -> str:
    if args.apply_google_ads:
        return "apply"
    return args.google_ads_mode


def run_google_ads_sync(args: argparse.Namespace, manifest_csv: Path) -> dict:
    mode = resolved_google_ads_mode(args)
    if mode == "skip":
        return {
            "command": None,
            "mode": "skip",
            "reason": "held_by_default",
        }
    if not args.customer_id:
        raise ValueError("--customer-id is required when --google-ads-mode is validate or apply.")
    sync_script = (Path(__file__).resolve().parent / "google_ads_creative_sync.py").resolve()
    command = [
        str(Path(args.google_ads_python).expanduser()),
        str(sync_script),
        "--csv",
        str(manifest_csv),
        "--customer-id",
        args.customer_id,
        "--google-ads-yaml",
        str(Path(args.google_ads_yaml).expanduser()),
    ]
    if mode == "apply":
        command.append("--apply")
    if args.force_google_ads:
        command.append("--force")

    process = subprocess.run(command, text=True, capture_output=True, check=False)
    if process.returncode != 0:
        raise RuntimeError(
            "Google Ads sync failed.\n"
            f"stdout:\n{process.stdout}\n"
            f"stderr:\n{process.stderr}"
        )
    return {
        "command": command,
        "mode": "apply" if mode == "apply" else "validate_only",
        "stdout": process.stdout.strip(),
        "stderr": process.stderr.strip(),
    }


def enqueue_figma_payload(args: argparse.Namespace, creative_payload_path: Path) -> dict:
    bridge_script = (Path(__file__).resolve().parent / "figma_bridge.py").resolve()
    command = [
        sys.executable,
        str(bridge_script),
        "enqueue-payload",
        "--payload",
        str(creative_payload_path),
        "--project",
        args.figma_project,
    ]
    if args.figma_output_page_name:
        command.extend(["--output-page-name", args.figma_output_page_name])

    process = subprocess.run(command, text=True, capture_output=True, check=False)
    if process.returncode != 0:
        raise RuntimeError(
            "Figma queue enqueue failed.\n"
            f"stdout:\n{process.stdout}\n"
            f"stderr:\n{process.stderr}"
        )
    return {
        "command": command,
        "task_id": process.stdout.strip(),
    }


def main() -> int:
    args = parse_args()
    output_dir = Path(args.output_dir).expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    bg_result = run_background_generation(args, output_dir)
    creative_payload_path = Path(bg_result["creative_payload_path"])
    render_report = run_render_step(args, output_dir, creative_payload_path)
    renders_dir = Path(render_report["images_dir"])
    manifest_csv = run_manifest_step(output_dir, creative_payload_path, renders_dir)

    google_ads_result: Optional[dict] = None
    if args.customer_id or resolved_google_ads_mode(args) != "skip":
        google_ads_result = run_google_ads_sync(args, manifest_csv)

    figma_result: Optional[dict] = None
    if args.enqueue_figma:
        figma_result = enqueue_figma_payload(args, creative_payload_path)

    report = {
        "version": 1,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "background_generation": bg_result,
        "render_report_path": str((output_dir / "rendered_banners" / "render_report.json").resolve()),
        "rendered_images_dir": str(renders_dir.resolve()),
        "manifest_csv": str(manifest_csv.resolve()),
        "figma": figma_result,
        "google_ads": google_ads_result,
    }
    report_path = output_dir / "pipeline_report.json"
    write_json(report_path, report)

    print(f"creative_payload: {creative_payload_path}")
    print(f"rendered_images_dir: {renders_dir}")
    print(f"manifest_csv: {manifest_csv}")
    if figma_result:
        print(f"figma_task_id: {figma_result['task_id']}")
    print(f"pipeline_report: {report_path.resolve()}")
    if google_ads_result:
        print(f"google_ads_mode: {google_ads_result['mode']}")
    for warning in bg_result["warnings"]:
        print(f"warning: {warning}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
