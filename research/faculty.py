"""Helpers that connect a faculty login to the scraped professor record.

Identity is matched by university email first and by an exact, unique full name
second. A name that matches several people is never claimed automatically.
"""

from __future__ import annotations

from django.db.models import Q
from django.utils import timezone

from research.eligibility import ELIGIBLE, classify_title
from research.models import Department, Professor


def professors_for_user(user) -> list[Professor]:
    """All professor records linked to this account."""
    return list(user.professors.all())


def link_professor_to_user(user) -> Professor | None:
    """Attach the account to its scraped record, if one can be identified."""
    existing = user.professors.first()
    if existing is not None:
        return existing

    email = (user.email or "").strip()
    if email:
        match = Professor.objects.filter(email__iexact=email).filter(
            Q(faculty_user__isnull=True) | Q(faculty_user=user)
        ).first()
        if match is not None:
            match.faculty_user = user
            match.save(update_fields=["faculty_user", "updated_at"])
            return match

    full_name = user.get_full_name().strip()
    if full_name:
        matches = list(
            Professor.objects.filter(name__iexact=full_name, faculty_user__isnull=True)[:2]
        )
        if len(matches) == 1:
            professor = matches[0]
            professor.faculty_user = user
            professor.save(update_fields=["faculty_user", "updated_at"])
            return professor
    return None


def professor_for_user(user, *, create: bool = True) -> Professor:
    """Return the professor record this faculty account manages.

    Existing behaviour is preserved: a faculty member who is not yet in the
    scraped directory can still publish opportunities under their own name.
    """
    linked = link_professor_to_user(user)
    if linked is not None:
        return linked

    from accounts.models import FacultyProfile

    profile, _ = FacultyProfile.objects.get_or_create(user=user)
    # Rank is only stored when the stated title is an eligible faculty rank, so
    # a lecturer's self-created record never appears in the research directory.
    verdict = classify_title(profile.title)
    professor = Professor.objects.create(
        identity_key=f"user:{user.pk}",
        name=user.display_name[:200],
        email=user.email,
        title=(profile.title or "")[:200],
        rank=(verdict.rank if verdict.kind == ELIGIBLE else "")[:120],
        department=profile.department,
        university="Old Dominion University",
        faculty_user=user,
        first_seen=timezone.now(),
        last_verified=timezone.now(),
    )
    if profile.department is None and not professor.department_id:
        Department.objects.get_or_create(name="Unassigned")
    return professor
