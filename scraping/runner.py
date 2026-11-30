"""Launch, monitor, and reconcile runs of the existing scraper.

Only one scraper process may run at a time. The guard is both a database check
and an OS-level lock file, so a second Django process (for example a scheduler
command) cannot start an overlapping crawl.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
import traceback
from datetime import timedelta
from pathlib import Path
from typing import Any

from django.conf import settings
from django.db import close_old_connections
from django.utils import timezone

from research.ai import ollama_status

from .ingest import IngestError, ingest_result
from .models import ScraperRun, ScraperSource

logger = logging.getLogger("scraping.runner")

BRIDGE_PATH = Path(__file__).resolve().parent / "bridge.py"
LOCK_PATH = Path(settings.SCRAPER_VAR_DIR) / "scraper.lock"
_PYTHON_CACHE: dict[str, tuple[float, str]] = {}


class ScraperBusy(RuntimeError):
    """Another scraper run is already active."""


class ScraperConfigError(RuntimeError):
    """The scraper path or interpreter is not usable."""


def status_path_for(run_id: int) -> Path:
    return Path(settings.SCRAPER_VAR_DIR) / f"run_{run_id}.status.json"


def log_path_for(run_id: int) -> Path:
    return Path(settings.SCRAPER_VAR_DIR) / f"run_{run_id}.log"


def _pid_alive(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, ValueError):
        return False


def detect_scraper_python(scraper_path: str) -> str:
    """Find an interpreter that can import the scraper and its dependencies."""
    if not scraper_path:
        return ""
    cached = _PYTHON_CACHE.get(scraper_path)
    if cached and time.time() - cached[0] < 300:
        return cached[1]

    candidates: list[str] = []
    if settings.SCRAPER_PYTHON:
        candidates.append(settings.SCRAPER_PYTHON)
    candidates.append(sys.executable)
    for name in ("python3.14", "python3.13", "python3.12", "python3.11", "python3"):
        found = shutil.which(name)
        if found:
            candidates.append(found)
    candidates.append("/opt/anaconda3/bin/python3")

    checked: set[str] = set()
    probe = "import scrapy, yaml, tldextract, bs4, reportlab, fastapi"
    for candidate in candidates:
        if not candidate or candidate in checked:
            continue
        checked.add(candidate)
        if not Path(candidate).exists() and not shutil.which(candidate):
            continue
        try:
            result = subprocess.run(
                [candidate, "-c", probe],
                cwd=scraper_path,
                capture_output=True,
                timeout=25,
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        if result.returncode == 0:
            _PYTHON_CACHE[scraper_path] = (time.time(), candidate)
            return candidate

    _PYTHON_CACHE[scraper_path] = (time.time(), "")
    return ""


def latest_available_result(scraper_path: str) -> str:
    """Newest research_results.json already produced by the scraper."""
    if not scraper_path:
        return ""
    try:
        files = sorted(
            Path(scraper_path).glob("outputs/scan_*/research_results.json"),
            key=lambda item: item.stat().st_mtime,
            reverse=True,
        )
    except OSError:
        return ""
    return str(files[0]) if files else ""


def scraper_health() -> dict:
    path = settings.SCRAPER_PATH or ""
    exists = bool(path) and (
        Path(path) / "app" / "backend" / "scan_manager.py"
    ).exists()
    python = detect_scraper_python(path) if exists else ""
    ai = ollama_status(timeout=1.5)
    message = "Ready"
    if not path:
        message = "SCRAPER_PATH is not configured. Set it in .env."
    elif not exists:
        message = f"No scraper found at {path}."
    elif not python:
        message = (
            "No Python interpreter with the scraper dependencies was found. "
            "Install its requirements or set SCRAPER_PYTHON."
        )
    return {
        "scraper_path": path,
        "path_exists": exists,
        "python": python,
        "ready": bool(exists and python),
        "message": message,
        "ollama": ai,
        "email_mode": settings.EMAIL_DELIVERY_MODE,
        "latest_result": latest_available_result(path) if exists else "",
    }


def _read_status(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _acquire_lock() -> int:
    """Create the lock file and return the owning (Django) process id."""
    LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    owner_pid = os.getpid()
    for _ in range(2):
        try:
            handle = os.open(str(LOCK_PATH), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            with os.fdopen(handle, "w") as lock:
                lock.write(
                    json.dumps({"pid": owner_pid, "created": time.time(), "bridge_pid": None})
                )
            return owner_pid
        except FileExistsError:
            try:
                existing = json.loads(LOCK_PATH.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                existing = {}
            pid = int(existing.get("pid") or 0)
            if _pid_alive(pid):
                raise ScraperBusy(
                    "Another scraper process is already running. Wait for it to finish."
                )
            try:
                LOCK_PATH.unlink()
            except OSError:
                raise ScraperBusy("Could not clear a stale scraper lock.")
    raise ScraperBusy("Could not acquire the scraper lock.")


def _mark_lock_bridge(bridge_pid: int) -> None:
    """Record the scraper bridge id so a dead bridge can clear its own lock."""
    try:
        existing = json.loads(LOCK_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError):
        return
    if int(existing.get("pid") or 0) != os.getpid():
        return
    existing["bridge_pid"] = int(bridge_pid)
    try:
        LOCK_PATH.write_text(json.dumps(existing), encoding="utf-8")
    except OSError:
        pass


def _release_lock(pid: int | None = None, *, bridge_pid: int | None = None) -> None:
    """Remove the lock only when it still belongs to the caller.

    ``pid`` is the Django process that acquired the lock; ``bridge_pid`` is the
    scraper subprocess recorded after it starts. Without a match the lock is
    left alone, so a finishing run can never delete a newer run's lock.
    """
    try:
        if pid is not None or bridge_pid is not None:
            existing = json.loads(LOCK_PATH.read_text(encoding="utf-8"))
            if pid is not None and int(existing.get("pid") or 0) != int(pid):
                return
            if bridge_pid is not None and int(existing.get("bridge_pid") or 0) != int(
                bridge_pid
            ):
                return
        LOCK_PATH.unlink()
    except (OSError, ValueError, json.JSONDecodeError):
        pass


def _terminate(proc: subprocess.Popen) -> None:
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
    except OSError:
        try:
            proc.terminate()
        except OSError:
            return
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except OSError:
            try:
                proc.kill()
            except OSError:
                pass


def record_source_failure(
    source: ScraperSource,
    message: str,
    *,
    trigger: str = ScraperRun.Trigger.MANUAL,
) -> ScraperRun:
    """Persist a source failure that happened before a bridge process started."""
    now = timezone.now()
    run = ScraperRun.objects.create(
        source=source,
        status=ScraperRun.Status.FAILED,
        trigger=trigger,
        started_at=now,
        finished_at=now,
        stage="failed",
        progress=100,
        crawl_status=ScraperRun.CrawlStatus.FAILED,
        import_status=ScraperRun.ImportStatus.NOT_RUN,
        error_message=message[:6000],
    )
    ScraperSource.objects.filter(pk=source.pk).update(
        last_run_at=now,
        last_failure_at=now,
        last_error=message[:6000],
    )
    return run


def _apply_status(run: ScraperRun, payload: dict) -> None:
    fields: dict[str, Any] = {}
    mappings = {
        "pages_processed": "pages",
        "professors_found": "professors",
        "laboratories_found": "laboratories",
        "openings_found": "openings",
    }
    for model_field, key in mappings.items():
        try:
            value = int(payload.get(key) or 0)
        except (TypeError, ValueError):
            value = 0
        if value and getattr(run, model_field) != value:
            fields[model_field] = value
            setattr(run, model_field, value)
    for field, key, limit in (
        ("stage", "stage", 80),
        ("ai_status", "ai_status", 80),
        ("output_dir", "output_dir", 500),
        ("result_path", "result_path", 500),
    ):
        value = str(payload.get(key) or "")[:limit]
        if value and getattr(run, field) != value:
            setattr(run, field, value)
            fields[field] = value
    try:
        progress = max(0, min(100, int(payload.get("progress") or 0)))
    except (TypeError, ValueError):
        progress = 0
    if progress and run.progress != progress:
        run.progress = progress
        fields["progress"] = progress
    if fields:
        run.save(update_fields=list(fields.keys()))


def _monitor(run_id: int, proc: subprocess.Popen, lock_pid: int) -> None:
    close_old_connections()
    run = ScraperRun.objects.filter(pk=run_id).first()
    if run is None:
        _release_lock(lock_pid)
        return
    status_file = status_path_for(run_id)
    last_payload: dict = {}
    timed_out = False
    deadline = run.started_at + timedelta(
        seconds=settings.SCRAPER_MAX_RUNTIME_SECONDS + 300
    )
    try:
        while proc.poll() is None:
            payload = _read_status(status_file)
            if payload and payload != last_payload:
                last_payload = payload
                _apply_status(run, payload)
            if timezone.now() > deadline:
                timed_out = True
                _terminate(proc)
                break
            time.sleep(max(1, settings.SCRAPER_POLL_SECONDS))

        returncode = proc.wait(timeout=30)
        final = _read_status(status_file)
        if timed_out:
            raise RuntimeError(
                "The scraper run exceeded the configured maximum runtime and was stopped."
            )
        if returncode != 0 or final.get("status") == "failed":
            detail = final.get("error") or run.log_tail(30) or f"exit code {returncode}"
            raise RuntimeError(detail)

        result_path = final.get("result_path") or run.result_path
        if not result_path or not Path(result_path).exists():
            raise RuntimeError(
                "The scraper finished but no structured research_results.json was found."
            )

        _apply_status(run, final)
        run.refresh_from_db()
        run.result_path = result_path
        run.crawl_status = ScraperRun.CrawlStatus.COMPLETED
        run.import_status = ScraperRun.ImportStatus.RUNNING
        run.save(
            update_fields=[
                "result_path",
                "crawl_status",
                "import_status",
                "stats",
            ]
        )
        try:
            ingest_result(
                run, result_path, retrieved_at=timezone.now(), enrich_links=True
            )
        except Exception as exc:
            run.import_status = ScraperRun.ImportStatus.FAILED
            run.import_error = f"{type(exc).__name__}: {exc}"[:6000]
            run.save(update_fields=["import_status", "import_error"])
            raise

        run.status = ScraperRun.Status.COMPLETED
        run.progress = 100
        run.finished_at = timezone.now()
        run.import_status = ScraperRun.ImportStatus.COMPLETED
        run.import_error = ""
        run.error_message = ""
        run.save(
            update_fields=[
                "status",
                "progress",
                "finished_at",
                "import_status",
                "import_error",
                "error_message",
            ]
        )
        if run.source_id:
            ScraperSource.objects.filter(pk=run.source_id).update(
                last_run_at=run.started_at,
                last_success_at=run.finished_at,
                last_error="",
            )
        logger.info(
            "Scraper run %s completed: %s professors, %s labs, %s openings",
            run.pk,
            run.professors_found,
            run.laboratories_found,
            run.openings_found,
        )
    except Exception as exc:
        logger.exception("Scraper run %s failed", run_id)
        run.refresh_from_db()
        run.status = ScraperRun.Status.FAILED
        run.finished_at = timezone.now()
        run.error_message = f"{type(exc).__name__}: {exc}"[:6000]
        if run.crawl_status == ScraperRun.CrawlStatus.COMPLETED:
            run.import_status = ScraperRun.ImportStatus.FAILED
            if not run.import_error:
                run.import_error = run.error_message
        else:
            run.crawl_status = ScraperRun.CrawlStatus.FAILED
            run.import_status = ScraperRun.ImportStatus.NOT_RUN
        run.save(
            update_fields=[
                "status",
                "finished_at",
                "error_message",
                "crawl_status",
                "import_status",
                "import_error",
            ]
        )
        if run.source_id:
            ScraperSource.objects.filter(pk=run.source_id).update(
                last_run_at=run.started_at,
                last_failure_at=run.finished_at,
                last_error=run.error_message,
            )
    finally:
        _release_lock(lock_pid)
        close_old_connections()


def start_run(
    source: ScraperSource,
    user=None,
    trigger: str = ScraperRun.Trigger.MANUAL,
) -> ScraperRun:
    """Start one background scraper run. Never blocks the web request."""
    reconcile_runs()
    active = ScraperRun.objects.filter(
        status__in=[ScraperRun.Status.QUEUED, ScraperRun.Status.RUNNING]
    ).first()
    if active is not None:
        raise ScraperBusy(
            f"Scraper run #{active.pk} is still active. Wait for it to finish."
        )

    health = scraper_health()
    if not health["path_exists"]:
        raise ScraperConfigError(health["message"])
    if not health["python"]:
        raise ScraperConfigError(health["message"])

    lock_pid = _acquire_lock()
    try:
        run = ScraperRun.objects.create(
            source=source,
            status=ScraperRun.Status.RUNNING,
            trigger=trigger,
            triggered_by=user if getattr(user, "is_authenticated", False) else None,
            started_at=timezone.now(),
            stage="starting",
            progress=1,
            crawl_status=ScraperRun.CrawlStatus.RUNNING,
            import_status=ScraperRun.ImportStatus.NOT_RUN,
        )
        ScraperSource.objects.filter(pk=source.pk).update(last_run_at=run.started_at)
        log_path = log_path_for(run.pk)
        status_file = status_path_for(run.pk)
        for path in (log_path, status_file):
            try:
                path.unlink()
            except FileNotFoundError:
                pass
        run.log_path = str(log_path)
        run.save(update_fields=["log_path"])

        command = [
            health["python"],
            str(BRIDGE_PATH),
            "--scraper-path",
            health["scraper_path"],
            "--url",
            source.start_url,
            "--status-file",
            str(status_file),
            "--max-pages",
            str(settings.SCRAPER_MAX_PAGES),
            "--max-runtime",
            str(settings.SCRAPER_MAX_RUNTIME_SECONDS),
        ]
        environment = {**os.environ, "PYTHONUNBUFFERED": "1"}
        with log_path.open("ab") as log_handle:
            proc = subprocess.Popen(
                command,
                cwd=health["scraper_path"],
                stdout=log_handle,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                env=environment,
            )
        run.bridge_pid = proc.pid
        run.save(update_fields=["bridge_pid"])

        _mark_lock_bridge(proc.pid)
        thread = threading.Thread(
            target=_monitor,
            args=(run.pk, proc, lock_pid),
            name=f"scraper-monitor-{run.pk}",
            daemon=True,
        )
        thread.start()
        logger.info(
            "Started scraper run %s (pid %s) for %s", run.pk, proc.pid, source.start_url
        )
        return run
    except Exception:
        _release_lock(lock_pid)
        raise


def reconcile_runs() -> None:
    """Recover runs whose monitoring process disappeared (e.g. server restart)."""
    now = timezone.now()
    for run in ScraperRun.objects.filter(
        status__in=[ScraperRun.Status.QUEUED, ScraperRun.Status.RUNNING]
    ):
        if _pid_alive(run.bridge_pid):
            continue
        # Give a just-started monitor thread time to attach.
        if (now - run.started_at).total_seconds() < 90:
            continue
        payload = _read_status(status_path_for(run.pk))
        result_path = payload.get("result_path") or run.result_path
        try:
            if payload.get("status") == "completed" and result_path and Path(result_path).exists():
                run.crawl_status = ScraperRun.CrawlStatus.COMPLETED
                run.import_status = ScraperRun.ImportStatus.RUNNING
                run.result_path = result_path
                run.save(
                    update_fields=[
                        "crawl_status",
                        "import_status",
                        "result_path",
                    ]
                )
                ingest_result(run, result_path, enrich_links=True)
                run.status = ScraperRun.Status.COMPLETED
                run.progress = 100
                run.finished_at = now
                run.import_status = ScraperRun.ImportStatus.COMPLETED
                run.import_error = ""
                run.save(
                    update_fields=[
                        "status",
                        "progress",
                        "finished_at",
                        "import_status",
                        "import_error",
                    ]
                )
                if run.source_id:
                    ScraperSource.objects.filter(pk=run.source_id).update(
                        last_run_at=run.started_at,
                        last_success_at=now,
                        last_error="",
                    )
                continue
        except Exception as exc:
            logger.exception("Could not recover scraper run %s", run.pk)
            run.error_message = f"Recovery failed: {type(exc).__name__}: {exc}"
        run.status = ScraperRun.Status.FAILED
        run.finished_at = now
        if not run.error_message:
            run.error_message = (
                "The scraper process stopped before reporting completion "
                "(the web server may have restarted)."
            )
        if run.crawl_status == ScraperRun.CrawlStatus.COMPLETED:
            run.import_status = ScraperRun.ImportStatus.FAILED
            run.import_error = run.import_error or run.error_message
        else:
            run.crawl_status = ScraperRun.CrawlStatus.FAILED
            run.import_status = ScraperRun.ImportStatus.NOT_RUN
        run.save(
            update_fields=[
                "status",
                "finished_at",
                "error_message",
                "crawl_status",
                "import_status",
                "import_error",
            ]
        )
        if run.source_id:
            ScraperSource.objects.filter(pk=run.source_id).update(
                last_run_at=run.started_at,
                last_failure_at=now,
                last_error=run.error_message,
            )
        if run.bridge_pid:
            _release_lock(bridge_pid=run.bridge_pid)


def import_result_file(path: str | Path, source: ScraperSource | None = None, user=None) -> ScraperRun:
    """Load a prior structured scraper result without running the scraper."""
    resolved = Path(path).expanduser().resolve()
    if not resolved.exists():
        raise ScraperConfigError(f"Result file not found: {resolved}")
    if resolved.suffix.lower() != ".json":
        raise ScraperConfigError("Only the scraper's .json result file can be imported.")

    run = ScraperRun.objects.create(
        source=source,
        status=ScraperRun.Status.RUNNING,
        trigger=ScraperRun.Trigger.IMPORT,
        triggered_by=user if getattr(user, "is_authenticated", False) else None,
        started_at=timezone.now(),
        stage="importing",
        progress=50,
        result_path=str(resolved),
        crawl_status=ScraperRun.CrawlStatus.COMPLETED,
        import_status=ScraperRun.ImportStatus.RUNNING,
    )
    try:
        ingest_result(run, resolved, retrieved_at=timezone.now(), enrich_links=True)
        run.status = ScraperRun.Status.COMPLETED
        run.progress = 100
        run.finished_at = timezone.now()
        run.import_status = ScraperRun.ImportStatus.COMPLETED
        run.import_error = ""
        run.save(
            update_fields=[
                "status",
                "progress",
                "finished_at",
                "import_status",
                "import_error",
            ]
        )
        if source is not None:
            ScraperSource.objects.filter(pk=source.pk).update(
                last_run_at=timezone.now(),
                last_success_at=timezone.now(),
                last_error="",
            )
        return run
    except (IngestError, OSError, ValueError) as exc:
        run.status = ScraperRun.Status.FAILED
        run.finished_at = timezone.now()
        run.error_message = f"{type(exc).__name__}: {exc}"[:6000]
        run.import_status = ScraperRun.ImportStatus.FAILED
        run.import_error = run.error_message
        run.save(
            update_fields=[
                "status",
                "finished_at",
                "error_message",
                "import_status",
                "import_error",
            ]
        )
        if source is not None:
            ScraperSource.objects.filter(pk=source.pk).update(
                last_run_at=run.started_at,
                last_failure_at=run.finished_at,
                last_error=run.error_message,
            )
        raise


def next_scheduled_run(schedule) -> Any:
    """Best-effort next automatic run time for display."""
    if not schedule.auto_run_enabled:
        return None
    sources = list(ScraperSource.objects.filter(enabled=True))
    if not sources:
        return None
    latest = None
    for source in sources:
        if source.last_success_at and (latest is None or source.last_success_at > latest):
            latest = source.last_success_at
    if latest is None:
        return timezone.now()
    return latest + timedelta(days=schedule.interval_days)


def due_sources(schedule) -> list[ScraperSource]:
    cutoff = timezone.now() - timedelta(days=max(1, schedule.interval_days))
    due = []
    for source in ScraperSource.objects.filter(enabled=True):
        if source.last_success_at is None or source.last_success_at <= cutoff:
            due.append(source)
    return due


def run_and_wait(source: ScraperSource, user=None, trigger=ScraperRun.Trigger.MANUAL) -> ScraperRun:
    """Start a run and block until it finishes (used by CLI commands)."""
    run = start_run(source, user=user, trigger=trigger)
    deadline = time.time() + settings.SCRAPER_MAX_RUNTIME_SECONDS + 420
    while time.time() < deadline:
        run.refresh_from_db()
        if run.is_finished:
            return run
        time.sleep(2)
    run.refresh_from_db()
    return run
