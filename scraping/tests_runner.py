"""Fresh-install scraper configuration and diagnostic regression tests."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from unittest import mock

from django.test import TestCase, override_settings

from scraping.runner import _PYTHON_CACHE, scraper_health


def _ollama_unavailable() -> dict:
    return {
        "available": False,
        "model_installed": False,
        "models": [],
        "model": "llama3.2:latest",
        "base_url": "http://127.0.0.1:11434",
        "message": "Ollama is not reachable.",
    }


class ScraperConfigurationTests(TestCase):
    def setUp(self):
        _PYTHON_CACHE.clear()

    def tearDown(self):
        _PYTHON_CACHE.clear()

    def make_scraper(self) -> Path:
        directory = tempfile.TemporaryDirectory(prefix="polaris-scraper-test-")
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        (root / "app" / "backend").mkdir(parents=True)
        (root / "app" / "__init__.py").write_text("", encoding="utf-8")
        (root / "app" / "backend" / "__init__.py").write_text("", encoding="utf-8")
        (root / "app" / "config.py").write_text(
            "def load_config():\n    return {}\n",
            encoding="utf-8",
        )
        (root / "app" / "backend" / "scan_manager.py").write_text(
            "class ScanManager:\n    pass\n",
            encoding="utf-8",
        )
        return root

    @mock.patch("scraping.runner.ollama_status", return_value=_ollama_unavailable())
    @override_settings(SCRAPER_PATH="", SCRAPER_PYTHON="")
    def test_missing_scraper_path_explains_the_fix(self, _ollama):
        health = scraper_health()
        self.assertFalse(health["ready"])
        self.assertIn("SCRAPER_PATH", health["message"])
        self.assertIn("WebCrawlerNew", health["message"])

    @mock.patch("scraping.runner.ollama_status", return_value=_ollama_unavailable())
    def test_wrong_scraper_path_reports_the_missing_entry_point(self, _ollama):
        directory = tempfile.TemporaryDirectory(prefix="polaris-empty-test-")
        self.addCleanup(directory.cleanup)
        with override_settings(SCRAPER_PATH=directory.name, SCRAPER_PYTHON=""):
            health = scraper_health()
        self.assertFalse(health["ready"])
        self.assertIn("scan_manager.py", health["message"])

    @mock.patch("scraping.runner.ollama_status", return_value=_ollama_unavailable())
    def test_import_probe_accepts_the_minimal_scraper_contract(self, _ollama):
        """The probe must not require unrelated packages such as tldextract."""
        root = self.make_scraper()
        with override_settings(
            SCRAPER_PATH=str(root),
            SCRAPER_PYTHON=sys.executable,
        ):
            health = scraper_health()

        self.assertTrue(health["ready"], health["python_error"])
        self.assertEqual(health["python"], str(Path(sys.executable).resolve()))
        self.assertEqual(health["python_source"], "configured")

    @mock.patch("scraping.runner.ollama_status", return_value=_ollama_unavailable())
    def test_ollama_is_optional_for_a_crawl(self, _ollama):
        root = self.make_scraper()
        with override_settings(
            SCRAPER_PATH=str(root),
            SCRAPER_PYTHON=sys.executable,
        ):
            health = scraper_health()

        self.assertTrue(health["ready"])
        self.assertFalse(health["ollama"]["available"])
        self.assertEqual(health["message"], "Ready")

    @mock.patch("scraping.runner.ollama_status", return_value=_ollama_unavailable())
    def test_bad_configured_python_is_not_silently_replaced(self, _ollama):
        root = self.make_scraper()
        missing = str(root / "no-such-python")
        with override_settings(SCRAPER_PATH=str(root), SCRAPER_PYTHON=missing):
            health = scraper_health()

        self.assertFalse(health["ready"])
        self.assertIn("SCRAPER_PYTHON", health["python_error"])
        self.assertEqual(health["python_source"], "configured")
