"""Normalize the scraper's free-text department strings.

The crawler copies whatever text it finds on a directory page into its
``department`` field. On the ODU directories that text is sometimes the
person's academic title ("Assistant Professor"), an administrative office
("Academic Affairs") or a college ("College of Sciences"). Those values must
never become :class:`~research.models.Department` rows.

This module maps raw values onto the official directory catalog
(:mod:`scraping.sources`) and falls back to the directory that was actually
crawled when the page text is unusable. A department is only created when the
value genuinely names a department, school, center or institute.
"""

from __future__ import annotations

import re
from urllib.parse import urlparse

from research.eligibility import AMBIGUOUS, classify_title
from scraping.sources import DIRECTORY_SOURCES, department_names

# Offices that appear on directory pages but are not academic units.
_ADMINISTRATIVE_PATTERNS = (
    r"\bacademic affairs\b",
    r"\bstudent affairs\b",
    r"\bgraduate school\b",
    r"\bprovost\b",
    r"\bpresident'?s office\b",
    r"\bdean'?s office\b",
    r"\bregistrar\b",
    r"\badmissions\b",
    r"\bhuman resources\b",
    r"\boffice of\b",
    r"\bvice president\b",
    r"\buniversity services\b",
    r"\bcareer (development|services)\b",
    r"\binformation technology services\b",
)

_TITLE_WORDS = {
    "chair",
    "director",
    "dean",
    "provost",
    "emeritus",
    "faculty",
    "lecturer",
    "instructor",
}

_UNIT_RE = re.compile(r"\b(department|school|center|institute)\b")


def department_key(value: str | None) -> str:
    """A comparison key: case, punctuation and '&' vs 'and' insensitive."""
    text = str(value or "").replace("&", " and ")
    text = re.sub(r"[^a-z0-9]+", " ", text.lower())
    return re.sub(r"\s+", " ", text).strip()


# Published directory names that differ from the catalog name by a leading
# honorific or article. These are aliases, not separate academic units.
DEPARTMENT_ALIASES = {
    "diehn school of music": "f ludwig diehn school of music",
}


def _comparison_key(value: str | None) -> str:
    """Key used for matching, ignoring a leading article and known aliases."""
    key = department_key(value)
    if key.startswith("the "):
        key = key[4:]
    return DEPARTMENT_ALIASES.get(key, key)


def _build_canonical() -> dict[str, tuple[str, str, str]]:
    canonical: dict[str, tuple[str, str, str]] = {}
    for college, name, code in department_names():
        canonical[department_key(name)] = (name, college, code)
    return canonical


_CANONICAL = _build_canonical()
_CANONICAL_KEYS = tuple(sorted(_CANONICAL.keys(), key=len, reverse=True))


def canonical_department(name: str | None) -> tuple[str, str, str] | None:
    """Return ``(official name, college, code)`` or ``None``.

    Tolerates "Department of X", "X Department", "&" instead of "and", and
    punctuation differences.
    """
    key = _comparison_key(name)
    if not key:
        return None
    if key in _CANONICAL:
        return _CANONICAL[key]
    stripped = re.sub(r"^(department|school|college) of ", "", key)
    stripped = re.sub(r" (department|school)$", "", stripped).strip()
    if stripped in _CANONICAL:
        return _CANONICAL[stripped]
    return None


def is_college_name(name: str | None) -> bool:
    key = department_key(name)
    if not key:
        return False
    if key.startswith("college of "):
        return True
    colleges = {department_key(college) for college, _, _ in department_names()}
    return key in colleges


def is_administrative_office(name: str | None) -> bool:
    key = department_key(name)
    return bool(key) and any(re.search(pattern, key) for pattern in _ADMINISTRATIVE_PATTERNS)


def looks_like_title(name: str | None) -> bool:
    """True when the value is a rank/job title rather than an academic unit."""
    raw = str(name or "").strip()
    if not raw:
        return False
    verdict = classify_title(raw)
    if verdict.kind != AMBIGUOUS:
        return True
    words = set(department_key(raw).split())
    # "Department Chair" is a title even though it contains "department".
    return bool(words & _TITLE_WORDS)


def is_department_unit(name: str | None) -> bool:
    """Whether a value can be presented as a department-level research unit."""
    if not name:
        return False
    if canonical_department(name):
        return True
    if is_administrative_office(name) or is_college_name(name):
        return False
    if looks_like_title(name):
        return False
    return bool(_UNIT_RE.search(department_key(name)))


def department_from_url(url: str | None) -> tuple[str, str, str] | None:
    """Identify the official directory a crawled URL belongs to.

    Used when the page text has no usable department and the run has no
    configured source. Matches the catalog path slug (``/math/directory``) or
    the department code as a host label (``cs.odu.edu``).
    """
    parsed = urlparse(str(url or ""))
    if "odu.edu" not in parsed.netloc.lower():
        return None

    path_key = department_key(parsed.path)
    host_labels = {part for part in re.split(r"[^a-z0-9]+", parsed.netloc.lower()) if part}

    best: tuple[int, tuple[str, str, str]] | None = None
    for source in DIRECTORY_SOURCES:
        segments = [part for part in urlparse(source.url).path.split("/") if part]
        if segments and segments[-1] == "directory":
            segments = segments[:-1]
        slug = segments[-1] if segments else ""
        slug_key = department_key(slug)

        matched = False
        if slug_key and re.search(rf"(^| ){re.escape(slug_key)}( |$)", path_key):
            matched = True
        elif source.code and source.code.lower() in host_labels:
            matched = True

        if not matched:
            continue
        score = len(slug_key) + (100 if slug_key else 0)
        candidate = (source.department, source.college, source.code)
        if best is None or score > best[0]:
            best = (score, candidate)
    return best[1] if best else None


def _get_or_create(name: str, college: str = "", code: str = ""):
    from research.models import Department

    department = Department.objects.filter(name__iexact=name).first()
    if department is None:
        department = Department.objects.create(name=name[:200], college=college[:200], code=code[:20])
    elif college and not department.college:
        department.college = college[:200]
        department.save(update_fields=["college"])
    return department


def resolve_department(
    raw_name: str | None,
    *,
    source_department: str | None = None,
    source_college: str = "",
    scan_url: str | None = None,
):
    """Return the Department a scraped person belongs to, or ``None``.

    Priority:
    1. The scraped value, if it names a real department/school/center.
    2. The department of the directory that was actually crawled.
    3. The official directory identified from the scan URL.
    4. ``None`` — never invent a department from a title or office.
    """
    raw = str(raw_name or "").strip()
    if raw:
        canonical = canonical_department(raw)
        if canonical:
            return _get_or_create(*canonical)
        if is_department_unit(raw):
            return _get_or_create(raw, source_college)

    resolved_url = department_from_url(scan_url)
    for candidate, college in (
        (source_department, source_college),
        (resolved_url[0] if resolved_url else None, resolved_url[1] if resolved_url else ""),
    ):
        if not candidate:
            continue
        canonical = canonical_department(candidate)
        if canonical:
            return _get_or_create(*canonical)
        if is_department_unit(candidate):
            return _get_or_create(candidate, college)
    return None
