"""Official ODU directories the scraper should crawl.

The list is grouped by college so scraped professors can be organized by
college and department. Some library units share one staff directory page, so
they are crawled once instead of once per unit.
"""

from __future__ import annotations

from dataclasses import dataclass, field

BATTEN = "Batten College of Engineering and Technology"
ARTS_LETTERS = "College of Arts and Letters"
SCIENCES = "College of Sciences"
DARDEN = "Darden College of Education and Professional Studies"
INTERDISCIPLINARY = "Interdisciplinary Schools"
STROME = "Strome College of Business"
LIBRARIES = "University Libraries"


@dataclass(frozen=True)
class DirectorySource:
    college: str
    department: str
    url: str
    code: str = ""
    kind: str = "department"
    notes: str = ""
    extra_units: tuple[str, ...] = field(default_factory=tuple)


DIRECTORY_SOURCES: tuple[DirectorySource, ...] = (
    # ---- Batten College of Engineering and Technology --------------------
    DirectorySource(
        BATTEN,
        "Civil and Environmental Engineering",
        "https://www.odu.edu/civil-environmental-engineering/directory",
        "CEE",
    ),
    DirectorySource(
        BATTEN,
        "Electrical and Computer Engineering",
        "https://www.odu.edu/electrical-computer-engineering/directory",
        "ECE",
    ),
    DirectorySource(
        BATTEN,
        "Engineering Management and Systems Engineering",
        "https://www.odu.edu/engineering-management-systems-engineering/directory",
        "EMSE",
    ),
    DirectorySource(
        BATTEN,
        "Engineering Technology",
        "https://www.odu.edu/engineering-technology/directory",
        "ENGT",
    ),
    DirectorySource(
        BATTEN,
        "Mechanical and Aerospace Engineering",
        "https://www.odu.edu/mechanical-aerospace-engineering/directory",
        "MAE",
    ),
    DirectorySource(
        BATTEN,
        "Center for Bioelectronics",
        "https://www.odu.edu/center-bioelectronics",
        "BIOE",
        kind="research_center",
        notes=(
            "No separate directory page; this is the center's research page. Inspect for "
            "faculty, researchers, labs and research information. A person is only created "
            "when their title is an eligible rank."
        ),
    ),
    # ---- College of Arts and Letters --------------------------------------
    DirectorySource(ARTS_LETTERS, "Art", "https://www.odu.edu/art/directory", "ART"),
    DirectorySource(
        ARTS_LETTERS,
        "Communication and Theatre Arts",
        "https://www.odu.edu/commtheatre/directory",
        "COMM",
    ),
    DirectorySource(ARTS_LETTERS, "English", "https://www.odu.edu/english/directory", "ENGL"),
    DirectorySource(
        ARTS_LETTERS, "History", "https://www.odu.edu/historydept/directory", "HIST"
    ),
    DirectorySource(
        ARTS_LETTERS,
        "F. Ludwig Diehn School of Music",
        "https://www.odu.edu/music/directory",
        "MUSC",
    ),
    DirectorySource(
        ARTS_LETTERS,
        "Philosophy and Religious Studies",
        "https://www.odu.edu/philosophy/directory",
        "PHIL",
    ),
    DirectorySource(
        ARTS_LETTERS,
        "Political Science and Geography",
        "https://www.odu.edu/pols-geog/directory",
        "POLS",
    ),
    DirectorySource(
        ARTS_LETTERS,
        "Sociology and Criminal Justice",
        "https://www.odu.edu/sociology/directory",
        "SOC",
    ),
    DirectorySource(
        ARTS_LETTERS,
        "Women and Gender Studies",
        "https://www.odu.edu/womens-gender-studies/directory",
        "WGS",
    ),
    DirectorySource(
        ARTS_LETTERS,
        "World Languages and Cultures",
        "https://www.odu.edu/languages/directory",
        "WLC",
    ),
    # ---- College of Sciences ---------------------------------------------
    DirectorySource(
        SCIENCES,
        "Biological Sciences",
        "https://www.odu.edu/biological-sciences/directory",
        "BIOL",
    ),
    DirectorySource(
        SCIENCES,
        "Chemistry and Biochemistry",
        "https://www.odu.edu/chemistry/directory",
        "CHEM",
    ),
    DirectorySource(
        SCIENCES,
        "Computer Science",
        "https://www.odu.edu/computer-science/directory",
        "CS",
    ),
    DirectorySource(
        SCIENCES,
        "Mathematics and Statistics",
        "https://www.odu.edu/math/directory",
        "MATH",
    ),
    DirectorySource(
        SCIENCES,
        "Ocean and Earth Sciences",
        "https://www.odu.edu/ocean-earth-sciences/directory",
        "OEAS",
    ),
    DirectorySource(SCIENCES, "Physics", "https://www.odu.edu/physics/directory", "PHYS"),
    DirectorySource(
        SCIENCES, "Psychology", "https://www.odu.edu/psychology/directory", "PSYC"
    ),
    # ---- Darden College ---------------------------------------------------
    DirectorySource(
        DARDEN,
        "Counseling and Human Services",
        "https://www.odu.edu/counseling-human-services/directory",
        "CHS",
    ),
    DirectorySource(
        DARDEN,
        "Educational Leadership and Workforce Development",
        "https://www.odu.edu/educational-foundations-leadership/directory",
        "ELWD",
    ),
    DirectorySource(
        DARDEN,
        "Human Movement Studies and Special Education",
        "https://www.odu.edu/human-movement/directory",
        "HMSE",
    ),
    DirectorySource(
        DARDEN,
        "STEM Education and Professional Studies",
        "https://www.odu.edu/stemps/directory",
        "STEMPS",
    ),
    DirectorySource(
        DARDEN, "Teaching and Learning", "https://www.odu.edu/teaching/directory", "TL"
    ),
    DirectorySource(
        DARDEN,
        "Center for Educational Partnerships",
        "https://www.odu.edu/tcep/directory",
        "TCEP",
    ),
    # ---- Interdisciplinary schools ---------------------------------------
    DirectorySource(
        INTERDISCIPLINARY,
        "School of Cybersecurity",
        "https://www.odu.edu/cyber/directory",
        "CYBER",
    ),
    DirectorySource(
        INTERDISCIPLINARY,
        "School of Data Science",
        "https://www.odu.edu/datascience/directory",
        "DS",
    ),
    DirectorySource(
        INTERDISCIPLINARY,
        "School of Supply Chain, Logistics, and Maritime Operations",
        "https://www.odu.edu/supply-chain-logistics-maritime/directory",
        "SCLM",
    ),
    # ---- Strome College of Business --------------------------------------
    DirectorySource(
        STROME,
        "Economics",
        "https://www.odu.edu/business/departments/economics/directory",
        "ECON",
    ),
    DirectorySource(
        STROME, "Finance", "https://www.odu.edu/finance/directory", "FIN"
    ),
    DirectorySource(
        STROME,
        "Information Technology and Decision Sciences",
        "https://www.odu.edu/information-technology-decision-sciences/directory",
        "ITDS",
    ),
    DirectorySource(
        STROME,
        "Management",
        "https://www.odu.edu/business/departments/management/directory",
        "MGMT",
    ),
    DirectorySource(
        STROME,
        "Marketing",
        "https://www.odu.edu/marketing-department/directory",
        "MKTG",
    ),
    DirectorySource(
        STROME, "School of Accountancy", "https://www.odu.edu/accountancy/directory", "ACCT"
    ),
    DirectorySource(
        STROME,
        "School of Public Service",
        "https://www.odu.edu/public-service/directory",
        "PS",
    ),
    # ---- University Libraries --------------------------------------------
    # Each library unit is recorded, but units sharing a URL crawl the page once.
    DirectorySource(
        LIBRARIES,
        "Brickell Medical Sciences Library",
        "https://guides.lib.odu.edu/bmsl/staff",
        "BMSL",
        kind="library_staff",
        notes="Staff directory. Only people with an eligible professor rank are included.",
    ),
    DirectorySource(
        LIBRARIES,
        "Learning Commons and Branch Libraries",
        "https://www.odu.edu/library/directory",
        "LIB",
        kind="library_staff",
        notes="Staff directory. Only people with an eligible professor rank are included.",
        extra_units=(
            "Libraries Education and Assessment",
            "Libraries Engagement",
            "Research and Scholarly Communication",
            "Resource Description and Maintenance",
            "Resource Fulfillment",
            "Special Collections and University Archives",
            "Systems Development",
        ),
    ),
)


def unique_sources() -> list[DirectorySource]:
    """Collapse entries that share a URL so each page is crawled once."""
    seen: dict[str, DirectorySource] = {}
    for source in DIRECTORY_SOURCES:
        key = source.url.rstrip("/").lower()
        if key not in seen:
            seen[key] = source
    return list(seen.values())


def department_names() -> list[tuple[str, str, str]]:
    """(college, department, code) for every directory unit, de-duplicated."""
    seen: set[str] = set()
    rows: list[tuple[str, str, str]] = []
    for source in DIRECTORY_SOURCES:
        if source.department in seen:
            continue
        seen.add(source.department)
        rows.append((source.college, source.department, source.code))
    return rows


def source_name(source: DirectorySource) -> str:
    if source.extra_units:
        return f"{source.department} (+{len(source.extra_units)} library units)"
    return source.department


def source_notes(source: DirectorySource) -> str:
    parts = [f"{source.college} · ODU directory"]
    if source.notes:
        parts.append(source.notes)
    if source.extra_units:
        parts.append("Also covers: " + ", ".join(source.extra_units))
    return " — ".join(parts)[:300]
