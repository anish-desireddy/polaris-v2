"""Normalize the existing scraper's research_results.json and upsert it.

Rules that protect data integrity:
* Never delete a professor or laboratory because a later crawl missed it.
* Never downgrade a previously documented ACTIVE opening to "potential" just
  because a later crawl found no evidence; flag it for human review instead.
* Only create an ACTIVE opportunity when the scraper's grounded evidence
  classified it as a confirmed opening or an explicit recruitment statement.
* Preserve source URLs and record a verification timestamp on every update.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from research.departments import resolve_department
from research.eligibility import (
    AMBIGUOUS,
    INELIGIBLE,
    classify_title,
    is_emeritus_title,
)
from research.models import (
    Department,
    Laboratory,
    Professor,
    ResearchLink,
    ResearchOpportunity,
    ReviewQueue,
    split_terms,
)

from .link_rules import classify_link, normalize_link_url, should_ignore_link
from .models import ScraperRun

logger = logging.getLogger("scraping.ingest")

STATUS = ResearchOpportunity.Status


class IngestError(RuntimeError):
    pass


def _text(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _norm(value: Any) -> str:
    return _text(value).lower()


def _merge_urls(*collections: Any) -> list[str]:
    urls: list[str] = []
    for collection in collections:
        if isinstance(collection, str):
            items = [collection]
        else:
            items = collection or []
        for item in items:
            url = _text(item)
            if url and url not in urls:
                urls.append(url)
    return urls[:40]


def _merge_terms(*collections: Any) -> str:
    terms: list[str] = []
    seen: set[str] = set()
    for collection in collections:
        if isinstance(collection, (list, tuple)):
            items = list(collection)
        else:
            items = split_terms(str(collection or ""))
        for item in items:
            text = _text(item)
            if len(text) < 2:
                continue
            key = text.lower()
            if key in seen:
                continue
            seen.add(key)
            terms.append(text)
            if len(terms) >= 40:
                return ", ".join(terms)
    return ", ".join(terms)


def clean_lab_name(name: Any) -> str:
    """Reject obvious sentence fragments the generic extractor may mistake for lab names."""
    text = _text(name).strip(" -–—:.,")
    if not text or len(text) > 90 or len(text.split()) > 8:
        return ""
    low = text.lower()
    noisy = (
        "about me",
        "my research group",
        "interview covering",
        "others about me",
        "read more",
    )
    if any(phrase in low for phrase in noisy):
        return ""
    if low.startswith(("my ", "our ", "others ")):
        return ""
    return text


def _category_to_status(
    opportunity: dict, has_research: bool
) -> tuple[str | None, str]:
    """Map the scraper's four evidence categories to platform statuses.

    Category 1 = confirmed opening, 2 = explicit recruitment statement,
    3 = potential, 4 = no opening evidence. None means analysis failed/absent.
    """
    try:
        category = int(opportunity.get("category"))
    except (TypeError, ValueError):
        category = None
    label = _text(opportunity.get("category_label"))
    if category == 1:
        return STATUS.ACTIVE, label or "Publicly documented opening"
    if category == 2:
        return (
            STATUS.ACTIVE,
            "Explicitly recruiting students (public statement; no specific vacancy confirmed)",
        )
    if category == 3:
        return STATUS.POTENTIAL, label or ""
    if category == 4:
        # Ongoing research is not an opening. Show it as a research group to
        # contact, or flag it if there is not enough information to display.
        return (STATUS.POTENTIAL if has_research else STATUS.NEEDS_REVIEW), label or ""
    return None, label or ""


def _sanitize_evidence(items: Any) -> list[dict]:
    evidence = []
    for item in (items or [])[:10]:
        if not isinstance(item, dict):
            continue
        quote = _text(item.get("quote"))
        if not quote:
            continue
        evidence.append(
            {
                "url": _text(item.get("url")),
                "quote": quote[:1500],
                "page_title": _text(item.get("page_title")),
                "date": _text(item.get("date")),
                "current": item.get("current"),
                "reasons": item.get("reasons") or [],
            }
        )
    return evidence


def _queue_review(
    run: ScraperRun,
    reason: str,
    detail: str,
    *,
    professor: Professor | None = None,
    opportunity: ResearchOpportunity | None = None,
    source_url: str = "",
) -> bool:
    """Add a review item unless an identical pending item already exists."""
    exists = ReviewQueue.objects.filter(
        status=ReviewQueue.Status.PENDING,
        reason=reason,
        professor=professor,
        source_url=(source_url or "")[:500],
    ).exists()
    if exists:
        return False
    ReviewQueue.objects.create(
        run=run,
        reason=reason,
        detail=detail[:2000],
        professor=professor,
        opportunity=opportunity,
        source_url=(source_url or "")[:500],
    )
    return True


def _find_professor(email: str, profile_url: str, name: str, department: Department | None):
    """Match an existing professor using reliable identifiers only.

    Email and canonical profile URL are the only automatic merge keys. A
    name-only candidate is returned as ``name_only`` so the caller can queue a
    review item without modifying the existing record.
    """
    candidates = Professor.objects.all()
    if email:
        found = candidates.filter(email__iexact=email).first()
        if found:
            return found, "email"
    if profile_url:
        found = candidates.filter(profile_url__iexact=profile_url).first()
        if found:
            return found, "profile_url"
    if not email and not profile_url and name and department is not None:
        matches = list(candidates.filter(name__iexact=name, department=department)[:2])
        if len(matches) == 1:
            return None, "name_only"
    return None, ""


def _identity_key(email: str, profile_url: str, name: str, department: Department | None) -> str:
    if email:
        return f"email:{email.lower()}"
    if profile_url:
        return f"url:{profile_url.rstrip('/').lower()}"
    dept = department.name if department else ""
    slug = re.sub(r"[^a-z0-9]+", "-", f"{name}-{dept}".lower()).strip("-")
    return f"name:{slug}"


def _ingest_research_links(
    professor: Professor,
    raw: dict,
    retrieved_at,
    counters: dict,
) -> None:
    """Upsert the profile anchors as research links without deleting edits."""
    source_page_url = _text(raw.get("profile_url"))
    has_link_data = isinstance(raw.get("research_links"), list) or "research_links" in (
        raw.get("links") or {}
    )
    items = raw.get("research_links")
    if not isinstance(items, list):
        items = (raw.get("links") or {}).get("research_links") or []

    # Older result files only contain these selected fields. Importing them
    # keeps backfills useful even though they lack anchor context.
    if not items and not has_link_data:
        fallbacks = (
            ("lab_links", "lab"),
            ("academic_profiles", "research_page"),
        )
        items = []
        for key, _link_type in fallbacks:
            for entry in raw.get(key) or (raw.get("research") or {}).get(key) or []:
                if isinstance(entry, dict) and entry.get("url"):
                    items.append(
                        {
                            "url": entry.get("url"),
                            "anchor_text": entry.get("label") or entry.get("anchor_text") or "",
                        }
                    )

    candidates: dict[str, dict] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        url = _text(item.get("url") or item.get("href"))
        label = _text(item.get("anchor_text") or item.get("label"))
        page_url = _text(item.get("source_page_url")) or source_page_url
        if not url:
            continue
        normalized = normalize_link_url(url, page_url)
        if not normalized or should_ignore_link(
            normalized,
            label=label,
            source_page_url=page_url,
            is_navigation=bool(item.get("is_navigation")),
        ):
            continue
        # Keep the first occurrence of a URL per professor; imports are
        # idempotent even if the same anchor appears twice in the markup.
        candidates.setdefault(
            normalized,
            {
                "url": url[:500],
                "anchor_text": label[:300],
                "heading": _text(item.get("heading"))[:300],
                "source_page_url": page_url[:500],
                "http_status": item.get("http_status"),
                "page_title": _text(item.get("page_title"))[:300],
                "page_excerpt": _text(item.get("page_excerpt"))[:3000],
                "health_error": _text(item.get("health_error"))[:300],
                "link_type": _text(item.get("link_type")),
                "confidence": _text(item.get("confidence")),
            },
        )

    seen_ids: set[int] = set()
    for normalized, item in candidates.items():
        classification = classify_link(
            normalized,
            label=item["anchor_text"],
            professor_name=professor.name,
            heading=item["heading"],
        )
        link_type = classification.link_type
        confidence = classification.confidence
        if item.get("link_type") in ResearchLink.LinkType.values:
            link_type = item["link_type"]
        if item.get("confidence") in ResearchLink.Confidence.values:
            confidence = item["confidence"]
        http_status = item.get("http_status")
        try:
            http_status = int(http_status) if http_status is not None else None
        except (TypeError, ValueError):
            http_status = None
        active = http_status not in (404, 410) if http_status is not None else True

        existing = ResearchLink.objects.filter(
            professor=professor, normalized_url=normalized
        ).first()
        if existing is not None:
            seen_ids.add(existing.pk)
            if existing.is_edited or existing.confidence == ResearchLink.Confidence.MANUAL:
                if not existing.is_active:
                    existing.is_active = True
                    existing.save(update_fields=["is_active"])
                counters["research_links_preserved"] += 1
                continue
            changed = []
            for field, value in (
                ("url", item["url"]),
                ("anchor_text", item["anchor_text"]),
                ("heading", item["heading"]),
                ("link_type", link_type),
                ("source_page_url", item["source_page_url"]),
                ("confidence", confidence),
                ("http_status", http_status),
                ("health_error", item["health_error"] or None),
                ("page_title", item["page_title"] or None),
                ("page_excerpt", item["page_excerpt"] or None),
                ("is_active", active if http_status is not None else None),
            ):
                if value is not None and getattr(existing, field) != value:
                    setattr(existing, field, value)
                    changed.append(field)
            if http_status is not None:
                existing.last_checked_at = retrieved_at
                changed.append("last_checked_at")
            if changed:
                existing.save(update_fields=sorted(set(changed)))
                counters["research_links_updated"] += 1
            else:
                counters["research_links_unchanged"] += 1
            continue

        created = ResearchLink.objects.create(
            professor=professor,
            url=item["url"],
            normalized_url=normalized,
            anchor_text=item["anchor_text"],
            heading=item["heading"],
            link_type=link_type,
            source_page_url=item["source_page_url"],
            found_at=retrieved_at,
            last_checked_at=retrieved_at if http_status is not None else None,
            http_status=http_status,
            health_error=item["health_error"],
            page_title=item["page_title"],
            page_excerpt=item["page_excerpt"],
            is_active=active,
            confidence=confidence,
        )
        seen_ids.add(created.pk)
        counters["research_links_created"] += 1

    if not has_link_data:
        return

    # Absence from a later crawl is not evidence that a link is dead. Links are
    # closed only by an explicit HTTP 404/410 health result.
    counters["research_links_absent"] += len(
        ResearchLink.objects.filter(professor=professor).exclude(pk__in=seen_ids)
    )


def _department_for(name: str, run: ScraperRun, scan_url: str = "") -> Department | None:
    """Map the crawler's free-text department onto an academic unit.

    Directory pages sometimes put a rank ("Assistant Professor"), an office
    ("Academic Affairs") or a college ("College of Sciences") in the
    department field. Those values are never stored as departments; the
    directory that was actually crawled is used instead.
    """
    source = run.source if run is not None else None
    source_department = ""
    source_college = ""
    if source is not None and source.department_id:
        source_department = source.department.name
        source_college = source.department.college
    return resolve_department(
        name,
        source_department=source_department,
        source_college=source_college,
        scan_url=scan_url,
    )


def _ingest_professor(
    raw: dict,
    run: ScraperRun,
    retrieved_at,
    scan_url: str,
    counters: dict,
    touched_labs: set[int],
    touched_professors: set[int],
) -> None:
    name = _text(raw.get("name"))
    if not name:
        return

    # ---- faculty rank eligibility --------------------------------------
    # A person only becomes a professor record when the directory states an
    # eligible professor rank. Missing or ambiguous titles are never guessed;
    # they are queued for a human decision instead.
    verdict = classify_title(raw.get("title"))
    profile_url = _text(raw.get("profile_url"))
    if verdict.kind == INELIGIBLE:
        counters["professors_excluded"] += 1
        counters["skip_reasons"]["ineligible_title"] += 1
        return
    if verdict.kind == AMBIGUOUS:
        counters["professors_excluded"] += 1
        counters["skip_reasons"]["ambiguous_title"] += 1
        if _queue_review(
            run,
            ReviewQueue.Reason.TITLE_UNCERTAIN,
            f"{name}: {verdict.reason}. Not added until the rank is verified.",
            source_url=profile_url or scan_url,
        ):
            counters["reviews_created"] += 1
        return

    email = _text(raw.get("email"))
    if email and "@" not in email:
        email = ""
    personal_website = _text(raw.get("personal_website"))
    department = _department_for(raw.get("department"), run, scan_url)
    research = raw.get("research") or {}
    analysis = raw.get("analysis") or {}
    opportunity_raw = raw.get("opportunity") or {}

    summary = _text(research.get("summary"))
    research_section_text = _text(
        research.get("research_section_text")
        or research.get("research_text")
        or raw.get("research_text")
    )
    if "has_research_section" in research:
        has_research_section = bool(research.get("has_research_section"))
    else:
        # Older result files only have the extracted section text.
        has_research_section = bool(research_section_text)
    lab_mention_no_url = _text(research.get("lab_mention_no_url"))
    has_research = bool(
        summary
        or _merge_terms(research.get("interests"), research.get("ai_interests"))
        or clean_lab_name(research.get("lab_name"))
        or _merge_terms(research.get("technologies"), research.get("ai_technologies"))
    )

    professor, matched_by = _find_professor(email, profile_url, name, department)
    if professor is None and matched_by == "name_only":
        # Never merge on a name alone. Keep the existing record untouched and
        # ask a human to confirm whether these are the same person.
        if _queue_review(
            run,
            ReviewQueue.Reason.IDENTITY_UNCERTAIN,
            (
                f"{name} matched an existing professor by name only; email and "
                "profile URL were unavailable or different. Not merged."
            ),
            source_url=profile_url or (scan_url or "")[:500],
        ):
            counters["reviews_created"] += 1
        counters["professors_excluded"] += 1
        counters["skip_reasons"]["identity_uncertain"] += 1
        return

    sources = _merge_urls(
        raw.get("sources"),
        (raw.get("field_sources") or {}).get("profile_url"),
        profile_url,
        personal_website,
    )
    lab_name = clean_lab_name(research.get("lab_name")) or clean_lab_name(
        (raw.get("links") or {}).get("laboratory")
    )
    interests = _merge_terms(
        research.get("interests"),
        research.get("ai_interests"),
        research.get("publication_topics"),
    )
    research_areas = _merge_terms(
        research.get("research_areas"),
        research.get("ai_research_areas"),
        research.get("areas"),
    )
    technologies = _merge_terms(
        research.get("technologies"),
        research.get("ai_technologies"),
        research.get("methodologies"),
        research.get("ai_methodologies"),
    )

    is_emeritus = is_emeritus_title(raw.get("title"))
    if professor is None:
        professor = Professor.objects.create(
            identity_key=_identity_key(email, profile_url, name, department),
            name=name[:200],
            email=email[:254],
            title=_text(raw.get("title"))[:200],
            rank=verdict.rank[:120],
            admin_title=verdict.admin_title[:200],
            is_emeritus=is_emeritus,
            department=department,
            university=_text(raw.get("university"))[:200],
            profile_url=profile_url[:500],
            personal_website=personal_website[:500],
            research_summary=summary,
            summary_is_ai=bool(research.get("ai_generated")),
            research_interests=interests,
            research_areas=research_areas,
            technologies=technologies,
            methods=_merge_terms(
                research.get("methodologies"), research.get("ai_methodologies")
            ),
            lab_name=lab_name[:200],
            lab_website=_text((raw.get("links") or {}).get("laboratory"))[:500],
            has_research_section=has_research_section,
            research_section_text=research_section_text,
            lab_mention_no_url=lab_mention_no_url,
            source_urls=sources,
            last_verified=retrieved_at,
        )
        counters["professors_created"] += 1
    else:
        update_fields = []
        protected = set(professor.edited_fields or [])
        pending = list(professor.pending_updates or [])
        # Only overwrite with values that actually exist; a failed crawl must
        # not erase previously verified information. Fields the professor edited
        # are never overwritten: the new value is offered for review instead.
        for field, value, label in (
            ("name", name[:200], "Full name"),
            ("title", _text(raw.get("title"))[:200], "Academic title"),
            ("rank", verdict.rank[:120], "Faculty rank"),
            ("admin_title", verdict.admin_title[:200], "Administrative role"),
            ("university", _text(raw.get("university"))[:200], "University"),
            ("research_summary", summary, "Research summary"),
            ("research_interests", interests, "Research interests"),
            ("research_areas", research_areas, "Research areas"),
            ("technologies", technologies, "Technologies and methods"),
            ("lab_name", lab_name[:200], "Laboratory or group"),
            ("research_section_text", research_section_text, "Research section text"),
            ("lab_mention_no_url", lab_mention_no_url, "Lab mention without a URL"),
            ("profile_url", profile_url[:500], "Official faculty profile URL"),
            ("personal_website", personal_website[:500], "Personal research website"),
        ):
            if not value or getattr(professor, field) == value:
                continue
            if field in protected:
                pending = [item for item in pending if item.get("field") != field]
                pending.append(
                    {
                        "field": field,
                        "label": label,
                        "current": str(getattr(professor, field) or "")[:500],
                        "scraped": str(value)[:500],
                        "source_url": (profile_url or scan_url or "")[:500],
                        "found_at": retrieved_at.isoformat(),
                    }
                )
                continue
            setattr(professor, field, value)
            update_fields.append(field)
        if professor.is_emeritus != is_emeritus:
            professor.is_emeritus = is_emeritus
            update_fields.append("is_emeritus")
        if email and professor.email.lower() != email.lower() and "email" not in protected:
            professor.email = email[:254]
            update_fields.append("email")
        if department and professor.department_id != department.pk and "department" not in protected:
            professor.department = department
            update_fields.append("department")
        merged = _merge_urls(professor.source_urls, sources)
        if merged != (professor.source_urls or []):
            professor.source_urls = merged
            update_fields.append("source_urls")
        if has_research_section and not professor.has_research_section:
            professor.has_research_section = True
            update_fields.append("has_research_section")
        if research.get("ai_generated") and not professor.summary_is_ai:
            professor.summary_is_ai = True
            update_fields.append("summary_is_ai")
        if pending != (professor.pending_updates or []):
            professor.pending_updates = pending[:20]
            update_fields.append("pending_updates")
        professor.last_verified = retrieved_at
        update_fields.extend(["last_verified", "updated_at"])
        professor.save(update_fields=sorted(set(update_fields)))
        counters["professors_updated"] += 1

    _ingest_research_links(professor, raw, retrieved_at, counters)
    touched_professors.add(professor.pk)

    # ---- laboratory -----------------------------------------------------
    laboratory = None
    if lab_name:
        lab_key = f"lab:{_norm(lab_name)}|{_norm(department.name if department else '')}"
        laboratory = Laboratory.objects.filter(identity_key=lab_key).first()
        if laboratory is None:
            laboratory = Laboratory.objects.create(
                identity_key=lab_key[:255],
                name=lab_name[:200],
                department=department,
                professor=professor,
                source_url=profile_url[:500],
                source_urls=sources,
                verification_status=Laboratory.VerificationStatus.NEEDS_REVIEW,
                is_published=False,
                last_verified=retrieved_at,
            )
            counters["laboratories_created"] += 1
        else:
            changed = False
            # A curated association is never replaced by a later scrape. New
            # labs (no primary professor) can still be populated normally.
            if professor and laboratory.professor_id is None:
                laboratory.professor = professor
                changed = True
            if not laboratory.description and _text(research.get("lab_description")):
                laboratory.description = _text(research.get("lab_description"))
                changed = True
            merged = _merge_urls(laboratory.source_urls, sources)
            if merged != (laboratory.source_urls or []):
                laboratory.source_urls = merged
                changed = True
            laboratory.last_verified = retrieved_at
            laboratory.save()
            counters["laboratories_updated"] += 1
        touched_labs.add(laboratory.pk)

    # ---- opportunity ----------------------------------------------------
    external_key = f"scraper:{professor.identity_key}"[:255]
    incoming_status, availability_note = _category_to_status(opportunity_raw, has_research)
    analysis_failed = (
        str(analysis.get("status") or "").lower() == "failed"
        or str(opportunity_raw.get("status") or "").lower() == "failed"
    )
    if analysis_failed and incoming_status is None:
        incoming_status = STATUS.NEEDS_REVIEW

    evidence = _sanitize_evidence(opportunity_raw.get("evidence"))
    confidence = opportunity_raw.get("confidence")
    try:
        confidence = int(confidence) if confidence is not None else None
    except (TypeError, ValueError):
        confidence = None

    source_url = profile_url or (sources[0] if sources else scan_url)
    requirements = _merge_terms(
        research.get("technologies"),
        research.get("ai_technologies"),
        research.get("methodologies"),
        research.get("ai_methodologies"),
    )

    existing = ResearchOpportunity.objects.filter(external_key=external_key).first()
    preserved_active = False
    final_status = incoming_status or STATUS.NEEDS_REVIEW
    if existing is not None:
        if existing.status == STATUS.ACTIVE and final_status != STATUS.ACTIVE:
            # Absence of evidence is not evidence of closure.
            final_status = STATUS.ACTIVE
            preserved_active = True
        if final_status == STATUS.NEEDS_REVIEW and existing.status in (
            STATUS.ACTIVE,
            STATUS.POTENTIAL,
        ) and analysis_failed:
            final_status = existing.status
        protected = set(existing.professor_edited_fields or [])
        fields = {
            "professor": professor,
            "laboratory": laboratory,
            "department": department,
            "status": final_status,
            "last_verified": retrieved_at,
        }
        for field, value in (
            ("availability_note", availability_note[:250] if availability_note else ""),
            ("requirements", requirements),
            ("confidence", confidence),
        ):
            if field in protected:
                continue
            if value and getattr(existing, field) != value:
                fields[field] = value
        if evidence and "evidence" not in protected:
            fields["evidence"] = evidence
        if source_url and "source_url" not in protected:
            fields["source_url"] = source_url[:500]
        for field, value in fields.items():
            setattr(existing, field, value)
        existing.save()
        opportunity = existing
        counters["opportunities_updated"] += 1
    else:
        opportunity = ResearchOpportunity.objects.create(
            external_key=external_key,
            professor=professor,
            laboratory=laboratory,
            department=department,
            origin=ResearchOpportunity.Origin.SCRAPER,
            status=final_status,
            availability_note=availability_note[:250],
            confidence=confidence,
            evidence=evidence,
            requirements=requirements,
            source_url=source_url[:500],
            first_seen=retrieved_at,
            last_verified=retrieved_at,
            # Scraped findings are visible immediately; the professor can edit
            # or close them at any time. No approval step is required.
            publication_state=ResearchOpportunity.PublicationState.PUBLISHED,
            posted_at=retrieved_at,
        )
        counters["opportunities_created"] += 1

    if opportunity.status == STATUS.ACTIVE:
        counters["openings"] += 1

    # ---- review flags ---------------------------------------------------
    if analysis_failed:
        if _queue_review(
            run,
            ReviewQueue.Reason.AI_FAILED,
            f"AI analysis failed for {professor.name}: {analysis.get('error') or 'no analysis produced'}",
            professor=professor,
            opportunity=opportunity,
            source_url=source_url,
        ):
            counters["reviews_created"] += 1
    if preserved_active:
        if _queue_review(
            run,
            ReviewQueue.Reason.STATUS_UNCERTAIN,
            (
                "The latest crawl did not re-confirm the documented opening. "
                "The previous ACTIVE status was preserved until a human verifies it."
            ),
            professor=professor,
            opportunity=opportunity,
            source_url=source_url,
        ):
            counters["reviews_created"] += 1
    if not professor.email and not professor.profile_url:
        if _queue_review(
            run,
            ReviewQueue.Reason.MISSING_CONTACT,
            "No email or profile URL is available for this professor.",
            professor=professor,
            opportunity=opportunity,
            source_url=source_url,
        ):
            counters["reviews_created"] += 1

    counters["professors_processed"] += 1


def ingest_result(
    run: ScraperRun,
    path: str | Path,
    retrieved_at=None,
    *,
    enrich_links: bool = False,
) -> dict:
    """Read a research_results.json file and upsert all records for one run."""
    result_path = Path(path)
    try:
        raw = json.loads(result_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise IngestError(f"Could not read scraper result file: {exc}") from exc
    if not isinstance(raw, dict) or not isinstance(raw.get("professors"), list):
        raise IngestError(
            "The result file is not a scraper research_results.json document."
        )

    scan = raw.get("scan") or {}
    retrieved_at = retrieved_at or timezone.now()
    counters = {
        "professors_processed": 0,
        "professors_created": 0,
        "professors_updated": 0,
        "professors_excluded": 0,
        "skip_reasons": {
            "ineligible_title": 0,
            "ambiguous_title": 0,
            "identity_uncertain": 0,
            "record_error": 0,
        },
        "laboratories_created": 0,
        "laboratories_updated": 0,
        "opportunities_created": 0,
        "opportunities_updated": 0,
        "openings": 0,
        "reviews_created": 0,
        "people_count_warning": "",
        "research_links_created": 0,
        "research_links_updated": 0,
        "research_links_unchanged": 0,
        "research_links_preserved": 0,
        "research_links_deactivated": 0,
        "research_links_absent": 0,
        "research_links_checked": 0,
        "research_links_dead": 0,
        "research_links_unchecked": 0,
        "research_links_skipped": 0,
        "research_links_promoted_lab": 0,
        "errors": [],
    }
    touched_labs: set[int] = set()
    touched_professors: set[int] = set()
    scan_url = _text(scan.get("final_url") or scan.get("url"))

    with transaction.atomic():
        for raw_professor in raw["professors"]:
            if not isinstance(raw_professor, dict):
                continue
            try:
                with transaction.atomic():
                    _ingest_professor(
                        raw_professor,
                        run,
                        retrieved_at,
                        scan_url,
                        counters,
                        touched_labs,
                        touched_professors,
                    )
            except Exception as exc:  # one bad record must not discard the run
                logger.exception("Failed to ingest professor %s", raw_professor.get("name"))
                counters["errors"].append(
                    f"{raw_professor.get('name') or 'Unknown'}: {type(exc).__name__}: {exc}"
                )
                counters["skip_reasons"]["record_error"] += 1
                if _queue_review(
                    run,
                    ReviewQueue.Reason.OTHER,
                    f"Ingestion error: {type(exc).__name__}: {exc}",
                    source_url=_text(raw_professor.get("profile_url")),
                ):
                    counters["reviews_created"] += 1

        # Crawl errors are review candidates; ordinary non-academic exclusions
        # are an intentional filter and are not queued.
        crawl = raw.get("crawl") or {}
        for item in (crawl.get("manual_review") or [])[:40]:
            if not isinstance(item, dict):
                continue
            reason = _text(item.get("reason"))
            if reason == "excluded_non_academic_person":
                continue
            professor = None
            name = _text(item.get("professor"))
            if name:
                professor = Professor.objects.filter(name__iexact=name).first()
            source = _text(item.get("url"))
            if professor is None and source:
                professor = Professor.objects.filter(profile_url__iexact=source).first()
            detail = _text(item.get("detail")) or reason or "Page needs manual review"
            if reason == "insufficient_academic_evidence":
                review_reason = ReviewQueue.Reason.INSUFFICIENT_ACADEMIC_EVIDENCE
            elif reason in {"name_only_duplicate", "identity_uncertain"}:
                review_reason = ReviewQueue.Reason.IDENTITY_UNCERTAIN
            elif reason in {"title_uncertain", "missing_title"}:
                review_reason = ReviewQueue.Reason.TITLE_UNCERTAIN
            else:
                review_reason = ReviewQueue.Reason.CRAWL_ERROR
            if _queue_review(
                run,
                review_reason,
                f"{reason or 'crawl_issue'}: {detail}",
                professor=professor,
                source_url=source,
            ):
                counters["reviews_created"] += 1

    if enrich_links and touched_professors:
        from .link_health import enrich_links as run_link_enrichment

        counters.update(run_link_enrichment(professor_ids=touched_professors))

    scan_stats = scan.get("stats") or {}
    stats = {
        "scan_id": _text(scan.get("id")),
        "scan_url": scan_url,
        "schema_version": raw.get("schema_version"),
        "summary": scan.get("summary") or {},
        "warnings": scan.get("warnings") or [],
        "ai": scan.get("ai") or {},
        "crawl_stats": scan_stats,
        "ingest": counters,
        "skip_reasons": counters["skip_reasons"],
        "people_count_warning": counters["people_count_warning"],
        "retrieved_at": retrieved_at.isoformat(),
    }

    run.pages_processed = int(scan_stats.get("pages_visited") or 0)
    run.professors_found = len(
        [item for item in raw["professors"] if isinstance(item, dict)]
    )
    run.professors_imported = counters["professors_processed"]
    run.professors_created = counters["professors_created"]
    run.professors_updated = counters["professors_updated"]
    run.professors_skipped = counters["professors_excluded"]
    previous = (
        ScraperRun.objects.filter(source=run.source, status=ScraperRun.Status.COMPLETED)
        .exclude(pk=run.pk)
        .order_by("-started_at")
        .first()
    )
    if previous and previous.professors_found and run.professors_found < previous.professors_found * 0.7:
        counters["people_count_warning"] = (
            f"People count dropped from {previous.professors_found} to "
            f"{run.professors_found} ({100 * (previous.professors_found - run.professors_found) / previous.professors_found:.1f}%) "
            f"compared with run #{previous.pk}."
        )
    run.laboratories_found = len(touched_labs)
    run.openings_found = counters["openings"]
    run.review_count = counters["reviews_created"]
    run.ai_status = _text((scan.get("ai") or {}).get("status"))[:80]
    run.stats = stats
    run.result_path = str(result_path)
    run.save(
        update_fields=[
            "pages_processed",
            "professors_found",
            "professors_imported",
            "professors_created",
            "professors_updated",
            "professors_skipped",
            "laboratories_found",
            "openings_found",
            "review_count",
            "ai_status",
            "stats",
            "result_path",
        ]
    )
    logger.info(
        "Ingested scan %s: %s professors, %s labs, %s openings, %s review items",
        stats["scan_id"],
        run.professors_found,
        run.laboratories_found,
        run.openings_found,
        run.review_count,
    )
    return stats
