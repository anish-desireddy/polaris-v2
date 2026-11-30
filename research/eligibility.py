"""Faculty rank eligibility rules for scraped directory entries.

Only people who hold a professor or research-professor appointment become
professor records. Titles that are missing or ambiguous are *not* guessed: they
are sent to the manual review queue instead.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

ELIGIBLE = "eligible"
INELIGIBLE = "ineligible"
AMBIGUOUS = "ambiguous"

# Titles that disqualify a person even if the word "professor" appears nearby.
_INELIGIBLE_PATTERNS = (
    r"\badjunct\b",
    r"\blecturer\b",
    r"\binstructor\b",
    r"\bteaching assistant\b",
    r"\bgraduate assistant\b",
    r"\bresearch assistant\b(?! professor)",
    r"\bpostdoctoral\b",
    r"\bpost-doc\b",
    r"\blibrarian\b",
    r"\blibrary assistant\b",
    r"\barchivist\b",
    r"\bspecialist\b",
    r"\bcoordinator\b",
    r"\badvisor\b",
    r"\badministrative\b",
    r"\bsecretary\b",
    r"\btechnician\b",
    r"\bmanager\b",
    r"\bstaff assistant\b",
    r"\boffice assistant\b",
    r"\bprogram assistant\b",
    r"\bstudent worker\b",
)

# Research-professor titles are checked before the plain ranks because
# "research assistant professor" also contains "assistant professor".
_RESEARCH_PROFESSOR_PATTERNS = (
    ("research assistant professor", "Research Assistant Professor"),
    ("research associate professor", "Research Associate Professor"),
    ("research professor", "Research Professor"),
)

_RANK_PATTERNS = (
    ("assistant professor", "Assistant Professor"),
    ("teaching associate professor", "Teaching Associate Professor"),
    ("associate teaching professor", "Associate Teaching Professor"),
    ("associate professor", "Associate Professor"),
    ("teaching professor", "Teaching Professor"),
    ("distinguished professor", "Distinguished Professor"),
    ("university professor", "University Professor"),
    ("professor", "Professor"),
)

# These titles are not auto-included even though some contain "professor".
_AMBIGUOUS_TITLE_PATTERNS = (
    (r"\bvisiting\b", "visiting appointment"),
    (r"\bprofessor of practice\b", "professor of practice"),
    (r"\bclinical\b", "clinical appointment"),
    (r"^research scientist\b", "research scientist without a professor rank"),
)

_EMERITUS_RE = re.compile(r"\bemerit(?:us|a)\b", re.I)


_ADMIN_COMPOUND_RE = re.compile(
    r"\b(associate\s+dean|assistant\s+dean|dean|department\s+chair|chair|provost|director|vice\s+president)\b",
    re.I,
)
_ENDOWED_CHAIR_RE = re.compile(r"\b(?:endowed|named|distinguished)\s+chair\b", re.I)


@dataclass(frozen=True)
class TitleVerdict:
    kind: str
    rank: str
    title: str
    reason: str
    admin_title: str = ""

    @property
    def eligible(self) -> bool:
        return self.kind == ELIGIBLE


def _extract_admin_title(title: str) -> str:
    """Return an administrative role only when it is separate from the rank.

    "Professor and Chair" -> Chair; "Professor & Richard F. Barry Endowed
    Chair" -> empty because an endowed chair is an honor, not administration.
    """
    parts = [
        part.strip(" •·-–—,;")
        for part in re.split(r"\s*(?:,|;|&|\band\b|/)\s*", title, flags=re.I)
        if part.strip(" •·-–—,;")
    ]
    found: list[str] = []
    for part in parts:
        if _ENDOWED_CHAIR_RE.search(part):
            continue
        match = _ADMIN_COMPOUND_RE.search(part)
        if match:
            # Keep "Director of Undergraduate Studies" together when it is a
            # standalone segment, but do not swallow the faculty rank.
            value = part[:160].strip()
            if not re.search(
                r"\b(?:assistant|associate|teaching|research|distinguished|"
                r"university)?\s*professor\b",
                value,
                re.I,
            ):
                found.append(value)
            else:
                found.append(match.group(0).title())
    return "; ".join(dict.fromkeys(found))[:200]


def normalize_title(value: str | None) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip(" •·-–—,;")
    return text


def is_emeritus_title(raw_title: str | None) -> bool:
    return bool(_EMERITUS_RE.search(normalize_title(raw_title)))


def classify_title(raw_title: str | None) -> TitleVerdict:
    """Classify a scraped academic title.

    ``eligible``  -> create/update a professor record with the matched rank.
    ``ineligible``-> silently excluded (listed ranks are intentionally ignored).
    ``ambiguous`` -> never auto-included; queued for manual review.
    """
    title = normalize_title(raw_title)
    low = title.lower()
    if not low:
        return TitleVerdict(AMBIGUOUS, "", "", "No academic title was published")

    for pattern in _INELIGIBLE_PATTERNS:
        if re.search(pattern, low):
            return TitleVerdict(
                INELIGIBLE, "", title, f"Title '{title}' is not an eligible faculty rank"
            )

    # Visiting, clinical, and practice appointments remain manual-review even
    # when an administrative role is present. Research Scientist without a
    # professor rank is also review-only.
    for pattern, label in _AMBIGUOUS_TITLE_PATTERNS:
        if re.search(pattern, low):
            return TitleVerdict(
                AMBIGUOUS,
                "",
                title,
                f"Title '{title}' contains a {label}; verify the rank manually",
            )

    admin_title = _extract_admin_title(title)

    # ODU sometimes publishes "Prof," as the rank abbreviation. The title is
    # eligible; a separate administrative role is stored rather than making the
    # rank ambiguous.
    if re.match(r"^prof(?:essor)?\b\s*[,.;:]", low):
        return TitleVerdict(ELIGIBLE, "Professor", title, "", admin_title)

    for pattern, rank in _RESEARCH_PROFESSOR_PATTERNS:
        if pattern in low:
            return TitleVerdict(ELIGIBLE, rank, title, "", admin_title)

    for pattern, rank in _RANK_PATTERNS:
        if re.search(rf"\b{re.escape(pattern)}\b", low):
            return TitleVerdict(ELIGIBLE, rank, title, "", admin_title)

    if admin_title:
        return TitleVerdict(
            AMBIGUOUS,
            "",
            title,
            f"Title '{title}' names an administrative role but no faculty rank",
        )

    return TitleVerdict(
        AMBIGUOUS,
        "",
        title,
        f"Title '{title}' does not state an eligible professor rank",
    )
