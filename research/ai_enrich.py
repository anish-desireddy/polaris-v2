"""Grounded AI enrichment for research profiles and opportunities.

Everything here uses text that is already stored in the database: the profile's
research section, research-link page excerpts, listed interests/technologies,
and the scraper's evidence quotes. Nothing is re-crawled.

Design rules:

* The scraped fields on :class:`~research.models.Professor` are never written.
  Generated prose lives in :class:`~research.models.AIResearchSummary`.
* Every claim must be anchored to a verbatim quote. Quotes the model returns
  that do not appear in the supplied sources are discarded, and a response
  without any valid quote is rejected (status ``failed``).
* Opportunity classification only becomes ``confirmed_opening`` when a strong
  recruitment statement is present verbatim in the evidence. Active research
  alone is never treated as recruiting.
* Manually edited or professor-created opportunities are never touched.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from research.ai import ollama_generate
from research.models import (
    AIResearchSummary,
    Professor,
    ResearchLink,
    ResearchOpportunity,
)

logger = logging.getLogger("research.ai_enrich")

PROMPT_VERSION = "2026-11-27.1"
MIN_SOURCE_CHARS = 200
MAX_EVIDENCE_CHARS = 7000

STATUS = ResearchOpportunity.Status

# Statements that explicitly advertise a position or invite applications.
# Research activity alone never matches these.
STRONG_RECRUITMENT = re.compile(
    r"\b(?:now\s+)?(?:accepting|recruiting|(?<!-)seeking|looking\s+for|hiring)\b"
    r"[^.!?]{0,70}"
    r"\b(?:students?|undergrad\w*|applicants?|applications?|assistants?|interns?|positions?|openings?)\b"
    r"|\b(?:open|available)\s+(?:research\s+)?(?:positions?|openings?|slots?)\b"
    r"|\bapplications?\s+(?:are\s+)?(?:welcome|open|being\s+accepted)\b"
    r"|\bresearch\s+assistantship\b",
    re.IGNORECASE,
)
# A recruitment phrase is not an opening when it is negated or when the only
# hit is a grant/award title that happens to contain the words "students" or
# "undergraduate research opportunities".
_NEGATIVE_RECRUITMENT = re.compile(
    r"\b(?:not|no\s+longer|never)\b[^.!?]{0,40}"
    r"\b(?:accepting|recruiting|hiring|seeking|looking\s+for|taking|considering)\b",
    re.IGNORECASE,
)
_GRANT_CONTEXT = re.compile(
    r"\$\s?[\d,]{3,}|\bREU\s+Site\b|\b(?:grant|award|awarded|funding)\b",
    re.IGNORECASE,
)
_POSITION_CUE = re.compile(
    r"\b(?:research\s+assistant|assistantship|position|opening|application|apply)\b"
    r"|\bapplications?\s+(?:are\s+)?(?:welcome|open|being\s+accepted)\b",
    re.IGNORECASE,
)
# Publication and conference titles can contain "seeking ... students" without
# advertising anything.
_PUBLICATION_CONTEXT = re.compile(
    r"\b(?:poster|oral\s+presentation|conference|symposium|journal)\b",
    re.IGNORECASE,
)


def is_recruitment_quote(text: str) -> bool:
    """True only for a positive, non-grant recruitment statement."""
    if (
        not STRONG_RECRUITMENT.search(text)
        or _NEGATIVE_RECRUITMENT.search(text)
        or _PUBLICATION_CONTEXT.search(text)
    ):
        return False
    if _GRANT_CONTEXT.search(text) and not re.search(
        r"\b(?:accepting|recruiting|hiring)\b", text, re.IGNORECASE
    ):
        return False
    return True

# Compensation and deadlines are only copied when the source uses the word.
# A grant amount or project period is not a student stipend or an application
# deadline.
_COMPENSATION_CUE = re.compile(
    r"\b(stipend|paid|salary|hourly|per\s+hour|course\s+credit|academic\s+credit|"
    r"unpaid|volunteer|negotiable)\b",
    re.IGNORECASE,
)
_DEADLINE_CUE = re.compile(
    r"\b(deadline|apply\s+by|applications?\s+due|due\s+date|closing\s+date|"
    r"closes?\s+on|last\s+date)\b",
    re.IGNORECASE,
)

_LINK_PRIORITY = {
    ResearchLink.LinkType.LAB: 0,
    ResearchLink.LinkType.RESEARCH_PAGE: 1,
    ResearchLink.LinkType.PERSONAL_SITE: 2,
    ResearchLink.LinkType.PUBLICATIONS: 3,
    ResearchLink.LinkType.OTHER: 4,
}

_TRANSLATION = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2013": "-",
        "\u2014": "-",
        "\u00a0": " ",
    }
)

_STOPWORDS = {
    "their",
    "there",
    "these",
    "those",
    "which",
    "using",
    "based",
    "research",
    "studies",
    "study",
    "students",
    "student",
    "between",
    "through",
    "including",
    "within",
    "other",
    "about",
    "professor",
    "department",
    "university",
}


_NAV_PHRASES = (
    "skip to main content",
    "helpful links",
    "future students",
    "request info",
    "visit campus",
    "apply now",
    "quick links",
    "back to top",
    "undergraduate admissions",
    "graduate admissions",
    "explore programs",
    "academic programs",
    "colleges & schools",
    "give to odu",
    "current students",
    "faculty & staff",
    "parents & families",
    "military students",
)

_NAV_TOKENS = set(
    "apply visit admissions academics programs undergraduate graduate colleges schools "
    "alumni give myodu info current faculty staff students parents families military "
    "menu search home directory".split()
)

_UNIT_NAME = re.compile(
    r"\b(school|college|department|university|division|office|faculty)\b", re.IGNORECASE
)
_LAB_NAME = re.compile(
    r"\b(lab|laboratory|group|center|centre|institute|consortium|initiative|program)\b",
    re.IGNORECASE,
)
_GRADUATE_CUE = re.compile(
    r"\b(ph\.?d|doctoral|doctorate|graduate\s+students?|master'?s?|ms\s+in|m\.s\.\s+in)\b",
    re.IGNORECASE,
)
_UNDERGRADUATE_CUE = re.compile(
    r"\b(undergraduate|undergrad|bachelor|reu|freshman|sophomore)\b", re.IGNORECASE
)


def is_boilerplate(text: str) -> bool:
    """True for navigation/menu text scraped from a page header or footer."""
    low = normalize(text)
    if not low:
        return True
    if sum(1 for phrase in _NAV_PHRASES if phrase in low) >= 2:
        return True
    tokens = re.findall(r"[a-z]+", low)
    if len(tokens) >= 20:
        nav_ratio = sum(1 for token in tokens if token in _NAV_TOKENS) / len(tokens)
        if nav_ratio >= 0.28:
            return True
    return False


def normalize(text: Any) -> str:
    """Lowercase, collapse whitespace and standardize quotes/dashes."""
    value = str(text or "").translate(_TRANSLATION)
    return re.sub(r"\s+", " ", value).strip().lower()


def _clean(text: Any, limit: int = 4000) -> str:
    value = re.sub(r"\s+", " ", str(text or "")).strip()
    return value[:limit]


def quote_supported(quote: str, corpus: str, *, minimum: int = 18) -> bool:
    """True when the quote appears verbatim (ignoring case/whitespace)."""
    candidate = normalize(quote).strip(" \"'")
    return len(candidate) >= minimum and candidate in corpus


def usable_quote(quote: str, corpus: str) -> bool:
    """A quote that is both verbatim and actual prose (not a menu or title)."""
    words = quote.split()
    return (
        len(words) >= 6
        and quote_supported(quote, corpus)
        and not is_boilerplate(quote)
    )


def phrase_supported(value: str, corpus: str) -> bool:
    """Weaker check for extracted phrases.

    Accepts an exact substring, or a phrase whose meaningful words all appear
    in the source text. This blocks invented skills while tolerating the small
    rewordings a summarizer naturally makes.
    """
    candidate = normalize(value)
    if len(candidate) < 3:
        return False
    if candidate in corpus:
        return True
    tokens = [
        token
        for token in re.findall(r"[a-z0-9]{5,}", candidate)
        if token not in _STOPWORDS
    ]
    return bool(tokens) and all(token in corpus for token in tokens)


def _extract_json(raw: str | None) -> dict | None:
    if not raw:
        return None
    text = raw.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        payload = json.loads(text[start : end + 1])
    except (json.JSONDecodeError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def _string_list(value: Any, limit: int = 8) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return []
    items: list[str] = []
    seen: set[str] = set()
    for entry in value:
        if isinstance(entry, dict):
            entry = entry.get("text") or entry.get("name") or ""
        text = _clean(entry, 160).strip(" .,;:-")
        if len(text) < 2:
            continue
        key = text.lower()
        if key in seen:
            continue
        seen.add(key)
        items.append(text)
        if len(items) >= limit:
            break
    return items


def build_evidence(professor: Professor, max_chars: int = MAX_EVIDENCE_CHARS) -> list[dict]:
    """Collect stored, public source text for one professor.

    Returned blocks carry the URL the text came from so a generated sentence can
    always be traced back to a page. No network request is made.
    """
    profile_url = professor.profile_url or (
        (professor.source_urls or [""])[0] if professor.source_urls else ""
    )
    blocks: list[dict] = []
    seen: set[str] = set()

    def add(text: Any, url: str, title: str, limit: int) -> None:
        value = _clean(text, limit)
        if len(value) < 40 or is_boilerplate(value):
            return
        key = normalize(value)[:180]
        if key in seen:
            return
        seen.add(key)
        blocks.append(
            {"url": (url or profile_url)[:500], "page_title": _clean(title, 300), "text": value}
        )

    add(
        professor.research_section_text,
        profile_url,
        "Research section on the faculty profile",
        2200,
    )
    if professor.research_summary and not professor.summary_is_ai:
        add(professor.research_summary, profile_url, "Imported research summary", 1600)
    add(professor.research_interests, profile_url, "Listed research interests", 900)
    add(professor.research_areas, profile_url, "Listed research areas", 900)
    add(professor.technologies, profile_url, "Listed technologies and methods", 900)
    add(professor.methods, profile_url, "Listed methods", 700)
    add(professor.lab_mention_no_url, profile_url, "Laboratory mention", 700)
    if professor.lab_name:
        add(
            f"Laboratory or research group named on the profile: {professor.lab_name}.",
            profile_url,
            "Laboratory name",
            400,
        )

    links = sorted(
        professor.research_links.all(),
        key=lambda link: (_LINK_PRIORITY.get(link.link_type, 9), link.url),
    )
    for link in links:
        if not link.is_active or not link.page_excerpt:
            continue
        add(
            link.page_excerpt,
            link.url,
            link.page_title or link.anchor_text or "Linked research page",
            1400,
        )
        if sum(len(block["text"]) for block in blocks) >= max_chars:
            break

    # Respect the character budget; the first blocks are the most reliable.
    trimmed: list[dict] = []
    used = 0
    for block in blocks:
        remaining = max_chars - used
        if remaining < 200:
            break
        text = block["text"][:remaining]
        trimmed.append({**block, "text": text})
        used += len(text)
    return trimmed


def _prompt_block(sources: list[dict]) -> str:
    return "\n\n".join(
        f"[{index}] URL: {item['url'] or 'not recorded'}\n"
        f"LABEL: {item['page_title'] or 'public page'}\n"
        f"TEXT: {item['text']}"
        for index, item in enumerate(sources, start=1)
    )


SUMMARY_PROMPT = """You write a factual research summary for an undergraduate research discovery site.

Use ONLY the SOURCES below. Do not use outside knowledge, do not infer awards,
degrees, funding, or interests that are not written there. If a field is not
supported, return an empty string or an empty list.

Return one JSON object with this exact shape:
{{
  "summary": "2-4 plain sentences (max 110 words) explaining what this person researches, grounded in the sources",
  "research_areas": ["3-8 short noun phrases supported by the sources"],
  "technologies": ["named tools, instruments, software, datasets or platforms"],
  "methods": ["named methods or techniques"],
  "laboratories": ["lab, center or research group names that appear in the sources"],
  "undergraduate_connections": [
    {{"text": "a concrete way an undergraduate could contribute, only if supported by a source", "quote": "verbatim supporting quote"}}
  ],
  "evidence": [{{"url": "one of the URLs below", "quote": "verbatim quote, 15-300 characters"}}]
}}

Rules for undergraduate_connections: include an item only when the sources
show undergraduate involvement, student projects, REU participation, or tasks a
student could realistically do in that documented research. Never write
"students can..." unless the source supports it. Return [] otherwise.

Every non-empty field must be backed by a quote in "evidence". Quotes must be
copied exactly from SOURCES. Do not invent URLs.

SOURCES:
{sources}
"""

CLASSIFY_PROMPT = """You classify whether a professor's public pages advertise an undergraduate research opening.

Choose exactly one classification:
- "confirmed_opening": the sources contain an explicit statement that the professor is accepting students, recruiting, advertising a position, or inviting applications. Research activity alone is NOT enough.
- "potential": documented research projects or activity that could involve undergraduates, but no explicit recruitment.
- "general_profile": only general research/profile information, no project-level or recruitment detail.
- "needs_review": too little text, conflicting statements, or the evidence is too ambiguous to classify.

Rules:
- Never upgrade to "confirmed_opening" from job titles, active research, publications, or "professor of X".
- Put a verbatim recruitment statement in "recruitment_quote" for confirmed_opening; leave it "" otherwise.
- Extract a field only when the source states it explicitly. Missing information must stay missing: use "" or [] — never guess.
- Copy "deadline" and "compensation" exactly as written, or leave them "".
- Every quote must be copied exactly from SOURCES and use one of the listed URLs.

Return one JSON object:
{{
  "classification": "confirmed_opening|potential|general_profile|needs_review",
  "rationale": "one or two sentences citing what the evidence does and does not show",
  "recruitment_quote": "verbatim quote or empty",
  "project_description": "explicit project description or empty",
  "required_skills": ["skills the source requires"],
  "preferred_experience": "explicit preferred experience or empty",
  "student_eligibility": "explicit eligibility (major, year, GPA) or empty",
  "application_instructions": "explicit how-to-apply text or empty",
  "deadline": "explicit deadline text or empty",
  "compensation": "explicit pay/stipend/credit text or empty",
  "evidence": [{{"url": "one of the URLs below", "quote": "verbatim quote"}}]
}}

SOURCES:
{sources}
"""


def find_recruitment_quotes(sources: list[dict], limit: int = 4) -> list[dict]:
    """Deterministically locate explicit recruitment statements in the sources.

    This is the authority for ``confirmed_opening``: the model can propose the
    category, but a sentence has to be present in the stored text.
    """
    found: list[dict] = []
    seen: set[str] = set()
    for source in sources:
        segments = re.split(r"(?<=[.!?])\s+|\s*//\s*|\n+", source["text"])
        for segment in segments:
            quote = _clean(segment, 320)
            if len(quote) < 12 or len(quote.split()) < 4:
                continue
            if not is_recruitment_quote(quote) or is_boilerplate(quote):
                continue
            key = normalize(quote)
            if key in seen:
                continue
            seen.add(key)
            found.append(
                {
                    "url": source["url"],
                    "quote": quote,
                    "page_title": source["page_title"],
                }
            )
            if len(found) >= limit:
                return found
    return found


def _save_summary(
    professor: Professor,
    *,
    status: str,
    model: str,
    error: str = "",
    summary: str = "",
    areas: list[str] | None = None,
    technologies: list[str] | None = None,
    methods: list[str] | None = None,
    laboratories: list[str] | None = None,
    undergraduate: list[dict] | None = None,
    evidence: list[dict] | None = None,
    source_chars: int = 0,
) -> AIResearchSummary:
    obj, _ = AIResearchSummary.objects.update_or_create(
        professor=professor,
        defaults={
            "summary": summary,
            "research_areas": areas or [],
            "technologies": technologies or [],
            "methods": methods or [],
            "laboratories": laboratories or [],
            "undergraduate_connections": undergraduate or [],
            "evidence": evidence or [],
            "source_character_count": source_chars,
            "model_name": model,
            "prompt_version": PROMPT_VERSION,
            "status": status,
            "error": error[:4000],
            "generated_at": timezone.now() if status == AIResearchSummary.Status.COMPLETE else None,
        },
    )
    return obj


def summarize_professor(
    professor: Professor,
    *,
    model: str | None = None,
    timeout: float = 180,
) -> AIResearchSummary:
    """Generate one grounded summary. Never raises for a normal LLM failure."""
    model = model or settings.OLLAMA_MODEL
    sources = build_evidence(professor)
    char_count = sum(len(item["text"]) for item in sources)
    if char_count < MIN_SOURCE_CHARS:
        return _save_summary(
            professor,
            status=AIResearchSummary.Status.SKIPPED,
            model=model,
            error=(
                f"Not enough public research text to summarize "
                f"({char_count} characters; minimum {MIN_SOURCE_CHARS})."
            ),
            source_chars=char_count,
        )

    raw = ollama_generate(
        SUMMARY_PROMPT.format(sources=_prompt_block(sources)),
        timeout=timeout,
        json_format=True,
        num_predict=900,
        temperature=0.1,
        model=model,
    )
    data = _extract_json(raw)
    if data is None:
        return _save_summary(
            professor,
            status=AIResearchSummary.Status.FAILED,
            model=model,
            error="The model did not return valid JSON.",
            source_chars=char_count,
        )

    corpus = normalize(" ".join(item["text"] for item in sources))
    allowed_urls = {item["url"] for item in sources if item["url"]}
    evidence = []
    for item in data.get("evidence") or []:
        if not isinstance(item, dict):
            continue
        quote = _clean(item.get("quote"), 320)
        if not usable_quote(quote, corpus):
            continue
        url = _clean(item.get("url"), 500)
        evidence.append(
            {
                "url": url if url in allowed_urls else (sources[0]["url"] if sources else ""),
                "quote": quote,
                "page_title": "",
            }
        )
    if not evidence:
        return _save_summary(
            professor,
            status=AIResearchSummary.Status.FAILED,
            model=model,
            error="Grounding check failed: no returned quote appears verbatim in the sources.",
            source_chars=char_count,
        )

    summary = _clean(data.get("summary"), 1200)
    if len(summary.split()) < 8:
        return _save_summary(
            professor,
            status=AIResearchSummary.Status.FAILED,
            model=model,
            error="The model returned an empty or unusably short summary.",
            source_chars=char_count,
        )

    def grounded(values: Any, limit: int = 8) -> list[str]:
        return [
            term
            for term in _string_list(values, limit)
            if phrase_supported(term, corpus) or normalize(term) in corpus
        ][:limit]

    undergraduate = []
    for item in data.get("undergraduate_connections") or []:
        if isinstance(item, str):
            item = {"text": item, "quote": item}
        if not isinstance(item, dict):
            continue
        text = _clean(item.get("text"), 300)
        quote = _clean(item.get("quote"), 320)
        if text and usable_quote(quote, corpus):
            undergraduate.append({"text": text, "quote": quote})
        if len(undergraduate) >= 4:
            break

    return _save_summary(
        professor,
        status=AIResearchSummary.Status.COMPLETE,
        model=model,
        summary=summary,
        areas=grounded(data.get("research_areas")),
        technologies=grounded(data.get("technologies")),
        methods=grounded(data.get("methods")),
        laboratories=[
            term
            for term in _string_list(data.get("laboratories"), 4)
            if normalize(term) in corpus
            and _LAB_NAME.search(term)
            and not _UNIT_NAME.search(term)
            and not (
                professor.department
                and normalize(term) == normalize(professor.department.name)
            )
        ],
        undergraduate=undergraduate,
        evidence=evidence[:6],
        source_chars=char_count,
    )


def _compensation_choice(text: str) -> str:
    low = normalize(text)
    if not low:
        return ""
    if "stipend" in low:
        return ResearchOpportunity.Compensation.STIPEND
    if "course credit" in low or "academic credit" in low:
        return ResearchOpportunity.Compensation.COURSE_CREDIT
    if "unpaid" in low or "volunteer" in low:
        return ResearchOpportunity.Compensation.UNPAID
    if re.search(r"\bpaid\b|\bsalary\b|\bhourly\b|\$", low):
        return ResearchOpportunity.Compensation.PAID
    if "negotiable" in low:
        return ResearchOpportunity.Compensation.NEGOTIABLE
    return ""


def _opportunity_sources(opportunity: ResearchOpportunity) -> tuple[list[dict], str]:
    professor = opportunity.professor
    sources = build_evidence(professor, max_chars=5000)
    url = opportunity.source_url or professor.profile_url or ""
    extra = [
        ("Existing project description", opportunity.description),
        ("Existing requirements", opportunity.requirements),
        ("Existing application instructions", opportunity.application_instructions),
    ]
    for label, text in extra:
        value = _clean(text, 1200)
        if len(value) >= 40:
            sources.append({"url": url, "page_title": label, "text": value})
    for item in opportunity.evidence or []:
        if not isinstance(item, dict):
            continue
        quote = _clean(item.get("quote"), 1000)
        if len(quote) >= 40:
            sources.append(
                {
                    "url": _clean(item.get("url"), 500) or url,
                    "page_title": _clean(item.get("page_title"), 200) or "Scraper evidence",
                    "text": quote,
                }
            )
    corpus = normalize(" ".join(item["text"] for item in sources))
    return sources, corpus


def classify_opportunity(
    opportunity: ResearchOpportunity,
    *,
    model: str | None = None,
    timeout: float = 180,
) -> ResearchOpportunity | None:
    """Classify one scraped opportunity; manual records are left untouched."""
    if opportunity.origin != ResearchOpportunity.Origin.SCRAPER:
        return None
    if opportunity.professor_edited_fields:
        return None

    model = model or settings.OLLAMA_MODEL
    sources, corpus = _opportunity_sources(opportunity)
    char_count = sum(len(item["text"]) for item in sources)
    now = timezone.now()

    if char_count < MIN_SOURCE_CHARS:
        opportunity.status = STATUS.NEEDS_REVIEW
        opportunity.ai_rationale = (
            "Not enough stored public text to classify this record "
            f"({char_count} characters; minimum {MIN_SOURCE_CHARS})."
        )
        opportunity.ai_model = model
        opportunity.ai_prompt_version = PROMPT_VERSION
        opportunity.ai_classified_at = now
        opportunity.save(
            update_fields=[
                "status",
                "ai_rationale",
                "ai_model",
                "ai_prompt_version",
                "ai_classified_at",
                "updated_at",
            ]
        )
        return opportunity

    raw = ollama_generate(
        CLASSIFY_PROMPT.format(sources=_prompt_block(sources)),
        timeout=timeout,
        json_format=True,
        num_predict=900,
        temperature=0.1,
        model=model,
    )
    data = _extract_json(raw)
    if data is None:
        opportunity.status = STATUS.NEEDS_REVIEW
        opportunity.ai_rationale = "The model did not return valid JSON; the record needs manual review."
        opportunity.ai_model = model
        opportunity.ai_prompt_version = PROMPT_VERSION
        opportunity.ai_classified_at = now
        opportunity.save(
            update_fields=[
                "status",
                "ai_rationale",
                "ai_model",
                "ai_prompt_version",
                "ai_classified_at",
                "updated_at",
            ]
        )
        return opportunity

    allowed_urls = {item["url"] for item in sources if item["url"]}
    evidence = []
    for item in data.get("evidence") or []:
        if not isinstance(item, dict):
            continue
        quote = _clean(item.get("quote"), 320)
        if not usable_quote(quote, corpus):
            continue
        url = _clean(item.get("url"), 500)
        evidence.append(
            {
                "url": url if url in allowed_urls else (sources[0]["url"] if sources else ""),
                "quote": quote,
                "page_title": "",
            }
        )

    recruitment_quote = _clean(data.get("recruitment_quote"), 320)
    recruitment_supported = usable_quote(recruitment_quote, corpus)
    source_quotes = find_recruitment_quotes(sources)
    known = {normalize(item["quote"]) for item in evidence}
    for item in source_quotes:
        if normalize(item["quote"]) not in known:
            evidence.append(item)
            known.add(normalize(item["quote"]))
    strong_quotes = [
        item["quote"] for item in evidence if is_recruitment_quote(item["quote"])
    ]
    if recruitment_supported and is_recruitment_quote(recruitment_quote):
        strong_quotes.append(recruitment_quote)

    classification = str(data.get("classification") or "").strip().lower()
    if classification not in {
        "confirmed_opening",
        "potential",
        "general_profile",
        "needs_review",
    }:
        classification = "needs_review"

    rationale = _clean(data.get("rationale"), 1200)

    if classification == "confirmed_opening":
        if not strong_quotes:
            classification = "needs_review"
            rationale = (
                "No verbatim recruitment statement appears in the stored sources, so an "
                "opening cannot be confirmed. Research activity alone is not evidence of "
                "recruitment."
            )
        else:
            has_undergraduate = any(
                _UNDERGRADUATE_CUE.search(quote) for quote in strong_quotes
            )
            has_position = any(_POSITION_CUE.search(quote) for quote in strong_quotes)
            non_graduate = [
                quote for quote in strong_quotes if not _GRADUATE_CUE.search(quote)
            ]
            if not has_undergraduate and not non_graduate:
                classification = "potential"
                rationale = (
                    "The only recruitment statement found refers to graduate students; no "
                    "undergraduate opening is confirmed."
                )
            elif not has_undergraduate and not has_position:
                classification = "potential"
                rationale = (
                    "A recruitment statement is present, but it does not name undergraduate "
                    "students or an advertised position, so an undergraduate opening is not "
                    "confirmed."
                )
            elif not has_undergraduate:
                rationale = (
                    (rationale + " ").strip()
                    + " The source advertises a research assistant position but does not state "
                    "undergraduate eligibility; confirm with the faculty member."
                )
    if classification == "potential" and char_count < MIN_SOURCE_CHARS:
        classification = "needs_review"

    status_map = {
        "confirmed_opening": STATUS.ACTIVE,
        "potential": STATUS.POTENTIAL,
        "general_profile": STATUS.GENERAL_PROFILE,
        "needs_review": STATUS.NEEDS_REVIEW,
    }

    def supported(value: Any, limit: int = 1500) -> str:
        text = _clean(value, limit)
        if (
            not text
            or len(text.split()) < 6
            or ">_" in text
            or is_boilerplate(text)
            or not phrase_supported(text, corpus)
        ):
            return ""
        return text

    # Requirements, eligibility and application details only make sense for a
    # confirmed opening. For other categories they would be model guesses.
    if classification == "confirmed_opening":
        skills = [
            skill
            for skill in _string_list(data.get("required_skills"), 10)
            if phrase_supported(skill, corpus)
        ]
        preferred = supported(data.get("preferred_experience"))
        eligibility = supported(data.get("student_eligibility"))
        instructions = supported(data.get("application_instructions"))
        deadline_text = _clean(data.get("deadline"), 200)
        if not quote_supported(deadline_text, corpus, minimum=6) or not _DEADLINE_CUE.search(
            deadline_text
        ):
            deadline_text = ""
        compensation_text = _clean(data.get("compensation"), 200)
        if not quote_supported(
            compensation_text, corpus, minimum=6
        ) or not _COMPENSATION_CUE.search(compensation_text):
            compensation_text = ""
    else:
        skills, preferred, eligibility, instructions = [], "", "", ""
        deadline_text = compensation_text = ""

    extracted = {
        "project_description": (
            ""
            if classification == "needs_review"
            else supported(data.get("project_description"))
        ),
        "required_skills": skills,
        "preferred_experience": preferred,
        "student_eligibility": eligibility,
        "application_instructions": instructions,
        "deadline_text": deadline_text,
        "compensation_text": compensation_text,
    }

    # Merge verified quotes with existing scraper evidence; never discard it.
    merged = list(opportunity.evidence or [])
    seen = {normalize(item.get("quote")) for item in merged if isinstance(item, dict)}
    for item in evidence:
        key = normalize(item["quote"])
        if key and key not in seen:
            seen.add(key)
            merged.append(item)

    with transaction.atomic():
        opportunity.status = status_map[classification]
        opportunity.ai_rationale = rationale[:4000]
        opportunity.ai_model = model
        opportunity.ai_prompt_version = PROMPT_VERSION
        opportunity.ai_classified_at = now
        opportunity.extracted = extracted
        if merged:
            opportunity.evidence = merged[:20]
        if extracted["project_description"]:
            opportunity.description = extracted["project_description"][:4000]
        if skills:
            opportunity.requirements = ", ".join(skills)[:2000]
        if extracted["preferred_experience"]:
            opportunity.preferred_skills = extracted["preferred_experience"][:2000]
        if extracted["student_eligibility"]:
            opportunity.accepted_majors = extracted["student_eligibility"][:2000]
        if extracted["application_instructions"]:
            opportunity.application_instructions = extracted["application_instructions"][:4000]
        if compensation_text:
            choice = _compensation_choice(compensation_text)
            if choice:
                opportunity.compensation = choice
        opportunity.save()
    return opportunity


def summary_result(summary: AIResearchSummary) -> dict:
    professor = summary.professor
    return {
        "professor_id": professor.pk,
        "name": professor.name,
        "department": professor.department.name if professor.department else "",
        "status": summary.status,
        "error": summary.error,
        "source_characters": summary.source_character_count,
        "summary": summary.summary,
        "research_areas": summary.research_areas,
        "technologies": summary.technologies,
        "methods": summary.methods,
        "laboratories": summary.laboratories,
        "undergraduate_connections": summary.undergraduate_connections,
        "evidence": summary.evidence,
    }


def classification_result(opportunity: ResearchOpportunity) -> dict:
    return {
        "opportunity_id": opportunity.pk,
        "professor_id": opportunity.professor_id,
        "name": opportunity.professor.name,
        "status": opportunity.status,
        "rationale": opportunity.ai_rationale,
        "extracted": opportunity.extracted,
        "evidence": opportunity.evidence,
        "source_url": opportunity.source_url,
    }
