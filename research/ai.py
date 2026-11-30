"""Local Ollama helpers.

Everything here degrades gracefully: callers must treat ``None``/unavailable as
normal, because the platform has a deterministic matching fallback.
"""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request

from django.conf import settings

logger = logging.getLogger("research.ai")


def ollama_status(timeout: float = 2.0) -> dict:
    """Return availability and whether the configured model is installed."""
    result = {
        "available": False,
        "model_installed": False,
        "models": [],
        "model": settings.OLLAMA_MODEL,
        "base_url": settings.OLLAMA_BASE_URL,
        "message": "",
    }
    try:
        request = urllib.request.Request(
            f"{settings.OLLAMA_BASE_URL}/api/tags", headers={"Accept": "application/json"}
        )
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
        result["available"] = True
        names = [item.get("name", "") for item in payload.get("models", [])]
        result["models"] = names
        wanted = settings.OLLAMA_MODEL.lower()
        wanted_base = wanted.split(":")[0]
        result["model_installed"] = any(
            name.lower() == wanted
            or name.lower() == f"{wanted_base}:latest"
            or name.lower().split(":")[0] == wanted_base
            for name in names
        )
        if not result["model_installed"]:
            result["message"] = (
                f"Ollama is running, but {settings.OLLAMA_MODEL} is not installed."
            )
        return result
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        result["message"] = f"Ollama is not reachable at {settings.OLLAMA_BASE_URL}: {exc}"
        return result


def ollama_generate(
    prompt: str,
    timeout: float | None = None,
    json_format: bool = False,
    *,
    num_predict: int = 500,
    temperature: float = 0.2,
    model: str | None = None,
) -> str | None:
    """Call /api/generate and return the response text, or None on any failure."""
    timeout = timeout or settings.OLLAMA_TIMEOUT_SECONDS
    body = {
        "model": model or settings.OLLAMA_MODEL,
        "prompt": prompt,
        "stream": False,
        "options": {"temperature": temperature, "num_predict": num_predict},
    }
    if json_format:
        body["format"] = "json"
    try:
        request = urllib.request.Request(
            f"{settings.OLLAMA_BASE_URL}/api/generate",
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
        text = (payload.get("response") or "").strip()
        return text or None
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        logger.info("Ollama generation unavailable: %s", exc)
        return None
