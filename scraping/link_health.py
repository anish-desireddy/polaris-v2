"""One-hop link health checks and lab-page classification.

Rules:
* Only HTTP 404 or 410 marks a research link dead.
* 401/403/429, 5xx responses, timeouts, robots.txt blocks, and other transient
  failures remain active and are retried on a later run.
* Publisher/store domains are skipped entirely.
* A fetched page is stored as title + the first 3,000 cleaned characters; it is
  promoted to a lab only when the page title/opening text names a professor-run
  lab. Generic teaching phrases such as "lab and field techniques" do not pass.
"""

from __future__ import annotations

import html as html_module
import re
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Iterable
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import Request, urlopen

from django.utils import timezone

from research.models import ResearchLink

PUBLISHER_STORE_DOMAINS = (
    "elsevier.com",
    "sciencedirect.com",
    "springer.com",
    "wiley.com",
    "amazon.com",
    "pup.princeton.edu",
    "press.princeton.edu",
    "tandfonline.com",
    "sagepub.com",
    "jstor.org",
    "ieee.org",
    "acm.org",
    "nature.com",
    "cambridge.org",
    "oxford.com",
)

_BLOCKED_LAB_PHRASES = re.compile(
    r"\b(?:lab[- ]on[- ]a[- ]chip|lab\s+and\s+field|field\s+and\s+lab|"
    r"lab\s+support|laboratory\s+techniques?|lab\s+techniques?|"
    r"teaching\s+lab|computer\s+lab)\b",
    re.I,
)
_INSTITUTION_LAB_RE = re.compile(
    r"\b(applied physics laboratory|jet propulsion laboratory|national laboratory|"
    r"los alamos|oak ridge|lawrence livermore|brookhaven|argonne|sandia)\b",
    re.I,
)
_LAB_NAME_STOPWORDS = {
    "a",
    "about",
    "and",
    "contact",
    "courses",
    "department",
    "faculty",
    "home",
    "investigator",
    "lab",
    "laboratory",
    "members",
    "menu",
    "news",
    "people",
    "principal",
    "publications",
    "research",
    "search",
    "team",
    "the",
    "university",
    "welcome",
}
_NAME_LAB_RE = re.compile(
    r"\b(?:[A-Z][\w'’.-]*|&)(?:\s+(?:[A-Z][\w'’.-]*|&)){0,4}\s+"
    r"(?:Lab|LAB|Laboratory|LABORATORY)\b",
    re.UNICODE,
)
_LAB_POSSESSIVE_RE = re.compile(
    r"\b(?:Laboratory|Lab)\s+of\s+(?:Dr\.?\s+)?[A-Z][\w'’.-]+",
    re.I | re.UNICODE,
)


@dataclass(frozen=True)
class FetchResult:
    status: int | None = None
    title: str = ""
    text: str = ""
    error: str = ""
    final_url: str = ""


def is_publisher_or_store(url: str) -> bool:
    host = (urlsplit(url).netloc or "").lower().rstrip(".")
    if host.startswith("www."):
        host = host[4:]
    return any(host == domain or host.endswith("." + domain) for domain in PUBLISHER_STORE_DOMAINS)


def active_for_status(status: int | None) -> bool:
    """Only an explicit 404/410 makes a link inactive."""
    return status not in (404, 410)


def _clean_text(value: str) -> str:
    value = re.sub(r"(?is)<(script|style|noscript)\b.*?</\1>", " ", value or "")
    value = re.sub(r"(?s)<[^>]+>", " ", value)
    value = html_module.unescape(value)
    return re.sub(r"\s+", " ", value).strip()


def _page_title(value: str) -> str:
    match = re.search(r"(?is)<title[^>]*>(.*?)</title>", value or "")
    return _clean_text(match.group(1))[:300] if match else ""


def lab_page_confidence(title: str, text: str, professor_name: str = "") -> str:
    """Return rule_high, rule_low, or empty for a fetched lab page.

    A named lab/title is high confidence. A page with clear lab structure
    (members, PI, opportunities, or "the ... research lab at Old Dominion")
    but no proper lab name is low confidence. Generic teaching phrases remain
    excluded.
    """
    opening = _clean_text(f"{title} {text[:3000]}")
    if not opening or _INSTITUTION_LAB_RE.search(opening):
        return ""

    candidates: list[tuple[re.Match, bool]] = []
    candidates.extend((match, False) for match in _LAB_POSSESSIVE_RE.finditer(opening))
    candidates.extend((match, False) for match in _NAME_LAB_RE.finditer(opening))
    # A personal site whose title is literally the professor's name plus Lab is
    # also a strong signal (for example "Barshis Lab").
    if professor_name:
        tokens = [token for token in re.split(r"\s+", professor_name) if len(token) > 1]
        if len(tokens) >= 2:
            surname = re.escape(tokens[-1])
            candidates.extend(
                (match, False)
                for match in re.finditer(
                    rf"\b{surname}\s+(?:Lab|LAB|Laboratory|LABORATORY)\b",
                    opening,
                    re.I,
                )
            )
    for match, generic in candidates:
        name_tokens = [
            token.strip(".,;:'’\"()[]")
            for token in re.split(r"\s+", match.group(0))[:-1]
        ]
        if _NAME_LAB_RE.fullmatch(match.group(0)) and not any(
            token and token.lower() not in _LAB_NAME_STOPWORDS
            for token in name_tokens
        ):
            continue
        if _BLOCKED_LAB_PHRASES.search(match.group(0)):
            continue
        return ResearchLink.Confidence.RULE_HIGH
    if re.search(
        r"\b(lab\s+members?|lab\s+principal\s+investigator|opportunities|"
        r"(?:the|welcome\s+to\s+the)\s+.{0,80}\blab\s+at\s+(?:odu|old\s+dominion))\b",
        opening,
        re.I,
    ):
        return ResearchLink.Confidence.RULE_LOW
    return ""


def looks_like_lab_page(title: str, text: str, professor_name: str = "") -> bool:
    """Backward-compatible boolean wrapper around lab_page_confidence."""
    return bool(lab_page_confidence(title, text, professor_name))


def _robots_allowed(url: str, timeout: float) -> bool:
    """Fail open on robots fetch errors, but honor an explicit Disallow."""
    parts = urlsplit(url)
    if not parts.netloc:
        return False
    robots_url = urlunsplit((parts.scheme or "https", parts.netloc, "/robots.txt", "", ""))
    try:
        request = Request(robots_url, headers={"User-Agent": "PolarisResearchDiscovery/1.0"})
        with urlopen(request, timeout=timeout) as response:
            content = response.read(256_000).decode("utf-8", errors="replace")
    except (HTTPError, URLError, TimeoutError, OSError):
        return True
    # Minimal robots parser: collect Disallow prefixes for the wildcard agent.
    active = False
    for line in content.splitlines():
        line = line.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        key, value = (part.strip() for part in line.split(":", 1))
        if key.lower() == "user-agent":
            active = value == "*"
        elif active and key.lower() == "disallow" and value:
            path = parts.path or "/"
            if path.startswith(value):
                return False
    return True


def fetch_page(url: str, timeout: float = 10.0) -> FetchResult:
    try:
        request = Request(
            url,
            headers={
                "User-Agent": (
                    "PolarisResearchDiscovery/1.0 "
                    "(public faculty research profile link check)"
                )
            },
        )
        with urlopen(request, timeout=timeout) as response:
            raw = response.read(512_000)
            status = int(getattr(response, "status", 200))
            content_type = (response.headers.get("Content-Type") or "").lower()
            final_url = response.geturl()
    except HTTPError as exc:
        return FetchResult(status=int(exc.code), error=f"HTTP {exc.code}", final_url=url)
    except (URLError, TimeoutError, OSError) as exc:
        return FetchResult(error=f"{type(exc).__name__}: {exc}"[:300], final_url=url)
    if "html" not in content_type and not raw.lstrip().lower().startswith((b"<!doctype", b"<html")):
        return FetchResult(status=status, error="Not an HTML page", final_url=final_url)
    page = raw.decode("utf-8", errors="replace")
    return FetchResult(
        status=status,
        title=_page_title(page),
        text=_clean_text(page)[:3000],
        final_url=final_url,
    )


def enrich_link(link: ResearchLink, *, timeout: float = 10.0, check_robots: bool = True) -> str:
    """Fetch once, persist health/lab evidence, and return a small outcome token."""
    if is_publisher_or_store(link.url):
        link.health_error = "Skipped publisher/store domain"
        link.last_checked_at = None
        link.save(update_fields=["health_error", "last_checked_at"])
        return "skipped"
    if check_robots and not _robots_allowed(link.url, timeout):
        link.health_error = "robots.txt disallows this link"
        link.last_checked_at = timezone.now()
        link.is_active = True
        link.save(update_fields=["health_error", "last_checked_at", "is_active"])
        return "robots_blocked"

    result = fetch_page(link.url, timeout=timeout)
    link.http_status = result.status
    link.health_error = result.error[:300]
    link.last_checked_at = timezone.now()
    link.is_active = active_for_status(result.status)
    if result.title:
        link.page_title = result.title[:300]
    if result.text:
        link.page_excerpt = result.text[:3000]
    promoted = False
    if (
        result.status
        and 200 <= result.status < 400
        and not link.is_edited
        and link.link_type in {ResearchLink.LinkType.PERSONAL_SITE, ResearchLink.LinkType.RESEARCH_PAGE}
    ):
        confidence = lab_page_confidence(result.title, result.text, link.professor.name)
        if confidence:
            link.link_type = ResearchLink.LinkType.LAB
            link.confidence = confidence
            promoted = True
    elif (
        result.status
        and 200 <= result.status < 400
        and not link.is_edited
        and link.link_type == ResearchLink.LinkType.LAB
        and link.confidence == ResearchLink.Confidence.RULE_HIGH
    ):
        # A listing label can say "Research Lab" while the live page only has
        # generic lab structure (for example Whiteman). Reflect the page.
        if lab_page_confidence(result.title, result.text, link.professor.name) == ResearchLink.Confidence.RULE_LOW:
            link.confidence = ResearchLink.Confidence.RULE_LOW
    link.save()
    if not link.is_active:
        return "dead"
    if promoted:
        return "lab"
    return "reachable"


def enrich_links(
    *,
    professor_ids: Iterable[int] | None = None,
    limit: int | None = None,
    delay: float = 0.5,
    only_unchecked: bool = False,
    timeout: float = 10.0,
    check_robots: bool = True,
) -> dict[str, int]:
    """Check links one at a time, with a polite delay and per-link counters."""
    queryset = ResearchLink.objects.select_related("professor").filter(is_active=True)
    if professor_ids is not None:
        queryset = queryset.filter(professor_id__in=list(professor_ids))
    if only_unchecked:
        queryset = queryset.filter(last_checked_at__isnull=True)
    if limit:
        queryset = queryset[:limit]
    counters = {
        "research_links_checked": 0,
        "research_links_dead": 0,
        "research_links_unchecked": 0,
        "research_links_skipped": 0,
        "research_links_promoted_lab": 0,
    }
    for index, link in enumerate(queryset):
        if index and delay:
            time.sleep(delay)
        outcome = enrich_link(link, timeout=timeout, check_robots=check_robots)
        counters["research_links_checked"] += 1
        if outcome == "dead":
            counters["research_links_dead"] += 1
        elif outcome == "lab":
            counters["research_links_promoted_lab"] += 1
            counters["research_links_unchecked"] += int(not link.is_active)
        elif outcome == "skipped":
            counters["research_links_skipped"] += 1
        elif outcome in {"robots_blocked"}:
            counters["research_links_unchecked"] += 1
        else:
            counters["research_links_unchecked"] += int(not link.is_active)
    return counters


def health_checked_at() -> datetime:
    return timezone.now()
