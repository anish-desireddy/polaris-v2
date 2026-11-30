#!/usr/bin/env python3
"""Bridge between the Django platform and the team's existing scraper.

This script is intentionally standalone (it does not import Django). It adds the
existing scraper project to ``sys.path``, starts one scan with its own
``ScanManager``, and writes progress to a JSON status file that the Django
process monitors. The scraper's source code is not modified.

Run manually (normally the Django app does this for you):

    python scraping/bridge.py --scraper-path ~/WebCrawlerNew \
        --url https://www.cs.odu.edu/ --status-file var/scraper/run.status.json
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

STOP_REQUESTED = {"value": False}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def write_status(path: Path, payload: dict) -> None:
    """Atomically replace the status file so readers never see partial JSON."""
    data = {"updated_at": now_iso(), **payload}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(temporary, path)
    except OSError as exc:
        print(f"Could not write status file: {exc}", file=sys.stderr)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the existing scraper once.")
    parser.add_argument("--scraper-path", required=True)
    parser.add_argument("--url", required=True)
    parser.add_argument("--status-file", required=True)
    parser.add_argument("--max-pages", type=int, default=40)
    parser.add_argument("--max-runtime", type=int, default=1800)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    scraper_path = Path(args.scraper_path).expanduser().resolve()
    status_path = Path(args.status_file).expanduser().resolve()
    base_payload = {
        "status": "running",
        "stage": "starting",
        "progress": 1,
        "message": "Starting the existing scraper",
        "pages": 0,
        "professors": 0,
        "laboratories": 0,
        "openings": 0,
        "ai_status": "",
        "result_path": "",
        "output_dir": "",
        "error": "",
        "scan_id": "",
    }

    def handle_signal(signum, frame):
        STOP_REQUESTED["value"] = True
        write_status(
            status_path,
            {**base_payload, "status": "failed", "error": f"Stopped by signal {signum}."},
        )
        # The scraper runs in a worker thread inside this process. Force the
        # bridge to exit so a non-daemon scraper thread cannot keep it alive.
        os._exit(3)

    signal.signal(signal.SIGTERM, handle_signal)
    signal.signal(signal.SIGINT, handle_signal)

    if not (scraper_path / "app" / "backend" / "scan_manager.py").exists():
        write_status(
            status_path,
            {
                **base_payload,
                "status": "failed",
                "error": (
                    f"The scraper was not found at {scraper_path}. Set SCRAPER_PATH in .env."
                ),
            },
        )
        return 1

    # The scraper resolves config.yaml and output paths relative to its project
    # root, so run from there rather than from the Django project.
    os.chdir(scraper_path)
    sys.path.insert(0, str(scraper_path))

    try:
        from app.backend.scan_manager import ScanManager
        from app.config import load_config
    except Exception:
        write_status(
            status_path,
            {
                **base_payload,
                "status": "failed",
                "error": (
                    "Could not import the existing scraper with "
                    f"{sys.executable}. Install WebCrawlerNew/requirements.txt in that "
                    "interpreter and verify SCRAPER_PYTHON.\n"
                    + traceback.format_exc()[-1500:]
                ),
            },
        )
        return 1

    try:
        config = load_config()
        manager = ScanManager(config)
    except Exception:
        write_status(
            status_path,
            {
                **base_payload,
                "status": "failed",
                "error": "Could not initialize the scraper:\n" + traceback.format_exc()[-1500:],
            },
        )
        return 1

    write_status(
        status_path,
        {**base_payload, "stage": "initializing", "progress": 2, "message": "Launching scan"},
    )

    try:
        started = manager.start_scan(
            args.url, {"max_pages": max(1, min(int(args.max_pages), 500))}
        )
    except Exception:
        write_status(
            status_path,
            {
                **base_payload,
                "status": "failed",
                "error": "The scraper could not start:\n" + traceback.format_exc()[-1500:],
            },
        )
        return 1

    scan_id = str(started.get("id") or "")
    deadline = time.time() + max(120, int(args.max_runtime)) + 240
    last_error = ""

    while True:
        if STOP_REQUESTED["value"]:
            return 3
        try:
            status = manager.get_status(scan_id)
            record = manager.store.get_scan(scan_id) or {}
        except Exception:
            write_status(
                status_path,
                {
                    **base_payload,
                    "status": "failed",
                    "scan_id": scan_id,
                    "error": "Lost contact with the scraper:\n" + traceback.format_exc()[-1200:],
                },
            )
            return 1

        counters = status.get("counters") or {}
        ai = status.get("ai") or {}
        result_path = record.get("json_path") or ""
        payload = {
            **base_payload,
            "scan_id": scan_id,
            "stage": status.get("stage") or "",
            "progress": int(status.get("progress") or 0),
            "message": status.get("message") or "",
            "pages": int(counters.get("pages") or 0),
            "professors": int(counters.get("professors") or 0),
            "publications": int(counters.get("publications") or 0),
            "analyzed": int(counters.get("analyzed") or 0),
            "ai_status": ai.get("status") or "",
            "ai_message": ai.get("message") or "",
            "result_path": result_path,
            "output_dir": record.get("output_dir") or "",
            "error": status.get("error") or "",
        }
        run_status = status.get("status")
        if run_status in {"completed", "completed_with_errors", "failed"}:
            ok = (
                run_status != "failed"
                and bool(result_path)
                and Path(result_path).exists()
            )
            payload["status"] = "completed" if ok else "failed"
            if not ok and not payload["error"]:
                payload["error"] = (
                    "The scraper finished but did not produce research_results.json. "
                    "See the scraper's own logs."
                )
            payload["progress"] = 100
            write_status(status_path, payload)
            return 0 if ok else 1

        write_status(status_path, payload)
        last_error = payload.get("error") or last_error
        if time.time() > deadline:
            payload["status"] = "failed"
            payload["error"] = (
                "The scraper exceeded the configured maximum runtime and was stopped."
            )
            write_status(status_path, payload)
            # Terminate the bridge and its in-process scan worker. The Django
            # monitor will also enforce its own deadline and kill the process.
            os._exit(2)
        time.sleep(2)


if __name__ == "__main__":
    sys.exit(main())
