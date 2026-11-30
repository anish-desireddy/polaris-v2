"""Tests for deterministic research-link classification and cached fixtures."""

from __future__ import annotations

import json
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from django.test import SimpleTestCase

from scraping.link_rules import (
    classify_link,
    normalize_link_url,
    should_ignore_link,
)

FIXTURES = Path(__file__).resolve().parents[1] / "reports" / "_phase0_profiles"


class _AnchorParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.anchors: list[dict[str, str]] = []
        self._current: dict[str, str] | None = None

    def handle_starttag(self, tag, attrs):
        if tag.lower() != "a":
            return
        values = dict(attrs)
        self._current = {"href": values.get("href") or "", "text": ""}

    def handle_data(self, data):
        if self._current is not None:
            self._current["text"] += data

    def handle_endtag(self, tag):
        if tag.lower() == "a" and self._current is not None:
            self.anchors.append(self._current)
            self._current = None


def _fixture_anchors(url: str) -> list[dict[str, str]]:
    index = json.loads((FIXTURES / "index.json").read_text(encoding="utf-8"))
    page = next(item for item in index["pages"] if item["url"] == url)
    parser = _AnchorParser()
    parser.feed((FIXTURES / page["file"]).read_text(encoding="utf-8", errors="replace"))
    for anchor in parser.anchors:
        anchor["url"] = urljoin(page["final_url"] or page["url"], anchor["href"])
        anchor["text"] = " ".join(anchor["text"].split())
    return parser.anchors


class LinkRuleTests(SimpleTestCase):
    def test_normalize_removes_fragment_trailing_slash_and_tracking(self):
        self.assertEqual(
            normalize_link_url(
                "HTTPS://www.ODU.edu/directory/alice/?utm_source=test#research"
            ),
            "https://www.odu.edu/directory/alice",
        )
        self.assertEqual(
            normalize_link_url("https://scholar.google.com/citations?user=abc&utm_medium=x"),
            "https://scholar.google.com/citations?user=abc",
        )

    def test_navigation_and_fragments_are_ignored(self):
        profile = "https://www.odu.edu/directory/alice/"
        self.assertTrue(
            should_ignore_link(
                "https://www.odu.edu/computer-science/",
                label="Research",
                source_page_url=profile,
            )
        )
        self.assertTrue(
            should_ignore_link(
                "https://www.odu.edu/directory/alice/#research",
                label="Research",
                source_page_url=profile,
            )
        )
        self.assertFalse(
            should_ignore_link(
                "https://alice.github.io/",
                label="Research",
                source_page_url=profile,
            )
        )

    def test_domain_and_path_rules_do_not_require_label_words(self):
        cases = {
            "http://ntyet.github.io/": ("personal_site", "rule_high"),
            "https://sites.google.com/view/sinjini/home": ("personal_site", "rule_high"),
            "https://gsong-math.github.io/": ("personal_site", "rule_high"),
            "https://github.com/mpokojovy": ("personal_site", "rule_high"),
            "https://orcid.org/0000-0002-1825-0097": ("research_page", "rule_high"),
            "https://scholar.google.com/citations?user=abc": ("research_page", "rule_high"),
            "https://www.lions.odu.edu/~alice/": ("personal_site", "rule_high"),
            "https://fs.wp.odu.edu/alice/": ("personal_site", "rule_high"),
            "https://doi.org/10.1000/example": ("publications", "rule_high"),
            "https://alice-lab.example.org/": ("other", "rule_low"),
        }
        for url, expected in cases.items():
            result = classify_link(url, label="")
            self.assertEqual((result.link_type, result.confidence), expected, url)

    def test_malformed_anchor_markup_is_never_a_web_link(self):
        profile = "https://www.odu.edu/directory/steven-zeil/"
        for value in (
            '<a href="www.cs.odu.edu/~zeil">Home page</a>',
            'http://<a href="www.cs.odu.edu/~zeil">Home page</a>/',
            "<a href=\"www.karthiknavuluri.com\">null</a>",
            "https://example.org/a b",
        ):
            self.assertEqual(normalize_link_url(value, profile), "", value)
            self.assertTrue(should_ignore_link(value, source_page_url=profile), value)

    def test_email_style_href_is_never_a_web_link(self):
        profile = "https://www.odu.edu/directory/yan-peng/"
        for value in (
            "ypeng@odu.edu",
            "mailto:ypeng@odu.edu",
            "http://www.lions.odu.edu/~ypeng/ypeng@odu.edu",
        ):
            self.assertTrue(should_ignore_link(value, source_page_url=profile), value)
            self.assertEqual(normalize_link_url(value, profile), "", value)

    def test_publisher_and_store_domains_are_skipped(self):
        from scraping.link_health import is_publisher_or_store

        for url in (
            "https://www.elsevier.com/books/example",
            "https://link.springer.com/book/10.1007/example",
            "https://www.pup.princeton.edu/titles/8625.html",
        ):
            self.assertTrue(is_publisher_or_store(url), url)
        self.assertFalse(is_publisher_or_store("https://fs.wp.odu.edu/ibartol"))

    def test_only_404_and_410_are_dead(self):
        from scraping.link_health import active_for_status

        for status in (None, 200, 301, 403, 429, 500, 503):
            self.assertTrue(active_for_status(status), status)
        self.assertFalse(active_for_status(404))
        self.assertFalse(active_for_status(410))

    def test_lab_page_patterns_are_tightened(self):
        from scraping.link_health import looks_like_lab_page

        self.assertTrue(looks_like_lab_page("Barshis Lab", "Our lab at ODU studies reefs.", "Dan Barshis"))
        self.assertTrue(looks_like_lab_page("Laboratory of Dr. Kraj", "Research in immunology.", "Piotr Kraj"))
        self.assertFalse(looks_like_lab_page("Field methods", "Lab and field techniques for ecology.", "Lisa Wallace"))
        self.assertFalse(looks_like_lab_page("Applied Physics Laboratory", "National laboratory research.", "X"))
        self.assertFalse(looks_like_lab_page("Lab-on-a-chip", "Microfluidic devices.", "Y"))
        self.assertFalse(
            looks_like_lab_page(
                "Our lab at ODU",
                "Our lab at ODU teaches lab and field techniques.",
                "Lisa Wallace",
            )
        )
        # A real named lab can mention a course phrase elsewhere on the page.
        self.assertTrue(
            looks_like_lab_page(
                "home",
                "Barshis Lab explores reef resilience. Students learn lab and field techniques.",
                "Dan Barshis",
            )
        )
        # The dry-run positive title is all-caps.
        self.assertTrue(
            looks_like_lab_page(
                "THE MASSAMBA N'SIALA LAB - Home",
                "Our lab studies marine invertebrates.",
                "Gloria Massamba N'Siala",
            )
        )
        # A title containing "Lab Research Group" is a lab page.
        self.assertTrue(
            looks_like_lab_page(
                "Welcome to the Walters Lab Research Group - Eric L Walters, PhD",
                "We are the Walters Lab Research Group at Old Dominion University.",
                "Eric L Walters",
            )
        )
        from scraping.link_health import lab_page_confidence

        # Generic lab structure without a proper lab name is low confidence.
        self.assertEqual(
            lab_page_confidence(
                "Home",
                "Lab members and Lab Principal Investigator. Opportunities are available. "
                "The physiological ecology research lab at Old Dominion studies seals.",
                "John Whiteman",
            ),
            "rule_low",
        )
        from scraping.link_rules import classify_link

        self.assertEqual(
            classify_link(
                "https://www.drolialab.com/",
                label="https://www.drolialab.com/",
                professor_name="Rishi Drolia",
            ).link_type,
            "lab",
        )

    def test_four_known_phase0_misses_are_captured_from_cached_math_profiles(self):
        cases = (
            (
                "https://www.odu.edu/directory/yet-nguyen/",
                "http://ntyet.github.io/",
            ),
            (
                "https://www.odu.edu/directory/sinjini-sikdar/",
                "https://sites.google.com/view/sinjini/home",
            ),
            (
                "https://www.odu.edu/directory/guohui-song/",
                "https://gsong-math.github.io/",
            ),
            (
                "https://www.odu.edu/directory/michael-pokojovy/",
                "https://github.com/mpokojovy",
            ),
        )
        for profile_url, expected_url in cases:
            anchors = _fixture_anchors(profile_url)
            matching = [
                anchor
                for anchor in anchors
                if normalize_link_url(anchor["url"]) == normalize_link_url(expected_url)
            ]
            self.assertTrue(matching, expected_url)
            result = classify_link(
                matching[0]["url"],
                label=matching[0]["text"],
                professor_name="",
            )
            self.assertNotEqual(result.link_type, "other", expected_url)

    def test_phase0_cached_pages_have_no_lab_link_false_positive(self):
        index = json.loads((FIXTURES / "index.json").read_text(encoding="utf-8"))
        lab_urls = []
        for page in index["pages"]:
            for anchor in _fixture_anchors(page["url"]):
                result = classify_link(anchor["url"], label=anchor["text"])
                if result.link_type == "lab":
                    lab_urls.append((page["url"], anchor["url"], anchor["text"]))
        self.assertEqual(lab_urls, [])
