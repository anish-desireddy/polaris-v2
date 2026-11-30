"""Deterministic rules for classifying research links found on profiles.

The scraper emits every main-content anchor it saw; this module decides which
ones are research evidence. No LLM or network access is involved. Keeping the
rules here (rather than in the scraper) means the database always uses one
version of the classification, even for older result files.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

# Navigation labels observed on ODU profiles during Phase 0. These are only
# excluded when they point at the same site as the profile; an external
# "Research" link is still kept.
EXCLUDED_NAV_LABELS = frozenset(
    {
        "directory",
        "office of the president",
        "academic affairs",
        "college of sciences",
        "mathematics & statistics",
        "education & credentials",
        "select publications",
        "expertise",
        "research",
        "honors",
        "biography",
        "skip to main content",
        "main menu",
        "menu",
        "search",
    }
)

_TRACKING_QUERY_KEYS = {
    "fbclid",
    "gclid",
    "mc_cid",
    "mc_eid",
    "ref",
    "source",
}
_TRACKING_QUERY_PREFIXES = ("utm_",)

# Hosts that identify a personal site. github.io and sites.google.com are
# intentionally separate from github.com (a profile/repository host).
_PERSONAL_HOSTS = (
    "github.io",
    "sites.google.com",
    "wordpress.com",
    "wixsite.com",
    "weebly.com",
    "notion.site",
)
_ACADEMIC_HOSTS = (
    "orcid.org",
    "scholar.google.com",
    "dblp.org",
    "semanticscholar.org",
    "researchgate.net",
    "academia.edu",
    "github.com",
    "linkedin.com/in",
    "mendeley.com",
    "scopus.com",
    "webofscience.com",
)
_PUBLICATION_HOSTS = (
    "doi.org",
    "arxiv.org",
    "ieee.org",
    "acm.org",
    "springer.com",
    "sciencedirect.com",
    "nature.com",
    "pubmed.ncbi.nlm.nih.gov",
    "pup.princeton.edu",
    "press.princeton.edu",
    "tandfonline.com",
    "wiley.com",
    "sagepub.com",
    "jstor.org",
)
_ODU_PERSONAL_HOSTS = ("lions.odu.edu", "fs.wp.odu.edu")

_LAB_RE = re.compile(r"\b(lab|laboratory|research\s+group|group\s+website)\b", re.I)
_PUBLICATION_RE = re.compile(
    r"\b(publications?|papers?|articles?|books?|selected\s+publications|"
    r"google\s+scholar|researchgate|dblp|semantic\s+scholar|cv|curriculum\s+vitae)\b",
    re.I,
)
_PERSONAL_RE = re.compile(
    r"\b(home\s?page|personal|website|homepage|my\s+site|github|gitlab|"
    r"bitbucket|portfolio)\b",
    re.I,
)
_RESEARCH_RE = re.compile(r"\b(research|research\s+page|projects?)\b", re.I)
_DOCUMENT_RE = re.compile(r"\.(pdf|docx?|pptx?|bib|ris)(?:$|[?#])", re.I)

# A title such as "Prof, Chief Scientist, Dep Dir & Eminent Scholar" is a
# professor rank, while a title that also names an administrative office stays
# ambiguous and goes to review.
_ADMIN_COMPOUND_RE = re.compile(
    r"\b(associate\s+dean|assistant\s+dean|dean|department\s+chair|"
    r"chair|provost|director|vice\s+president)\b",
    re.I,
)

LINK_TYPES = ("lab", "research_page", "personal_site", "publications", "other")
CONFIDENCE_HIGH = "rule_high"
CONFIDENCE_LOW = "rule_low"
CONFIDENCE_MANUAL = "manual"


@dataclass(frozen=True)
class LinkClassification:
    link_type: str
    confidence: str


def _clean(value: str | None) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _host_key(host: str) -> str:
    value = host.lower().rstrip(".")
    if value.startswith("www."):
        value = value[4:]
    return value


def host_matches(host: str, suffixes: tuple[str, ...]) -> bool:
    value = _host_key(host)
    return any(value == suffix or value.endswith("." + suffix) for suffix in suffixes)


def normalize_link_url(url: str | None, base_url: str | None = None) -> str:
    """Normalize a link for stable de-duplication and comparison.

    Fragments are removed because ``#research`` is a same-page section, not a
    separate resource. Common tracking parameters are dropped; meaningful
    query parameters (for example Google Scholar's ``user`` id) are retained.
    """
    raw = _clean(url)
    if not raw:
        return ""
    if raw.lower().startswith(("mailto:", "tel:", "javascript:")):
        return ""
    # A malformed anchor can leak its literal markup into an href, for example
    # ``<a href="www.cs.odu.edu/~zeil">Home page</a>``. Never send that to a
    # health checker or store it as a research link.
    if re.search(r"[\s<>\"\x00-\x1f\x7f]", raw):
        return ""
    if base_url and not urlsplit(raw).scheme:
        raw = urljoin(base_url, raw)
    if re.search(r"[\s<>\"\x00-\x1f\x7f]", raw):
        return ""
    try:
        parts = urlsplit(raw)
    except ValueError:
        return ""
    if re.search(r"[\s<>\"]", parts.netloc or ""):
        return ""
    scheme = parts.scheme.lower()
    if scheme not in {"http", "https"}:
        return ""
    # A bare email address in an href resolves to a path such as
    # /~ypeng/ypeng@odu.edu. It is a malformed contact link, not a web page.
    if "@" in (parts.path or ""):
        return ""
    host = parts.netloc.lower()
    if host.endswith(":80") and scheme == "http":
        host = host[:-3]
    elif host.endswith(":443") and scheme == "https":
        host = host[:-4]
    path = re.sub(r"/{2,}", "/", parts.path or "/")
    if path != "/":
        path = path.rstrip("/")
    query_pairs = []
    for key, value in parse_qsl(parts.query, keep_blank_values=True):
        key_low = key.lower()
        if key_low in _TRACKING_QUERY_KEYS or any(
            key_low.startswith(prefix) for prefix in _TRACKING_QUERY_PREFIXES
        ):
            continue
        query_pairs.append((key, value))
    query = urlencode(query_pairs, doseq=True)
    return urlunsplit((scheme, host, path, query, ""))


def is_odu_personal_page(url: str) -> bool:
    parts = urlsplit(url)
    host = _host_key(parts.netloc)
    if host != "odu.edu" and not host.endswith(".odu.edu"):
        return False
    if host_matches(host, _ODU_PERSONAL_HOSTS):
        return True
    return "/~" in (parts.path or "").lower()


def is_top_navigation(label: str, url: str, source_page_url: str = "") -> bool:
    """Whether a link is one of the known same-site breadcrumb/nav patterns."""
    label_key = _clean(label).casefold()
    if label_key not in EXCLUDED_NAV_LABELS:
        return False
    target_host = _host_key(urlsplit(url).netloc)
    source_host = _host_key(urlsplit(source_page_url).netloc) if source_page_url else ""
    return target_host == source_host or target_host in {"odu.edu", "www.odu.edu"}


def should_ignore_link(
    url: str,
    *,
    label: str = "",
    source_page_url: str = "",
    is_navigation: bool = False,
) -> bool:
    normalized = normalize_link_url(url)
    if not normalized:
        return True
    if is_navigation:
        return True
    if is_top_navigation(label, normalized, source_page_url):
        return True
    if source_page_url:
        source = normalize_link_url(source_page_url)
        if source and normalized == source:
            return True
    return False


def _profile_name_matches(label: str, professor_name: str) -> bool:
    if not professor_name:
        return False
    wanted = _clean(professor_name).casefold()
    value = _clean(label).casefold()
    if not wanted or not value:
        return False
    return value == wanted or value.startswith(wanted + " ") or value.startswith(wanted + ",")


def classify_link(
    url: str,
    *,
    label: str = "",
    professor_name: str = "",
    heading: str = "",
) -> LinkClassification:
    """Classify one main-content link using only deterministic signals."""
    normalized = normalize_link_url(url)
    if not normalized:
        return LinkClassification("other", CONFIDENCE_LOW)
    parts = urlsplit(normalized)
    host = _host_key(parts.netloc)
    path = (parts.path or "").lower()
    label_text = _clean(label)
    label_low = label_text.casefold()
    combined = f"{label_text} {heading}".casefold()

    surname_lab = False
    if professor_name:
        tokens = [token for token in re.split(r"\s+", professor_name) if len(token) > 1]
        if tokens:
            surname = re.escape(tokens[-1])
            surname_lab = bool(re.search(rf"{surname}[-_.]?lab", host, re.I))
    if (
        _LAB_RE.search(combined)
        or surname_lab
        or re.search(r"/(labs?|laboratories?|groups?)(/|$)", path)
    ):
        return LinkClassification("lab", CONFIDENCE_HIGH)

    if _PUBLICATION_RE.search(combined) or _DOCUMENT_RE.search(path):
        return LinkClassification("publications", CONFIDENCE_HIGH)

    if is_odu_personal_page(normalized):
        return LinkClassification("personal_site", CONFIDENCE_HIGH)

    if _host_key(host) in {"github.io", "sites.google.com"} or host_matches(
        host, _PERSONAL_HOSTS
    ):
        return LinkClassification("personal_site", CONFIDENCE_HIGH)

    # github.com path shape: /user is a profile, /user/repo is a project page.
    if host_matches(host, ("github.com",)):
        depth = len([part for part in path.split("/") if part])
        link_type = "personal_site" if depth <= 1 else "research_page"
        return LinkClassification(link_type, CONFIDENCE_HIGH)

    if host_matches(host, _ACADEMIC_HOSTS):
        return LinkClassification("research_page", CONFIDENCE_HIGH)

    if host_matches(host, _PUBLICATION_HOSTS):
        return LinkClassification("publications", CONFIDENCE_HIGH)

    if _PERSONAL_RE.search(label_low):
        return LinkClassification("personal_site", CONFIDENCE_HIGH)

    if _RESEARCH_RE.search(label_low):
        return LinkClassification("research_page", CONFIDENCE_LOW)

    if _profile_name_matches(label_text, professor_name):
        # The label is only a hint; the host/path checks above are authoritative.
        return LinkClassification("other", CONFIDENCE_LOW)

    return LinkClassification("other", CONFIDENCE_LOW)
