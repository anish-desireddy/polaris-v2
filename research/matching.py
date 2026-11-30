"""Student-to-research relevance matching.

Ranking measures how closely a laboratory's documented research matches a
student's profile. It is deliberately separate from opening status: a highly
relevant lab may have no confirmed opening, and the UI shows availability as a
separate badge. No professor quality score is produced.

Ollama is optional. If it is offline, slow, or returns unusable JSON, the
deterministic keyword/overlap explanations are used and the page still works.
"""

from __future__ import annotations

import json
import logging
import re

from django.conf import settings
from django.core.cache import cache

from .ai import ollama_generate, ollama_status
from .models import ResearchOpportunity, split_terms

logger = logging.getLogger("research.matching")

STOPWORDS = {
    "and",
    "the",
    "for",
    "with",
    "from",
    "that",
    "this",
    "their",
    "using",
    "use",
    "our",
    "research",
    "student",
    "students",
    "undergraduate",
    "professor",
    "university",
    "department",
    "study",
    "studies",
    "work",
    "works",
    "laboratory",
    "lab",
    "project",
    "projects",
    "interested",
    "interest",
    "interests",
    "experience",
    "opportunity",
    "opportunities",
}


def tokenize(text: str) -> set[str]:
    words = re.findall(r"[a-zA-Z][a-zA-Z0-9+#.]*", (text or "").lower())
    return {word for word in words if len(word) > 2 and word not in STOPWORDS}


def _profile_text(profile) -> str:
    parts = [
        profile.research_interests,
        profile.skills,
        profile.major,
        profile.bio,
    ]
    if profile.department:
        parts.append(profile.department.name)
    if profile.resume and profile.resume.resume_text:
        parts.append(profile.resume.resume_text[:6000])
    return " ".join(part for part in parts if part)


def _opportunity_text(opportunity: ResearchOpportunity) -> str:
    professor = opportunity.professor
    parts = [
        opportunity.title,
        opportunity.description,
        opportunity.requirements,
        opportunity.availability_note,
        professor.research_interests,
        professor.research_summary,
        professor.technologies,
        professor.methods,
        professor.lab_name,
    ]
    if opportunity.laboratory:
        parts.extend([opportunity.laboratory.name, opportunity.laboratory.description])
    if opportunity.department:
        parts.append(opportunity.department.name)
    return " ".join(part for part in parts if part)


def _labels_for(tokens: set[str], source_terms: list[str]) -> list[str]:
    """Keep the human-readable spelling of matched terms for explanations."""
    labels = []
    for term in source_terms:
        if tokenize(term) & tokens:
            labels.append(term.strip())
    return labels


def _score_opportunity(profile, profile_tokens, interest_tokens, skill_tokens, opportunity):
    doc_tokens = tokenize(_opportunity_text(opportunity))
    professor = opportunity.professor

    interest_hits = sorted(interest_tokens & doc_tokens)
    skill_hits = sorted(skill_tokens & doc_tokens)
    major_hits = sorted(tokenize(profile.major) & doc_tokens)
    resume_hits = sorted(
        tokenize(profile.resume.resume_text[:6000]) & doc_tokens
        if profile.resume and profile.resume.resume_text
        else set()
    )
    same_department = bool(
        profile.department_id and opportunity.department_id == profile.department_id
    )

    score = 0
    score += min(len(interest_hits) * 14, 42)
    score += min(len(skill_hits) * 10, 30)
    score += min(len(major_hits) * 5, 10)
    score += min(len(resume_hits) * 3, 9)
    if same_department:
        score += 12
    score = min(100, score)

    reasons: list[str] = []
    display_terms: list[str] = []
    if interest_hits:
        interest_labels = _labels_for(
            set(interest_hits), split_terms(profile.research_interests)
        )[:3]
        display_terms.extend(interest_labels or interest_hits[:3])
        reasons.append(
            "Your interest in "
            + ", ".join(interest_labels or interest_hits[:3])
            + " appears in this professor's documented research."
        )
    if skill_hits:
        skill_labels = _labels_for(set(skill_hits), split_terms(profile.skills))[:3]
        display_terms.extend(skill_labels or skill_hits[:3])
        reasons.append(
            "The lab's profile mentions skills you listed: "
            + ", ".join(skill_labels or skill_hits[:3])
            + "."
        )
    if same_department and profile.department:
        reasons.append(f"Same department as your profile ({profile.department.name}).")
    if major_hits and profile.major:
        reasons.append(f"Relevant to your major ({profile.major}).")
    if not reasons:
        reasons.append(
            "A broad research-area match from your profile. Review the lab's work "
            "to judge whether it fits your goals."
        )

    return {
        "opportunity": opportunity,
        "professor": professor,
        "score": score,
        "match_level": (
            "Strong match" if score >= 60 else "Good match" if score >= 30 else "Explore"
        ),
        "reasons": reasons[:3],
        "matched_terms": list(dict.fromkeys(display_terms))[:6],
        "same_department": same_department,
        "status": opportunity.status,
        "status_label": opportunity.status_label,
        "status_css": opportunity.status_css,
        "is_active": opportunity.is_active,
    }


def deterministic_matches(profile, limit: int = 5) -> list[dict]:
    if profile is None:
        return []
    opportunities = list(
        ResearchOpportunity.objects.select_related(
            "professor", "professor__department", "laboratory", "department"
        )
        .exclude(status=ResearchOpportunity.Status.EXPIRED)
        .exclude(professor__name="")
    )
    if not opportunities:
        return []

    interest_tokens = tokenize(profile.research_interests)
    skill_tokens = tokenize(profile.skills)
    profile_tokens = tokenize(_profile_text(profile))

    scored = [
        _score_opportunity(
            profile, profile_tokens, interest_tokens, skill_tokens, opportunity
        )
        for opportunity in opportunities
    ]
    scored.sort(
        key=lambda item: (
            item["score"],
            item["opportunity"].last_verified.timestamp(),
        ),
        reverse=True,
    )

    selected = [item for item in scored if item["score"] > 0][:limit]
    if len(selected) < limit:
        chosen_ids = {item["opportunity"].pk for item in selected}
        for item in scored:
            if item["opportunity"].pk in chosen_ids:
                continue
            item["score"] = 0
            item["match_level"] = "Explore"
            item["reasons"] = [
                "Explore this laboratory to see whether its documented research "
                "connects with your goals."
            ]
            item["matched_terms"] = []
            selected.append(item)
            if len(selected) >= limit:
                break
    return selected


def _ai_reasons(profile, results: list[dict]) -> dict[int, str]:
    if not results:
        return {}
    lines = []
    for index, result in enumerate(results, start=1):
        opportunity = result["opportunity"]
        professor = opportunity.professor
        research = (professor.research_interests or professor.research_summary or "")[:400]
        lines.append(
            f'{index}. Professor: {professor.name}; Lab: {professor.lab_name or "not confirmed"}; '
            f'Research: {research}; Requirements: {opportunity.requirements[:200] or "not listed"}; '
            f'Opening status: {opportunity.status_label}.'
        )
    student_bits = [
        f"Major: {profile.major or 'not provided'}",
        f"Year: {profile.get_academic_year_display() if profile.academic_year else 'not provided'}",
        f"Interests: {profile.research_interests[:300] or 'not provided'}",
        f"Skills: {profile.skills[:300] or 'not provided'}",
    ]
    prompt = (
        "You help an undergraduate understand why a research laboratory might be relevant. "
        "Use ONLY the supplied facts. Do not claim an opening is confirmed unless the supplied "
        "status is 'Active opening'. Do not rank or rate professors. Write one specific sentence "
        "(maximum 25 words) per lab explaining the connection to the student's own interests or "
        "skills.\n\nStudent:\n"
        + "\n".join(student_bits)
        + "\n\nLabs:\n"
        + "\n".join(lines)
        + '\n\nReturn JSON only in the form: {"reasons":[{"id":1,"reason":"..."}]}'
    )
    raw = ollama_generate(
        prompt,
        timeout=min(8, settings.OLLAMA_TIMEOUT_SECONDS),
        json_format=True,
    )
    if not raw:
        return {}
    try:
        payload = json.loads(raw)
        items = payload.get("reasons") or payload.get("matches") or []
        mapping: dict[int, str] = {}
        for item in items:
            if not isinstance(item, dict):
                continue
            index = int(item.get("id"))
            reason = str(item.get("reason") or "").strip()
            if 1 <= index <= len(results) and 3 <= len(reason) <= 240:
                mapping[index] = reason
        return mapping
    except (ValueError, TypeError, KeyError, AttributeError):
        logger.info("Ollama returned an unusable matching response")
        return {}


def recommend_for_student(profile, limit: int = 5) -> dict:
    """Return recommendations plus honest metadata about how they were produced."""
    results = deterministic_matches(profile, limit=limit)
    meta = {
        "results": results,
        "ai_used": False,
        "method": "Keyword and profile overlap",
        "note": "",
    }
    if not results or not settings.AI_MATCHING_ENABLED:
        if not settings.AI_MATCHING_ENABLED:
            meta["note"] = "Local AI explanations are disabled; using profile matching."
        return meta

    latest = max(
        (item["opportunity"].last_verified for item in results), default=None
    )
    cache_key = (
        f"recs:{profile.pk}:{int(profile.updated_at.timestamp())}:"
        f"{ResearchOpportunity.objects.count()}:"
        f"{int(latest.timestamp()) if latest else 0}"
    )
    cached = cache.get(cache_key)
    if cached:
        return cached

    # A quick reachability check avoids an 8-second generation timeout on every
    # dashboard load when Ollama is simply not running.
    status = ollama_status(timeout=1.0)
    if not status.get("available") or not status.get("model_installed"):
        meta["note"] = (
            "Local AI explanations were unavailable, so these explanations use "
            "profile keyword matching. The site remains fully usable."
        )
        cache.set(cache_key, meta, 120)
        return meta

    ai_map = _ai_reasons(profile, results)
    if ai_map:
        for index, result in enumerate(results, start=1):
            if index in ai_map:
                result["reasons"] = [ai_map[index]] + result["reasons"][1:]
        meta["ai_used"] = True
        meta["method"] = "Relevance scoring with local AI explanations"
    else:
        meta["note"] = (
            "Local AI explanations were unavailable, so these explanations use "
            "profile keyword matching."
        )
    cache.set(cache_key, meta, 300 if meta["ai_used"] else 120)
    return meta
