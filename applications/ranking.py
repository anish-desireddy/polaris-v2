"""Optional AI-assisted applicant ranking.

Real rules this module enforces:

* Ranking exists only inside one opportunity. There is no universal student
  score, and no ranking is stored on the student profile.
* Only application-relevant facts are sent to the model: the opportunity's own
  requirements and the student's stated major, year, skills, interests, bio,
  written responses and answers. Names, email addresses, demographics and other
  unrelated personal information are excluded from the prompt.
* The result is decision support. Nothing here changes an application status or
  rejects a student.
* If Ollama is unavailable the deterministic, transparent comparison is used
  instead and the dashboard says so.
"""

from __future__ import annotations

import json
import logging
import re

from django.utils import timezone

from research.ai import ollama_generate, ollama_status
from research.models import split_terms

from .models import ApplicantRanking

logger = logging.getLogger("applications.ranking")

STOPWORDS = {
    "the", "and", "for", "with", "from", "this", "that", "our", "your", "you",
    "are", "was", "will", "would", "can", "have", "has", "had", "not", "but",
    "about", "into", "using", "use", "used", "also", "work", "working", "research",
    "student", "students", "undergraduate", "opportunity", "position", "project",
    "lab", "laboratory", "preferred", "required", "requirements", "skills", "ability",
    "experience", "including", "such", "more", "than", "their", "they", "them",
    "who", "what", "when", "where", "how", "all", "any", "may", "must", "should",
    "very", "well", "new", "one", "two", "per", "within", "across", "through",
}

WEAK_TERMS = {"basic", "some", "familiarity", "interest", "background", "coursework"}


def _keywords(value: str | None) -> set[str]:
    text = (value or "").lower()
    words = re.findall(r"[a-z][a-z0-9+#.-]{2,}", text)
    return {word for word in words if word not in STOPWORDS and word not in WEAK_TERMS}


def _student_facts(application) -> dict:
    profile = getattr(application.student, "student_profile", None)
    answers = application.answers if isinstance(application.answers, dict) else {}
    return {
        "major": (profile.major if profile else "") or "",
        "academic_year": (
            profile.get_academic_year_display() if profile and profile.academic_year else ""
        ),
        "skills": (profile.skills if profile else "") or "",
        "interests": (profile.research_interests if profile else "") or "",
        "bio": (profile.bio if profile else "") or "",
        "message": application.message or "",
        "answers": answers,
    }


def _opportunity_facts(opportunity) -> dict:
    professor = opportunity.professor
    return {
        "title": opportunity.display_title,
        "description": opportunity.description or "",
        "responsibilities": opportunity.responsibilities or "",
        "requirements": opportunity.requirements or "",
        "preferred_skills": opportunity.preferred_skills or "",
        "accepted_majors": opportunity.accepted_majors or "",
        "research_context": " ".join(
            filter(
                None,
                [
                    professor.research_interests,
                    professor.research_areas,
                    opportunity.laboratory.name if opportunity.laboratory else "",
                ],
            )
        ),
    }


def assess_application(application, opportunity) -> dict:
    """Deterministic, explainable comparison of one application to one posting."""
    student = _student_facts(application)
    posting = _opportunity_facts(opportunity)
    student_text = " ".join(
        [student["skills"], student["interests"], student["bio"], student["message"]]
        + [str(value) for value in student["answers"].values()]
    )

    requirement_text = " ".join(
        [posting["requirements"], posting["preferred_skills"], posting["responsibilities"]]
    )
    required_terms = set()
    for raw in split_terms(posting["requirements"]):
        required_terms |= _keywords(raw)
    required_terms |= _keywords(requirement_text)
    preferred_terms = _keywords(posting["preferred_skills"])
    context_terms = _keywords(posting["research_context"]) | _keywords(posting["description"])
    student_terms = _keywords(student_text)

    required_hits = sorted(required_terms & student_terms)
    preferred_hits = sorted(preferred_terms & student_terms)
    context_hits = sorted(context_terms & student_terms)

    def ratio(hits, pool, weight):
        if not pool:
            return 0
        return weight * len(hits) / min(len(pool), 12)

    score = 25
    score += round(ratio(required_hits, required_terms, 40))
    score += round(ratio(preferred_hits, preferred_terms, 20))
    score += round(ratio(context_hits, context_terms, 10))
    if student["message"] and len(student["message"]) > 120:
        score += 3
    if posting["accepted_majors"] and student["major"]:
        if _keywords(student["major"]) & _keywords(posting["accepted_majors"]):
            score += 5
    score = max(0, min(100, score))

    strengths = []
    if required_hits:
        strengths.append(
            "Matches required qualifications: " + ", ".join(required_hits[:6])
        )
    if preferred_hits:
        strengths.append("Also lists preferred skills: " + ", ".join(preferred_hits[:5]))
    if posting["accepted_majors"] and student["major"]:
        if _keywords(student["major"]) & _keywords(posting["accepted_majors"]):
            strengths.append(f"Major ({student['major']}) is among those accepted")
    if student["message"] and len(student["message"]) > 120:
        strengths.append("Provided a detailed written response")
    if not strengths:
        strengths.append("Profile lists interests but few of the posting's stated skills")

    missing = sorted(required_terms - student_terms)[:6]
    gaps = []
    if missing:
        gaps.append("Not stated in the profile or application: " + ", ".join(missing))
    if not student["message"]:
        gaps.append("No written message was provided")
    if not student["skills"]:
        gaps.append("No skills are listed on the student profile")

    rationale = (
        f"Keyword comparison against this posting found {len(required_hits)} of "
        f"{min(len(required_terms), 12)} required terms and "
        f"{len(preferred_hits)} preferred terms in the application. "
        "This compares stated facts only and is not a judgement of the student."
    )
    return {
        "score": score,
        "strengths": strengths[:4],
        "gaps": gaps[:4],
        "rationale": rationale,
        "method": "keyword",
    }


def _ai_prompt(opportunity, applications, assessments: dict[int, dict]) -> str:
    posting = _opportunity_facts(opportunity)
    applicants = []
    for application in applications:
        facts = _student_facts(application)
        applicants.append(
            {
                "application_id": application.pk,
                "major": facts["major"],
                "academic_year": facts["academic_year"],
                "skills": facts["skills"][:1200],
                "research_interests": facts["interests"][:1200],
                "bio": facts["bio"][:1200],
                "written_response": facts["message"][:1500],
                "answers": {key[:200]: str(value)[:800] for key, value in facts["answers"].items()},
                "baseline_keyword_score": assessments[application.pk]["score"],
            }
        )
    payload = {
        "opportunity": posting,
        "applicants": applicants,
    }
    return (
        "You support a university professor reviewing undergraduate research applications.\n"
        "Rank ONLY how well each applicant's stated qualifications fit THIS opportunity.\n"
        "Rules: do not infer or use race, ethnicity, gender, age, disability, nationality, "
        "religion, sexuality, name, or any unrelated personal information. Do not treat a "
        "score as a measure of a person's worth. Do not reject anyone; the professor decides.\n"
        "Return STRICT JSON: {\"applicants\": [{\"application_id\": int, \"score\": 0-100, "
        "\"strengths\": [str], \"gaps\": [str], \"rationale\": str}]}. Use only supplied facts.\n\n"
        f"DATA:\n{json.dumps(payload, ensure_ascii=True)}"
    )


def generate_rankings(opportunity, applications, use_ai: bool = True) -> dict:
    """Assess every application for one opportunity and store rankings."""
    applications = list(applications)
    if not applications:
        return {"count": 0, "method": "none", "note": "No applications to rank yet."}

    assessments = {
        application.pk: assess_application(application, opportunity)
        for application in applications
    }
    method = "keyword"
    note = (
        "AI ranking is unavailable, so a transparent keyword comparison against this "
        "posting's requirements is shown instead."
    )
    model_name = ""

    if use_ai:
        status = ollama_status(timeout=1.5)
        if status["available"] and status["model_installed"]:
            text = ollama_generate(
                _ai_prompt(opportunity, applications, assessments),
                json_format=True,
            )
            parsed = _parse_ai(text)
            if parsed:
                method = "ai"
                model_name = status["model"]
                note = (
                    "AI-assisted comparison of stated qualifications. It is decision support "
                    "only — you make the final selection."
                )
                for application_id, result in parsed.items():
                    if application_id not in assessments:
                        continue
                    base = assessments[application_id]
                    base.update(
                        {
                            "score": result["score"],
                            "strengths": result["strengths"] or base["strengths"],
                            "gaps": result["gaps"] or base["gaps"],
                            "rationale": result["rationale"] or base["rationale"],
                            "method": "ai",
                        }
                    )
        else:
            note = (
                "AI ranking is unavailable (Ollama is not running or the configured model "
                "is missing). Applications still work normally; the keyword comparison below "
                "is shown instead."
            )

    ordered = sorted(
        applications, key=lambda app: (-assessments[app.pk]["score"], app.submitted_at)
    )
    rankings = {}
    for index, application in enumerate(ordered, start=1):
        result = assessments[application.pk]
        ranking, _ = ApplicantRanking.objects.update_or_create(
            application=application,
            defaults={
                "score": result["score"],
                "rank": index,
                "rationale": result["rationale"],
                "strengths": result["strengths"],
                "gaps": result["gaps"],
                "method": method,
                "model": model_name or ("keyword-comparison" if method == "keyword" else ""),
            },
        )
        rankings[application.pk] = ranking

    return {
        "count": len(rankings),
        "method": method,
        "note": note,
        "rankings": rankings,
        "generated_at": timezone.now(),
    }


def _parse_ai(text: str | None) -> dict[int, dict] | None:
    if not text:
        return None
    candidate = text.strip()
    if candidate.startswith("```"):
        candidate = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", candidate)
    try:
        payload = json.loads(candidate)
    except (ValueError, TypeError):
        logger.info("AI ranking returned unparseable JSON")
        return None
    items = payload.get("applicants") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        return None
    results: dict[int, dict] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        try:
            application_id = int(item.get("application_id"))
            score = int(item.get("score"))
        except (TypeError, ValueError):
            continue

        def clean(values):
            if not isinstance(values, list):
                return []
            return [str(value).strip()[:300] for value in values if str(value).strip()][:5]

        results[application_id] = {
            "score": max(0, min(100, score)),
            "strengths": clean(item.get("strengths")),
            "gaps": clean(item.get("gaps")),
            "rationale": str(item.get("rationale") or "")[:1200],
        }
    return results or None
