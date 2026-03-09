#!/usr/bin/env python3
"""
Local bridge between terminal-driven creative generation and an always-open Figma plugin.
"""

from __future__ import annotations

import argparse
import base64
import json
import threading
import uuid
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Dict, Iterable, Optional, Tuple
from urllib.parse import urlparse


ROOT = Path(__file__).resolve().parent
BRIDGE_ROOT = ROOT / "agent_reports" / "figma_bridge"
TASKS_ROOT = BRIDGE_ROOT / "tasks"
EXPORTS_ROOT = BRIDGE_ROOT / "exports"
REFERENCE_ROOT = BRIDGE_ROOT / "reference_captures"
STORE_LOCK = threading.Lock()
STATUS_DIRS = ("pending", "processing", "completed", "failed")


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def ensure_store() -> None:
    for name in STATUS_DIRS:
        (TASKS_ROOT / name).mkdir(parents=True, exist_ok=True)
    EXPORTS_ROOT.mkdir(parents=True, exist_ok=True)
    REFERENCE_ROOT.mkdir(parents=True, exist_ok=True)


def task_dir(status: str) -> Path:
    return TASKS_ROOT / status


def task_path(status: str, task_id: str) -> Path:
    return task_dir(status) / f"{task_id}.json"


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def list_task_files(status: str) -> Iterable[Path]:
    return sorted(task_dir(status).glob("*.json"), key=lambda path: path.stat().st_mtime)


def locate_task(task_id: str) -> Tuple[Optional[str], Optional[Path], Optional[dict]]:
    for status in STATUS_DIRS:
        path = task_path(status, task_id)
        if path.exists():
            return status, path, read_json(path)
    return None, None, None


def generate_task_id(prefix: str) -> str:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return f"{prefix}_{stamp}_{uuid.uuid4().hex[:8]}"


def load_project(project_path: Path) -> dict:
    return read_json(project_path)


def enqueue_task(payload: dict) -> dict:
    ensure_store()
    with STORE_LOCK:
        write_json(task_path("pending", payload["task_id"]), payload)
    return payload


def lease_next_task() -> Optional[dict]:
    ensure_store()
    with STORE_LOCK:
        for pending_path in list_task_files("pending"):
            leased_path = task_path("processing", pending_path.stem)
            pending_path.rename(leased_path)
            task = read_json(leased_path)
            task["status"] = "processing"
            task["started_at"] = now_iso()
            write_json(leased_path, task)
            return task
    return None


def save_export(task_id: str, filename: str, base64_data: str) -> Path:
    with STORE_LOCK:
        _, path, task = locate_task(task_id)
        if not path or not task:
            raise FileNotFoundError(f"Task not found: {task_id}")
        export_dir = EXPORTS_ROOT / task_id
        export_dir.mkdir(parents=True, exist_ok=True)
        export_path = export_dir / filename
        export_path.write_bytes(base64.b64decode(base64_data))
        exports = task.setdefault("exports", [])
        resolved = str(export_path.resolve())
        if resolved not in exports:
            exports.append(resolved)
        write_json(path, task)
        return export_path


def mark_task_complete(task_id: str) -> dict:
    with STORE_LOCK:
        status, path, task = locate_task(task_id)
        if status != "processing" or not path or not task:
            raise FileNotFoundError(f"Processing task not found: {task_id}")
        task["status"] = "completed"
        task["completed_at"] = now_iso()
        target = task_path("completed", task_id)
        write_json(path, task)
        path.rename(target)
        return task


def mark_task_failed(task_id: str, error: str) -> dict:
    with STORE_LOCK:
        status, path, task = locate_task(task_id)
        if status not in {"processing", "pending"} or not path or not task:
            raise FileNotFoundError(f"Task not found for failure: {task_id}")
        task["status"] = "failed"
        task["failed_at"] = now_iso()
        task["error"] = error
        target = task_path("failed", task_id)
        write_json(path, task)
        path.rename(target)
        return task


def build_bootstrap_task(project: dict, replace_existing: bool) -> dict:
    landscape = project["google_ads_image_specs"]["landscape"]
    square = project["google_ads_image_specs"]["square"]
    return {
        "task_id": generate_task_id("bootstrap"),
        "type": "bootstrap_templates",
        "status": "pending",
        "created_at": now_iso(),
        "project_name": project.get("project_name") or "",
        "template_page_name": project["template_page_name"],
        "landscape_template_name": landscape["template_name"],
        "square_template_name": square["template_name"],
        "background_target_name": project["background_target_name"],
        "replace_existing": replace_existing,
    }


def build_payload_task(project: dict, payload: dict, export_frames: bool, output_page_name: Optional[str]) -> dict:
    hydrated_payload = json.loads(json.dumps(payload))
    for entry in hydrated_payload.get("entries", []):
        for frame in entry.get("frames", []):
            background = frame.get("background_image") or {}
            if background.get("base64"):
                continue
            image_path = background.get("path")
            if not image_path:
                continue
            image_bytes = Path(image_path).read_bytes()
            background["base64"] = base64.b64encode(image_bytes).decode("ascii")

    return {
        "task_id": generate_task_id("payload"),
        "type": "apply_payload",
        "status": "pending",
        "created_at": now_iso(),
        "project_name": project.get("project_name") or "",
        "template_page_name": project["template_page_name"],
        "output_page_name": output_page_name or project["generated_output_page_name"],
        "export_frames": export_frames,
        "payload": hydrated_payload,
    }


def save_reference_capture(payload: dict) -> dict:
    ensure_store()
    capture_id = payload.get("capture_id") or generate_task_id("reference")
    capture_dir = REFERENCE_ROOT / capture_id
    capture_dir.mkdir(parents=True, exist_ok=True)
    normalized_nodes = []
    for index, node in enumerate(payload.get("nodes") or [], start=1):
        filename = node.get("filename") or f"reference_{index}.png"
        image_path = capture_dir / filename
        image_b64 = node.get("image_base64")
        if image_b64:
            image_path.write_bytes(base64.b64decode(image_b64))
        normalized_node = dict(node)
        normalized_node["saved_path"] = str(image_path.resolve()) if image_b64 else None
        normalized_node.pop("image_base64", None)
        normalized_nodes.append(normalized_node)

    metadata = {
        "capture_id": capture_id,
        "created_at": now_iso(),
        "page_name": payload.get("page_name") or "",
        "file_name": payload.get("file_name") or "",
        "selection_count": len(normalized_nodes),
        "nodes": normalized_nodes,
    }
    write_json(capture_dir / "metadata.json", metadata)
    return metadata


class BridgeHandler(BaseHTTPRequestHandler):
    server_version = "FigmaBridge/0.1"

    def end_headers(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET,POST,OPTIONS")
        super().end_headers()

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(HTTPStatus.NO_CONTENT)
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path == "/health":
            self.respond_json(HTTPStatus.OK, {"ok": True, "timestamp": now_iso()})
            return
        if parsed.path == "/next-task":
            task = lease_next_task()
            if task is None:
                self.send_response(HTTPStatus.NO_CONTENT)
                self.end_headers()
                return
            self.respond_json(HTTPStatus.OK, task)
            return
        if parsed.path.startswith("/tasks/"):
            task_id = parsed.path.split("/")[2]
            status, _, task = locate_task(task_id)
            if not status or not task:
                self.respond_json(HTTPStatus.NOT_FOUND, {"error": "task not found"})
                return
            self.respond_json(HTTPStatus.OK, task)
            return
        self.respond_json(HTTPStatus.NOT_FOUND, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        parts = parsed.path.strip("/").split("/")
        try:
            payload = self.read_json_body()
            if parts == ["enqueue"]:
                task = enqueue_task(payload)
                self.respond_json(HTTPStatus.CREATED, task)
                return
            if parts == ["reference-captures"]:
                metadata = save_reference_capture(payload)
                self.respond_json(HTTPStatus.CREATED, metadata)
                return
            if len(parts) == 3 and parts[0] == "tasks" and parts[2] == "exports":
                export_path = save_export(parts[1], payload["filename"], payload["base64"])
                self.respond_json(HTTPStatus.CREATED, {"path": str(export_path.resolve())})
                return
            if len(parts) == 3 and parts[0] == "tasks" and parts[2] == "completed":
                task = mark_task_complete(parts[1])
                self.respond_json(HTTPStatus.OK, task)
                return
            if len(parts) == 3 and parts[0] == "tasks" and parts[2] == "failed":
                task = mark_task_failed(parts[1], payload.get("error") or "unknown error")
                self.respond_json(HTTPStatus.OK, task)
                return
        except FileNotFoundError as error:
            self.respond_json(HTTPStatus.NOT_FOUND, {"error": str(error)})
            return
        except Exception as error:  # noqa: BLE001
            self.respond_json(HTTPStatus.BAD_REQUEST, {"error": str(error)})
            return
        self.respond_json(HTTPStatus.NOT_FOUND, {"error": "not found"})

    def log_message(self, format: str, *args) -> None:  # noqa: A003
        return

    def read_json_body(self) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length else b"{}"
        return json.loads(raw.decode("utf-8"))

    def respond_json(self, status: HTTPStatus, payload: dict) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


def serve(host: str, port: int) -> int:
    ensure_store()
    server = ThreadingHTTPServer((host, port), BridgeHandler)
    print(f"figma bridge listening on http://{host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run or manage the local Figma bridge queue.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    serve_parser = subparsers.add_parser("serve", help="Run the local bridge server.")
    serve_parser.add_argument("--host", default="127.0.0.1")
    serve_parser.add_argument("--port", type=int, default=8765)

    bootstrap_parser = subparsers.add_parser("enqueue-bootstrap", help="Queue a template bootstrap task.")
    bootstrap_parser.add_argument(
        "--project",
        default="creative_pipeline_project.json",
        help="Project config JSON.",
    )
    bootstrap_parser.add_argument(
        "--replace-existing",
        action="store_true",
        default=True,
        help="Replace existing templates with the same names.",
    )

    payload_parser = subparsers.add_parser("enqueue-payload", help="Queue a Figma payload application task.")
    payload_parser.add_argument("--payload", required=True, help="Path to figma_payload.json.")
    payload_parser.add_argument(
        "--project",
        default="creative_pipeline_project.json",
        help="Project config JSON.",
    )
    payload_parser.add_argument(
        "--output-page-name",
        help="Override the output page name.",
    )
    payload_parser.add_argument(
        "--no-export",
        action="store_true",
        help="Do not export PNG files after applying payload.",
    )

    status_parser = subparsers.add_parser("status", help="Inspect a task.")
    status_parser.add_argument("--task-id", help="Specific task id. Defaults to the latest task across all statuses.")

    return parser.parse_args()


def latest_task() -> Optional[dict]:
    newest: Optional[Tuple[float, Path]] = None
    for status in STATUS_DIRS:
        for path in task_dir(status).glob("*.json"):
            stamp = path.stat().st_mtime
            if newest is None or stamp > newest[0]:
                newest = (stamp, path)
    if newest is None:
        return None
    return read_json(newest[1])


def task_by_id(task_id: str) -> Optional[dict]:
    _, _, task = locate_task(task_id)
    return task


def main() -> int:
    args = parse_args()
    if args.command == "serve":
        return serve(args.host, args.port)

    if args.command == "enqueue-bootstrap":
        project = load_project((ROOT / args.project).resolve())
        task = enqueue_task(build_bootstrap_task(project, replace_existing=args.replace_existing))
        print(task["task_id"])
        return 0

    if args.command == "enqueue-payload":
        project = load_project((ROOT / args.project).resolve())
        payload_path = (ROOT / args.payload).resolve() if not Path(args.payload).is_absolute() else Path(args.payload)
        payload = read_json(payload_path)
        task = enqueue_task(
            build_payload_task(
                project,
                payload,
                export_frames=not args.no_export,
                output_page_name=args.output_page_name,
            )
        )
        print(task["task_id"])
        return 0

    if args.command == "status":
        task = task_by_id(args.task_id) if args.task_id else latest_task()
        if task is None:
            raise SystemExit("No task found.")
        print(json.dumps(task, ensure_ascii=False, indent=2))
        return 0

    raise SystemExit(f"Unsupported command: {args.command}")


if __name__ == "__main__":
    raise SystemExit(main())
