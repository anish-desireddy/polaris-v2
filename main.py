#!/usr/bin/env python3
"""Launch the ODU Research Discovery platform.

    python main.py

This checks the Python environment and configuration, applies database
migrations, reports integration status, starts the Django development server,
and opens the site in Chrome (or the default browser).

The scraper is never run automatically here. Use the administrator console or
``python manage.py run_scraper``.
"""

from __future__ import annotations

import argparse
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8000
STOP_REQUESTED = {"value": False}


def request_stop(signum, frame):
    """SIGTERM should stop the child server, not orphan it."""
    STOP_REQUESTED["value"] = True


def ensure_django_environment() -> None:
    """Re-exec the project's virtualenv automatically if Django is missing."""
    try:
        import django  # noqa: F401

        return
    except ImportError:
        pass

    candidates = [
        BASE_DIR / ".venv" / "bin" / "python",
        BASE_DIR / ".venv" / "Scripts" / "python.exe",
    ]
    for candidate in candidates:
        if candidate.exists() and Path(sys.executable).resolve() != candidate.resolve():
            print(f"Django is not available here; relaunching with {candidate} ...\n")
            os.execv(str(candidate), [str(candidate), str(Path(__file__).resolve()), *sys.argv[1:]])
    print(
        "Django is not installed for this Python interpreter.\n\n"
        "Create the project environment first:\n"
        "  python3 -m venv .venv\n"
        "  .venv/bin/pip install -r requirements.txt\n\n"
        "Then run: python main.py"
    )
    raise SystemExit(1)


def port_available(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, port))
            return True
        except OSError:
            return False


def choose_port(host: str, preferred: int) -> int:
    if port_available(host, preferred):
        return preferred
    for candidate in range(preferred + 1, preferred + 20):
        if port_available(host, candidate):
            print(f"Port {preferred} is in use; using {candidate}.")
            return candidate
    raise RuntimeError(f"No free port near {preferred}.")


def find_chrome(configured: str = "") -> str:
    candidates = [
        configured,
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        str(Path.home() / "Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
        os.path.expandvars(r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"),
        os.path.expandvars(r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"),
        os.path.expandvars(r"%LocalAppData%\Google\Chrome\Application\chrome.exe"),
    ]
    for command in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
        found = shutil.which(command)
        if found:
            candidates.append(found)
    for candidate in candidates:
        if candidate and Path(candidate).exists():
            return candidate
    return ""


def open_site(url: str) -> str:
    chrome = find_chrome(os.environ.get("CHROME_PATH", ""))
    if chrome:
        try:
            subprocess.Popen(
                [chrome, "--new-window", url],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return "Chrome"
        except OSError:
            pass
    try:
        webbrowser.open(url)
        return "default browser"
    except Exception:
        return "none"


def wait_until_ready(url: str, timeout: float = 30.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1.5) as response:
                if response.status < 500:
                    return True
        except (urllib.error.URLError, ConnectionError, TimeoutError, OSError):
            time.sleep(0.3)
    return False


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the ODU Research Discovery website.")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", DEFAULT_PORT)))
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--no-browser", action="store_true", help="Do not open a browser.")
    parser.add_argument(
        "--skip-migrate", action="store_true", help="Skip the automatic migration check."
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    ensure_django_environment()

    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    os.chdir(BASE_DIR)
    try:
        import django

        django.setup()
    except Exception as exc:
        print(f"Could not initialize Django: {exc}")
        return 1

    from django.conf import settings
    from django.core.management import call_command
    from django.db import OperationalError

    print("=" * 70)
    print("  ODU Undergraduate Research Discovery")
    print("=" * 70)
    print(f"  Python:        {sys.executable}")
    print(f"  Project:       {BASE_DIR}")
    print(f"  Database:      {settings.DATABASES['default']['NAME']}")

    if not args.skip_migrate:
        try:
            call_command("migrate", interactive=False, verbosity=0)
            print("  Database:      migrations applied")
        except OperationalError as exc:
            print(f"\nThe database could not be initialized: {exc}")
            print("Check file permissions for db.sqlite3 and try again.")
            return 1
    else:
        print("  Database:      migration check skipped")

    try:
        from research.ai import ollama_status

        ai = ollama_status(timeout=1.2)
        if ai["available"] and ai["model_installed"]:
            print(f"  Local AI:      Ollama ready ({settings.OLLAMA_MODEL})")
        elif ai["available"]:
            print(f"  Local AI:      Ollama running; model missing ({settings.OLLAMA_MODEL})")
            print(f"                 Run: ollama pull {settings.OLLAMA_MODEL}")
        else:
            print("  Local AI:      Ollama offline; keyword matching will be used")
    except Exception:
        print("  Local AI:      Status check failed; the site will still run")

    if settings.SCRAPER_PATH:
        exists = (Path(settings.SCRAPER_PATH) / "app" / "backend" / "scan_manager.py").exists()
        print(
            f"  Existing scraper: {settings.SCRAPER_PATH} "
            f"({'found' if exists else 'not found'})"
        )
    else:
        print("  Existing scraper: not configured (set SCRAPER_PATH in .env)")

    print(f"  Email delivery:   {settings.EMAIL_DELIVERY_MODE} (internal inbox; Outlook not enabled)")

    from django.contrib.auth import get_user_model
    from scraping.models import ScraperSource

    if not get_user_model().objects.filter(is_superuser=True).exists():
        print("\n  No administrator exists yet. Create one with:")
        print("    .venv/bin/python manage.py createsuperuser")
    if not ScraperSource.objects.filter(enabled=True).exists():
        print("\n  No crawl sources are configured. Add one at /manage/scraper/ after launch.")

    host = args.host
    port = choose_port(host, args.port)
    url = f"http://{host}:{port}"
    print(f"\n  Website:       {url}")
    print(f"  Admin console: {url}/manage/scraper/")
    print(f"  Django admin:  {url}/admin/")
    print("  Press Ctrl+C to stop.\n")

    command = [
        sys.executable,
        str(BASE_DIR / "manage.py"),
        "runserver",
        f"{host}:{port}",
        "--noreload",
    ]
    try:
        server = subprocess.Popen(command, cwd=str(BASE_DIR))
    except OSError as exc:
        print(f"The web server could not start: {exc}")
        return 1

    signal.signal(signal.SIGTERM, request_stop)
    try:
        if not wait_until_ready(f"{url}/login/", timeout=30):
            print("\nThe server did not become ready. Check the log above.")
            server.terminate()
            return 1
        if not args.no_browser:
            method = open_site(url)
            if method == "none":
                print(f"Open this URL manually: {url}")
            else:
                print(f"Opened in {method}.")
        while server.poll() is None and not STOP_REQUESTED["value"]:
            time.sleep(0.6)
        if STOP_REQUESTED["value"]:
            print("\nStopping the website...")
    except KeyboardInterrupt:
        print("\nStopping the website...")
    finally:
        if server.poll() is None:
            server.terminate()
            try:
                server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server.kill()
    return 0


if __name__ == "__main__":
    sys.exit(main())
