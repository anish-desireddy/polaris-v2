"""Django settings for the ODU Research Discovery platform.

Secrets and machine-specific paths live in the project ``.env`` file (see
``.env.example``). Nothing sensitive is hardcoded. The prototype uses SQLite;
switching to PostgreSQL only requires changing the DATABASES block and the
psycopg driver.
"""

from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def load_env_file(path: Path) -> None:
    """Load KEY=VALUE pairs from .env without adding a dependency.

    Existing environment variables always win over the file.
    """
    if not path.exists():
        return
    try:
        for raw_line in path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key:
                os.environ.setdefault(key, value)
    except OSError:
        # A broken .env must not stop the development server from booting.
        pass


load_env_file(BASE_DIR / ".env")


def env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def detect_scraper_path() -> str:
    """Locate the team's existing scraper project.

    The path is configurable with SCRAPER_PATH. If unset, common sibling
    directory names are checked. No replacement scraper is bundled here.
    """
    configured = os.environ.get("SCRAPER_PATH", "").strip()
    candidates = []
    if configured:
        candidates.append(Path(configured).expanduser())
    candidates.extend(
        [
            BASE_DIR.parent / "WebCrawlerNew",
            Path.home() / "WebCrawlerNew",
            BASE_DIR.parent / "university-research-scanner-main",
            BASE_DIR.parent / "ODU Research Project" / "web crawler",
        ]
    )
    for candidate in candidates:
        try:
            if (candidate / "app" / "backend" / "scan_manager.py").exists():
                return str(candidate.resolve())
        except OSError:
            continue
    return ""


SECRET_KEY = os.environ.get(
    "DJANGO_SECRET_KEY",
    "dev-only-insecure-key-change-me-before-deploying-this-prototype",
)
DEBUG = env_bool("DJANGO_DEBUG", True)
ALLOWED_HOSTS = [
    host.strip()
    for host in os.environ.get("DJANGO_ALLOWED_HOSTS", "127.0.0.1,localhost").split(",")
    if host.strip()
]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
    "accounts",
    "research",
    "applications",
    "scraping",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "accounts.context_processors.navigation",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "db.sqlite3",
        # Wait instead of failing immediately if the scheduler is writing.
        "OPTIONS": {"timeout": 20},
    }
}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

AUTH_USER_MODEL = "accounts.User"
LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "after_login"
LOGOUT_REDIRECT_URL = "home"

LANGUAGE_CODE = "en-us"
TIME_ZONE = "America/New_York"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"

# Uploaded resumes are private. They are stored outside STATIC_ROOT and are
# only served by an authorization-checking view (applications.views).
MEDIA_ROOT = BASE_DIR / "protected_media"
MEDIA_URL = "/protected-media/"  # not routed directly; documentation only
FILE_UPLOAD_PERMISSIONS = 0o600
FILE_UPLOAD_MAX_MEMORY_SIZE = 8 * 1024 * 1024
DATA_UPLOAD_MAX_MEMORY_SIZE = 10 * 1024 * 1024
MAX_RESUME_BYTES = env_int("MAX_RESUME_BYTES", 5 * 1024 * 1024)

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# ---------------------------------------------------------------------------
# Basic security defaults (a production deployment needs HTTPS + env config)
# ---------------------------------------------------------------------------
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
X_FRAME_OPTIONS = "DENY"
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
if not DEBUG:
    SESSION_COOKIE_SECURE = env_bool("DJANGO_SECURE_COOKIES", True)
    CSRF_COOKIE_SECURE = env_bool("DJANGO_SECURE_COOKIES", True)

# ---------------------------------------------------------------------------
# Existing scraper integration
# ---------------------------------------------------------------------------
# Do not modify the scraper; this platform only launches it and reads its
# structured research_results.json output.
SCRAPER_PATH = os.environ.get("SCRAPER_PATH", "").strip() or detect_scraper_path()
# Preferred interpreter for the scraper. Empty means auto-detect (see
# scraping/runner.py).
SCRAPER_PYTHON = os.environ.get("SCRAPER_PYTHON", "").strip()
SCRAPER_MAX_PAGES = env_int("SCRAPER_MAX_PAGES", 120)
SCRAPER_INTERVAL_DAYS = env_int("SCRAPER_INTERVAL_DAYS", 14)
SCRAPER_MAX_RUNTIME_SECONDS = env_int("SCRAPER_MAX_RUNTIME_SECONDS", 1800)
SCRAPER_DEFAULT_SOURCE_URL = os.environ.get(
    "SCRAPER_DEFAULT_SOURCE_URL", "https://www.odu.edu/computer-science/directory"
).strip()
SCRAPER_VAR_DIR = BASE_DIR / "var" / "scraper"
SCRAPER_POLL_SECONDS = 2

# ---------------------------------------------------------------------------
# Local AI (Ollama)
# ---------------------------------------------------------------------------
OLLAMA_BASE_URL = os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "llama3.2:latest")
OLLAMA_TIMEOUT_SECONDS = env_int("OLLAMA_TIMEOUT_SECONDS", 25)
AI_MATCHING_ENABLED = env_bool("AI_MATCHING_ENABLED", True)

# ---------------------------------------------------------------------------
# Email delivery abstraction (Outlook / Microsoft Graph is NOT enabled yet)
# ---------------------------------------------------------------------------
EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"
DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL", "research-discovery@odu.edu")
EMAIL_DELIVERY_MODE = os.environ.get("EMAIL_DELIVERY_MODE", "internal").strip().lower()
OUTLOOK_TENANT_ID = os.environ.get("OUTLOOK_TENANT_ID", "").strip()
OUTLOOK_CLIENT_ID = os.environ.get("OUTLOOK_CLIENT_ID", "").strip()
OUTLOOK_CLIENT_SECRET = os.environ.get("OUTLOOK_CLIENT_SECRET", "").strip()
OUTLOOK_SENDER_EMAIL = os.environ.get("OUTLOOK_SENDER_EMAIL", "").strip()

# Faculty self-registration can be gated with a code. If unset, any visitor may
# register as faculty (prototype convenience; documented in the README).
FACULTY_SIGNUP_CODE = os.environ.get("FACULTY_SIGNUP_CODE", "").strip()

LOGS_DIR = BASE_DIR / "logs"
LOGS_DIR.mkdir(parents=True, exist_ok=True)
SCRAPER_VAR_DIR.mkdir(parents=True, exist_ok=True)
MEDIA_ROOT.mkdir(parents=True, exist_ok=True)

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "simple": {"format": "{asctime} {levelname} {name}: {message}", "style": "{"},
    },
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "simple"},
        "file": {
            "class": "logging.FileHandler",
            "filename": str(LOGS_DIR / "app.log"),
            "formatter": "simple",
        },
    },
    "root": {"handlers": ["console", "file"], "level": "INFO"},
    "loggers": {
        "django.request": {"handlers": ["console", "file"], "level": "WARNING", "propagate": False},
        "scraping": {"handlers": ["console", "file"], "level": "INFO", "propagate": False},
    },
}
