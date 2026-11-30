from __future__ import annotations

import re
import uuid

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Count, Max, Prefetch, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.decorators import faculty_required, student_required
from applications.models import Application

from .departments import is_department_unit
from .faculty import professor_for_user
from .forms import (
    AddLabAffiliationForm,
    FacultyOpportunityForm,
    LabAffiliationRoleForm,
)
from .matching import recommend_for_student
from .models import (
    Department,
    LabAffiliation,
    Laboratory,
    Professor,
    ResearchLink,
    ResearchOpportunity,
    ReviewQueue,
    expire_due_opportunities,
    split_terms,
)

STATUS_FILTERS = [
    ("all", "All research"),
    ("active", "Active openings"),
    ("potential", "Potential openings"),
    ("profiles", "General research profiles"),
    ("review", "Needs review"),
    ("expired", "Expired"),
]

STATUS_TO_VALUE = {
    "active": ResearchOpportunity.Status.ACTIVE,
    "potential": ResearchOpportunity.Status.POTENTIAL,
    "review": ResearchOpportunity.Status.NEEDS_REVIEW,
    "expired": ResearchOpportunity.Status.EXPIRED,
}

STATUS_LABELS = dict(STATUS_FILTERS)
SORT_OPTIONS = [
    ("relevance", "Relevance"),
    ("name", "Name (A–Z)"),
]
LAB_TYPE_OPTIONS = [
    ("", "All research entities"),
    (Laboratory.EntityType.LABORATORY, "Laboratories"),
    (Laboratory.EntityType.RESEARCH_GROUP, "Research groups"),
    (Laboratory.EntityType.CENTER, "Research centers"),
    (Laboratory.EntityType.INSTITUTE, "Research institutes"),
]


def _status_priority():
    from django.db.models import Case, IntegerField, Value, When

    return Case(
        When(status=ResearchOpportunity.Status.ACTIVE, then=Value(0)),
        When(status=ResearchOpportunity.Status.POTENTIAL, then=Value(1)),
        When(status=ResearchOpportunity.Status.GENERAL_PROFILE, then=Value(2)),
        When(status=ResearchOpportunity.Status.NEEDS_REVIEW, then=Value(3)),
        default=Value(4),
        output_field=IntegerField(),
    )


def _matches(opportunity: ResearchOpportunity, term: str) -> bool:
    haystack = " ".join(
        [
            opportunity.professor.name,
            opportunity.professor.research_interests,
            opportunity.professor.research_summary,
            opportunity.laboratory.name if opportunity.laboratory else "",
            opportunity.title,
            opportunity.description,
            opportunity.requirements,
            opportunity.department.name if opportunity.department else "",
        ]
    ).lower()
    return term.lower() in haystack


def _search_q(term: str) -> Q:
    """Everything a student can reasonably search by."""
    return (
        Q(name__icontains=term)
        | Q(title__icontains=term)
        | Q(rank__icontains=term)
        | Q(research_interests__icontains=term)
        | Q(research_areas__icontains=term)
        | Q(research_summary__icontains=term)
        | Q(technologies__icontains=term)
        | Q(lab_name__icontains=term)
        | Q(department__name__icontains=term)
        | Q(department__college__icontains=term)
        | Q(laboratories__name__icontains=term)
        | Q(opportunities__title__icontains=term)
        | Q(opportunities__description__icontains=term)
        | Q(opportunities__requirements__icontains=term)
    )


def _active_opportunity_q(today):
    return Q(
        opportunities__publication_state=ResearchOpportunity.PublicationState.PUBLISHED,
        opportunities__status=ResearchOpportunity.Status.ACTIVE,
    ) & (Q(opportunities__deadline__isnull=True) | Q(opportunities__deadline__gte=today))


def _explore_context(request):
    query = (request.GET.get("q") or "").strip()
    status_filter = (request.GET.get("status") or "all").strip()
    if status_filter not in {key for key, _ in STATUS_FILTERS}:
        status_filter = "all"
    department_id = (request.GET.get("department") or "").strip()
    college = (request.GET.get("college") or "").strip()
    interest = (request.GET.get("interest") or "").strip()
    show_emeritus = request.GET.get("emeritus") == "1"
    sort = (request.GET.get("sort") or "relevance").strip()
    if sort not in {key for key, _ in SORT_OPTIONS}:
        sort = "relevance"

    expire_due_opportunities()
    today = timezone.localdate()

    # Eligible faculty are the unit of the page: a professor with no documented
    # opening is still a legitimate research profile. Rows without a verified
    # rank never appear (lecturers, adjuncts, staff, ambiguous titles).
    professors = Professor.objects.filter(rank__gt="")
    if not show_emeritus:
        professors = professors.exclude(is_emeritus=True)
    professors = (
        professors.select_related("department")
        .prefetch_related(
            Prefetch(
                "opportunities",
                queryset=ResearchOpportunity.objects.select_related(
                    "laboratory", "department"
                ).order_by(_status_priority(), "-last_verified"),
            ),
            Prefetch(
                "research_links",
                queryset=ResearchLink.objects.order_by("link_type", "url"),
            ),
        )
    )

    visible = ResearchOpportunity.objects.visible()
    if status_filter == "profiles":
        professors = professors.exclude(
            opportunities__in=visible.filter(
                status__in=[
                    ResearchOpportunity.Status.ACTIVE,
                    ResearchOpportunity.Status.POTENTIAL,
                ]
            )
        )
    elif status_filter == "expired":
        professors = professors.filter(
            opportunities__status=ResearchOpportunity.Status.EXPIRED
        )
    elif status_filter in STATUS_TO_VALUE:
        professors = professors.filter(
            opportunities__in=visible.filter(status=STATUS_TO_VALUE[status_filter])
        )

    # A record whose stored department is really a title, office or college is
    # held out until its directory is re-imported; it is never shown under a
    # fake department.
    invalid_department_ids = [
        department.pk
        for department in Department.objects.all()
        if not is_department_unit(department.name)
    ]
    if invalid_department_ids:
        professors = professors.exclude(department_id__in=invalid_department_ids)

    if department_id.isdigit():
        professors = professors.filter(department_id=int(department_id))
    if college:
        professors = professors.filter(department__college=college)

    for term in (query, interest):
        if term:
            professors = professors.filter(_search_q(term))

    professors = professors.annotate(
        openings=Count(
            "opportunities", filter=_active_opportunity_q(today), distinct=True
        )
    ).distinct().order_by("name", "pk")

    results = list(professors)
    for professor in results:
        published = [item for item in professor.opportunities.all() if item.is_published]
        active = [
            item for item in published if item.status == ResearchOpportunity.Status.ACTIVE
        ]
        potential = [
            item for item in published if item.status == ResearchOpportunity.Status.POTENTIAL
        ]
        # ``needs_review`` placeholders are administrative workflow records, not
        # public opportunities. A professor with only a placeholder is shown as
        # a research profile, never as recruiting.
        displayable = active + potential
        primary = displayable[0] if displayable else None
        professor.published_opportunities = displayable
        professor.opening_count = len(active)
        professor.active_opportunity = active[0] if active else None
        professor.primary_opportunity = primary

        # Research links are the primary source for the card and the default
        # ordering. A legacy website field is only used when no ResearchLink
        # row exists at all, so a dead/removed link does not resurrect stale
        # legacy data.
        all_links = list(professor.research_links.all())
        active_links = [link for link in all_links if link.is_active]
        lab_link = next(
            (link for link in active_links if link.link_type == ResearchLink.LinkType.LAB),
            None,
        )
        other_link = next(
            (
                link
                for link in active_links
                if link.link_type
                in {ResearchLink.LinkType.RESEARCH_PAGE, ResearchLink.LinkType.PERSONAL_SITE}
            ),
            None,
        )
        website_url = ""
        website_label = ""
        tier = 3
        if lab_link is not None:
            website_url = lab_link.url
            website_label = "Lab website"
            tier = 1
        elif other_link is not None:
            website_url = other_link.url
            website_label = "Website"
            tier = 2
        elif not all_links:
            if professor.lab_website:
                website_url = professor.lab_website
                website_label = "Lab website"
                tier = 1
            elif professor.personal_website:
                website_url = professor.personal_website
                website_label = "Website"
                tier = 2
        professor.explore_website_url = website_url
        professor.explore_website_label = website_label
        professor.explore_tier = tier

    if sort != "name":
        results.sort(
            key=lambda professor: (
                professor.explore_tier,
                professor.name.casefold(),
                professor.pk,
            )
        )

    # Department navigation is generated from the actual eligible records.
    # Count visible professors per department instead of excluding the whole
    # department when any one of its professors is emeritus. The latter would
    # hide an active department such as Computer Science entirely.
    visible_faculty_q = Q(professors__rank__gt="")
    if not show_emeritus:
        visible_faculty_q &= Q(professors__is_emeritus=False)
    visible_opening_q = Q(
        professors__opportunities__publication_state=ResearchOpportunity.PublicationState.PUBLISHED,
        professors__opportunities__status=ResearchOpportunity.Status.ACTIVE,
    ) & (
        Q(professors__opportunities__deadline__isnull=True)
        | Q(professors__opportunities__deadline__gte=today)
    )
    dept_qs = Department.objects.annotate(
        faculty_count=Count("professors", filter=visible_faculty_q, distinct=True),
        opening_count=Count(
            "professors__opportunities",
            filter=visible_faculty_q & visible_opening_q,
            distinct=True,
        ),
    ).filter(faculty_count__gt=0).order_by("name")
    dept_rows = [
        department for department in dept_qs if is_department_unit(department.name)
    ]
    grouped: dict[str, list] = {}
    for department in dept_rows:
        key = (department.college or "").strip() or "Other research units"
        grouped.setdefault(key, []).append(department)
    college_groups = []
    for name in sorted(grouped, key=lambda value: (value == "Other research units", value.lower())):
        departments = grouped[name]
        college_groups.append(
            {
                "college": name,
                "departments": departments,
                "count": sum(item.faculty_count for item in departments),
                "openings": sum(item.opening_count for item in departments),
                "selected": name == college,
                "has_selected": any(
                    str(item.pk) == department_id for item in departments
                ),
            }
        )
    colleges = [
        {
            "name": group["college"],
            "count": group["count"],
            "selected": group["college"] == college,
        }
        for group in college_groups
    ]
    selected_department = next(
        (item for item in dept_rows if str(item.pk) == department_id), None
    )

    total_qs = Professor.objects.filter(rank__gt="").exclude(
        department_id__in=invalid_department_ids
    )
    if not show_emeritus:
        total_qs = total_qs.exclude(is_emeritus=True)
    total_faculty = total_qs.count()
    last_verified = max(
        (professor.last_verified for professor in results), default=None
    )

    params = request.GET.copy()
    params.pop("partial", None)

    def without(*keys: str) -> str:
        clone = params.copy()
        for key in keys:
            clone.pop(key, None)
        return clone.urlencode()

    return {
        "results": results,
        "result_count": len(results),
        "opening_count": sum(professor.opening_count for professor in results),
        "total_faculty": total_faculty,
        "query": query,
        "status_filter": status_filter,
        "status_label": STATUS_LABELS.get(status_filter, "All research"),
        "status_filters": STATUS_FILTERS,
        "sort": sort,
        "sort_options": SORT_OPTIONS,
        "departments": dept_rows,
        "college_groups": college_groups,
        "colleges": colleges,
        "selected_college": college,
        "selected_department": department_id,
        "selected_department_obj": selected_department,
        "interest": interest,
        "show_emeritus": show_emeritus,
        "last_verified": last_verified,
        "querystring": params.urlencode(),
        "qs_no_department": without("department"),
        "qs_no_college": without("college"),
        "qs_no_status": without("status"),
        "qs_no_query": without("q", "interest"),
        "qs_toggle_emeritus": without("emeritus"),
    }


def _public_lab_affiliations():
    return (
        LabAffiliation.objects.filter(is_active=True, is_verified=True)
        .select_related("professor", "professor__department")
        .order_by("-is_primary", "professor__name")
    )


def _public_labs():
    return (
        Laboratory.objects.filter(
            is_published=True,
            is_excluded=False,
            verification_status=Laboratory.VerificationStatus.VERIFIED,
        )
        .select_related("department")
        .prefetch_related(
            Prefetch(
                "affiliations",
                queryset=_public_lab_affiliations(),
                to_attr="public_affiliations",
            )
        )
    )


def _labs_context(request):
    query = (request.GET.get("q") or "").strip()
    department_id = (request.GET.get("department") or "").strip()
    entity_type = (request.GET.get("type") or "").strip()
    valid_types = {value for value, _ in LAB_TYPE_OPTIONS if value}
    if entity_type not in valid_types:
        entity_type = ""

    base = _public_labs()
    results = base
    if query:
        results = results.filter(
            Q(name__icontains=query)
            | Q(aliases_text__icontains=query)
            | Q(description__icontains=query)
            | Q(department__name__icontains=query)
            | Q(college__icontains=query)
            | Q(affiliations__professor__name__icontains=query)
        ).distinct()
    if entity_type:
        results = results.filter(entity_type=entity_type)
    if department_id.isdigit():
        results = results.filter(department_id=int(department_id))

    results = list(results.order_by("name", "pk"))

    type_counts = {
        value: base.filter(entity_type=value).count()
        for value, _ in LAB_TYPE_OPTIONS
        if value
    }
    type_options = [
        {
            "value": value,
            "label": label,
            "count": type_counts.get(value, base.count()),
        }
        for value, label in LAB_TYPE_OPTIONS
    ]

    dept_qs = base.values("department_id", "department__name", "college").annotate(
        total=Count("id")
    ).order_by("college", "department__name")
    department_rows = []
    for row in dept_qs:
        department_rows.append(
            {
                "pk": row["department_id"],
                "name": row["department__name"] or "Unassigned research unit",
                "college": row["college"] or "Other research units",
                "total": row["total"],
            }
        )
    grouped: dict[str, list] = {}
    for row in department_rows:
        grouped.setdefault(row["college"], []).append(row)
    college_groups = [
        {
            "college": college,
            "departments": rows,
            "count": sum(row["total"] for row in rows),
            "has_selected": any(str(row["pk"]) == department_id for row in rows),
        }
        for college, rows in sorted(
            grouped.items(), key=lambda item: (item[0] == "Other research units", item[0].lower())
        )
    ]
    selected_department = next(
        (row for row in department_rows if str(row["pk"]) == department_id), None
    )

    params = request.GET.copy()
    params.pop("partial", None)

    def without(*keys: str) -> str:
        clone = params.copy()
        for key in keys:
            clone.pop(key, None)
        return clone.urlencode()

    return {
        "results": results,
        "result_count": len(results),
        "total_labs": base.count(),
        "query": query,
        "entity_type": entity_type,
        "selected_type_label": dict(LAB_TYPE_OPTIONS).get(entity_type, "All research entities"),
        "type_options": type_options,
        "type_count": type_counts.get(entity_type, base.count()),
        "departments": department_rows,
        "college_groups": college_groups,
        "selected_department": department_id,
        "selected_department_obj": selected_department,
        "last_verified": base.aggregate(Max("last_verified"))["last_verified__max"],
        "qs_no_department": without("department"),
        "qs_no_type": without("type"),
        "qs_no_query": without("q"),
    }


@login_required
def labs_directory(request):
    return render(request, "labs.html", _labs_context(request))


@login_required
def lab_detail(request, pk: int):
    lab = get_object_or_404(_public_labs(), pk=pk)
    return render(
        request,
        "lab_detail.html",
        {
            "lab": lab,
            "affiliations": getattr(lab, "public_affiliations", []),
            "evidence": lab.evidence or [],
            "source_urls": list(dict.fromkeys(lab.source_urls or [])),
        },
    )


@login_required
def explore(request):
    return render(request, "explore.html", _explore_context(request))


@login_required
def explore_results(request):
    context = _explore_context(request)
    context["is_partial"] = True
    return render(request, "partials/professor_grid.html", context)


@login_required
def professor_detail(request, pk: int):
    """A sourced faculty page built only from imported database fields."""
    professor = get_object_or_404(
        Professor.objects.select_related("department").prefetch_related(
            "research_links", "laboratories", "opportunities"
        ),
        pk=pk,
    )
    if not professor.rank or (
        professor.is_emeritus and request.GET.get("emeritus") != "1"
    ):
        raise Http404("Faculty record not found")
    if professor.department_id and not is_department_unit(professor.department.name):
        raise Http404("Faculty record not found")

    published = [item for item in professor.opportunities.all() if item.is_published]
    active = [
        item for item in published if item.status == ResearchOpportunity.Status.ACTIVE
    ]
    potential = [
        item
        for item in published
        if item.status == ResearchOpportunity.Status.POTENTIAL
    ]
    public_opportunities = active + potential
    research_links = [link for link in professor.research_links.all() if link.is_active]
    lab_links = [
        link
        for link in research_links
        if link.link_type == ResearchLink.LinkType.LAB
    ]
    other_links = [
        link
        for link in research_links
        if link.link_type
        in {
            ResearchLink.LinkType.RESEARCH_PAGE,
            ResearchLink.LinkType.PERSONAL_SITE,
            ResearchLink.LinkType.PUBLICATIONS,
        }
    ]
    source_urls = list(dict.fromkeys(professor.source_urls or []))
    ai_summary = getattr(professor, "ai_summary", None)
    return render(
        request,
        "professor_detail.html",
        {
            "professor": professor,
            "ai_summary": ai_summary,
            "active_opportunities": active,
            "potential_opportunities": potential,
            "published_opportunities": public_opportunities,
            "research_links": research_links,
            "lab_links": lab_links,
            "other_links": other_links,
            "source_urls": source_urls,
            "interest_tags": professor.topic_terms[:24],
            "technology_tags": professor.technology_terms[:16],
        },
    )


@student_required
def student_dashboard(request):
    profile = getattr(request.user, "student_profile", None)
    if profile is None:
        from accounts.models import StudentProfile

        profile, _ = StudentProfile.objects.get_or_create(user=request.user)

    expire_due_opportunities()
    recommendations = recommend_for_student(profile, limit=5)
    application_count = request.user.applications.count()
    active_count = (
        ResearchOpportunity.objects.visible()
        .filter(status=ResearchOpportunity.Status.ACTIVE)
        .count()
    )
    potential_count = (
        ResearchOpportunity.objects.visible()
        .filter(status=ResearchOpportunity.Status.POTENTIAL)
        .count()
    )
    recent = (
        ResearchOpportunity.objects.visible()
        .select_related("professor", "laboratory", "department")
        .order_by(_status_priority(), "-last_verified")[:6]
    )
    applied_ids = set(
        request.user.applications.values_list("opportunity_id", flat=True)
    )
    return render(
        request,
        "dashboard.html",
        {
            "profile": profile,
            "completeness": profile.completeness(),
            "recommendations": recommendations,
            "application_count": application_count,
            "active_count": active_count,
            "potential_count": potential_count,
            "recent": recent,
            "applied_ids": applied_ids,
            "interest_tags": profile.interest_terms[:8],
            "skill_tags": profile.skill_terms[:8],
            "notifications": request.user.notifications.filter(is_read=False)[:4],
        },
    )


@login_required
def opportunity_detail(request, pk: int):
    opportunity = get_object_or_404(
        ResearchOpportunity.objects.select_related(
            "professor", "laboratory", "department", "professor__department"
        ),
        pk=pk,
    )
    user_application = None
    if request.user.is_student:
        user_application = Application.objects.filter(
            student=request.user, opportunity=opportunity
        ).first()
    other_opportunities = (
        ResearchOpportunity.objects.filter(professor=opportunity.professor)
        .exclude(pk=opportunity.pk)
        .exclude(status=ResearchOpportunity.Status.EXPIRED)
        .select_related("laboratory")[:3]
    )
    return render(
        request,
        "opportunity_detail.html",
        {
            "opportunity": opportunity,
            "professor": opportunity.professor,
            "laboratory": opportunity.laboratory,
            "interest_tags": opportunity.professor.interest_terms[:12],
            "technology_tags": opportunity.professor.technology_terms[:12],
            "requirement_tags": split_terms(opportunity.requirements)[:12],
            "user_application": user_application,
            "other_opportunities": other_opportunities,
            "contact_email": opportunity.professor.email,
            "mailto_subject": (
                f"Undergraduate research inquiry — {request.user.display_name}"
            ),
        },
    )


# ---------------------------------------------------------------------------
# Professor workspace: scraped profile, opportunities, applicants, ranking
# ---------------------------------------------------------------------------

EDITABLE_PROFESSOR_FIELDS = {
    "name",
    "title",
    "email",
    "department",
    "research_interests",
    "research_areas",
    "research_summary",
    "lab_name",
    "lab_website",
    "personal_website",
    "profile_url",
}


def _owned_opportunities(user):
    """Every opportunity attached to this faculty member (scraped or manual)."""
    return ResearchOpportunity.objects.filter(
        professor__faculty_user=user
    ).select_related("laboratory", "department", "professor")


def _form_opportunity_context(request, professor, form, opportunity=None, is_new=True):
    return {
        "form": form,
        "professor": professor,
        "opportunity": opportunity,
        "is_new": is_new,
        "action": request.POST.get("action", "save") if request.method == "POST" else "save",
    }


def _save_opportunity(form, professor, opportunity, *, is_new, action, user):
    form.apply_to_instance(opportunity)
    opportunity.custom_questions = form.cleaned_data.get("custom_questions") or []
    if is_new:
        opportunity.external_key = f"manual:{uuid.uuid4().hex}"[:255]
        opportunity.origin = ResearchOpportunity.Origin.MANUAL
        opportunity.created_by = user
        opportunity.professor_edited_fields = []
        opportunity.availability_note = "Published directly by the professor"
    else:
        # Everything the professor saved through this form becomes
        # professor-owned: a later crawl offers changes instead of overwriting.
        edited = set(form.Meta.fields) - {"laboratory"}
        edited.add("custom_questions")
        opportunity.professor_edited_fields = sorted(
            set(opportunity.professor_edited_fields or []) | edited
        )
    opportunity.professor = professor
    opportunity.department = professor.department or opportunity.department
    if action == "publish":
        opportunity.publication_state = ResearchOpportunity.PublicationState.PUBLISHED
        opportunity.posted_at = opportunity.posted_at or timezone.now()
        opportunity.closed_at = None
    elif action == "close":
        opportunity.publication_state = ResearchOpportunity.PublicationState.CLOSED
        opportunity.closed_at = timezone.now()
    elif action == "draft" or is_new:
        opportunity.publication_state = ResearchOpportunity.PublicationState.DRAFT
    # "save" on an existing listing keeps its current publication state.
    opportunity.last_verified = opportunity.last_verified or timezone.now()
    opportunity.save()
    return opportunity


@faculty_required
def faculty_labs(request):
    """Faculty can adjust their own affiliations without editing source evidence."""
    professor = professor_for_user(request.user)
    add_form = AddLabAffiliationForm()

    if request.method == "POST":
        action = request.POST.get("action")
        if action == "add":
            add_form = AddLabAffiliationForm(request.POST)
            if add_form.is_valid():
                laboratory = add_form.cleaned_data["laboratory"]
                affiliation, created = LabAffiliation.objects.get_or_create(
                    laboratory=laboratory,
                    professor=professor,
                    defaults={
                        "role": add_form.cleaned_data["role"],
                        "source_url": professor.profile_url,
                        "evidence": (
                            "Faculty self-service affiliation request; "
                            "pending directory verification."
                        ),
                        "is_verified": False,
                        "is_faculty_edited": True,
                        "is_active": True,
                    },
                )
                if created:
                    messages.success(
                        request,
                        "Affiliation submitted for review. It will appear publicly after verification.",
                    )
                elif not affiliation.is_active:
                    affiliation.is_active = True
                    affiliation.is_faculty_edited = True
                    affiliation.save(
                        update_fields=["is_active", "is_faculty_edited", "updated_at"]
                    )
                    messages.success(request, "Affiliation restored to your profile.")
                else:
                    messages.info(request, "That affiliation is already listed.")
                return redirect("faculty_labs")
        elif action in {"role", "toggle"}:
            affiliation = get_object_or_404(
                LabAffiliation.objects.select_related("laboratory"),
                pk=request.POST.get("affiliation_id"),
                professor=professor,
            )
            if action == "role":
                role_form = LabAffiliationRoleForm(request.POST, instance=affiliation)
                if role_form.is_valid():
                    affiliation = role_form.save(commit=False)
                    affiliation.is_faculty_edited = True
                    affiliation.save(update_fields=["role", "is_faculty_edited", "updated_at"])
                    messages.success(request, "Affiliation role updated.")
                else:
                    messages.error(request, "Choose a valid affiliation role.")
            else:
                affiliation.is_active = not affiliation.is_active
                affiliation.is_faculty_edited = True
                affiliation.save(
                    update_fields=["is_active", "is_faculty_edited", "updated_at"]
                )
                messages.success(
                    request,
                    "Affiliation hidden from the public directory."
                    if not affiliation.is_active
                    else "Affiliation shown again.",
                )
            return redirect("faculty_labs")

    affiliations = list(
        professor.lab_affiliations.select_related(
            "laboratory", "laboratory__department"
        ).order_by("-is_active", "laboratory__name")
    )
    affiliation_rows = [
        {"affiliation": affiliation, "form": LabAffiliationRoleForm(instance=affiliation)}
        for affiliation in affiliations
    ]
    return render(
        request,
        "faculty/labs.html",
        {
            "professor": professor,
            "active": "labs",
            "add_form": add_form,
            "affiliation_rows": affiliation_rows,
            "published_labs_count": _public_labs().count(),
            "pending_count": sum(
                1
                for affiliation in affiliations
                if affiliation.is_active and not affiliation.is_verified
            ),
        },
    )


@faculty_required
def faculty_opportunities(request):
    professor = professor_for_user(request.user)
    expire_due_opportunities()
    opportunities = list(_owned_opportunities(request.user).order_by("-updated_at"))
    return render(
        request,
        "faculty/opportunities.html",
        {
            "professor": professor,
            "opportunities": opportunities,
            "published": [o for o in opportunities if o.is_published],
            "drafts": [o for o in opportunities if o.is_draft],
            "laboratories": professor.laboratories.all(),
            "draft_count": len([o for o in opportunities if o.is_draft]),
            "applicant_count": Application.objects.filter(
                professor__faculty_user=request.user
            )
            .exclude(status=Application.Status.REJECTED)
            .count(),
            "scraped_count": len(
                [o for o in opportunities if o.origin == ResearchOpportunity.Origin.SCRAPER]
            ),
        },
    )


@faculty_required
def faculty_opportunity_new(request):
    professor = professor_for_user(request.user)
    if request.method == "POST":
        form = FacultyOpportunityForm(request.POST, professor=professor)
        action = request.POST.get("action", "save")
        if form.is_valid():
            if action == "publish" and not form.cleaned_data.get("title"):
                form.add_error("title", "A published opportunity needs a title.")
            elif action == "publish" and len(
                (form.cleaned_data.get("description") or "").strip()
            ) < 20:
                form.add_error(
                    "description",
                    "Add a short description (at least 20 characters) before publishing.",
                )
            elif action == "publish" and form.cleaned_data.get("deadline_is_past"):
                form.add_error(
                    "deadline", "Choose today or a later date, or leave the deadline empty."
                )
            else:
                opportunity = ResearchOpportunity(professor=professor)
                _save_opportunity(
                    form,
                    professor,
                    opportunity,
                    is_new=True,
                    action=action,
                    user=request.user,
                )
                if action == "publish":
                    messages.success(
                        request,
                        "Opportunity published. It is now visible on the student dashboard.",
                    )
                else:
                    messages.success(request, "Draft saved. Publish it when it is ready.")
                return redirect("faculty_opportunities")
    else:
        form = FacultyOpportunityForm(professor=professor)
    return render(
        request,
        "faculty/opportunity_form.html",
        _form_opportunity_context(request, professor, form),
    )


@faculty_required
def faculty_opportunity_edit(request, pk: int):
    professor = professor_for_user(request.user)
    opportunity = get_object_or_404(_owned_opportunities(request.user), pk=pk)
    if request.method == "POST":
        form = FacultyOpportunityForm(request.POST, instance=opportunity, professor=professor)
        action = request.POST.get("action", "save")
        if form.is_valid():
            if action == "publish" and not form.cleaned_data.get("title"):
                form.add_error("title", "A published opportunity needs a title.")
            elif action == "publish" and len(
                (form.cleaned_data.get("description") or "").strip()
            ) < 20:
                form.add_error(
                    "description",
                    "Add a short description (at least 20 characters) before publishing.",
                )
            elif action == "publish" and form.cleaned_data.get("deadline_is_past"):
                form.add_error(
                    "deadline", "Choose today or a later date, or leave the deadline empty."
                )
            else:
                _save_opportunity(
                    form,
                    professor,
                    opportunity,
                    is_new=False,
                    action=action,
                    user=request.user,
                )
                messages.success(
                    request,
                    "Your changes were saved and the student-facing listing is updated.",
                )
                return redirect("faculty_opportunities")
    else:
        form = FacultyOpportunityForm(instance=opportunity, professor=professor)
    return render(
        request,
        "faculty/opportunity_form.html",
        _form_opportunity_context(request, professor, form, opportunity, is_new=False),
    )


@faculty_required
@require_POST
def faculty_opportunity_publish(request, pk: int):
    opportunity = get_object_or_404(_owned_opportunities(request.user), pk=pk)
    if opportunity.publication_state == ResearchOpportunity.PublicationState.EXPIRED:
        messages.warning(
            request,
            "That posting expired. Open it and set a new deadline to repost it.",
        )
        return redirect("faculty_opportunity_edit", pk=opportunity.pk)
    if opportunity.deadline_passed:
        messages.warning(request, "Set a new deadline before republishing.")
        return redirect("faculty_opportunity_edit", pk=opportunity.pk)
    opportunity.publication_state = ResearchOpportunity.PublicationState.PUBLISHED
    opportunity.posted_at = opportunity.posted_at or timezone.now()
    opportunity.closed_at = None
    opportunity.save(
        update_fields=["publication_state", "posted_at", "closed_at", "updated_at"]
    )
    messages.success(request, "Opportunity is published to students.")
    return redirect(request.POST.get("next") or "faculty_opportunities")


@faculty_required
@require_POST
def faculty_opportunity_unpublish(request, pk: int):
    opportunity = get_object_or_404(_owned_opportunities(request.user), pk=pk)
    opportunity.publication_state = ResearchOpportunity.PublicationState.DRAFT
    opportunity.save(update_fields=["publication_state", "updated_at"])
    messages.success(request, "Opportunity moved to drafts. Students can no longer see it.")
    return redirect(request.POST.get("next") or "faculty_opportunities")


@faculty_required
@require_POST
def faculty_opportunity_close(request, pk: int):
    opportunity = get_object_or_404(_owned_opportunities(request.user), pk=pk)
    opportunity.publication_state = ResearchOpportunity.PublicationState.CLOSED
    opportunity.closed_at = timezone.now()
    opportunity.save(update_fields=["publication_state", "closed_at", "updated_at"])
    messages.success(
        request,
        "Opportunity closed. The record and its applications are preserved.",
    )
    return redirect(request.POST.get("next") or "faculty_opportunities")


@faculty_required
@require_POST
def faculty_opportunity_reopen(request, pk: int):
    opportunity = get_object_or_404(_owned_opportunities(request.user), pk=pk)
    if opportunity.deadline and opportunity.deadline < timezone.localdate():
        opportunity.deadline = None
    opportunity.publication_state = ResearchOpportunity.PublicationState.PUBLISHED
    opportunity.status = ResearchOpportunity.Status.ACTIVE
    opportunity.closed_at = None
    opportunity.posted_at = timezone.now()
    opportunity.save(
        update_fields=[
            "deadline",
            "publication_state",
            "status",
            "closed_at",
            "posted_at",
            "updated_at",
        ]
    )
    messages.success(
        request, "Opportunity reposted and open for applications again."
    )
    return redirect("faculty_opportunities")


@faculty_required
@require_POST
def faculty_scraped_update(request):
    """Accept or dismiss a newer scraped value for a professor-edited field."""
    professor = professor_for_user(request.user)
    field = (request.POST.get("field") or "").strip()
    action = request.POST.get("action")
    if field not in EDITABLE_PROFESSOR_FIELDS:
        messages.error(request, "That update could not be applied.")
        return redirect("faculty_dashboard")
    pending = list(professor.pending_updates or [])
    item = next((entry for entry in pending if entry.get("field") == field), None)
    if item is None:
        messages.info(request, "That update is no longer available.")
        return redirect("faculty_dashboard")
    if action == "accept":
        setattr(professor, field, item.get("scraped") or "")
        professor.save(update_fields=[field, "updated_at"])
        messages.success(request, f"Updated {item.get('label', field)}.")
    else:
        messages.success(request, "Scraped update dismissed. Your information was kept.")
    professor.pending_updates = [entry for entry in pending if entry.get("field") != field]
    professor.save(update_fields=["pending_updates", "updated_at"])
    return redirect("faculty_dashboard")


# ---------------------------------------------------------------------------
# Applicants and optional AI ranking
# ---------------------------------------------------------------------------


def _application_queryset(user):
    return Application.objects.filter(professor__faculty_user=user).select_related(
        "student",
        "student__student_profile",
        "opportunity",
        "opportunity__laboratory",
        "professor",
        "resume",
    )


def _attach_rankings(applications):
    from applications.models import ApplicantRanking

    applications = list(applications)
    rankings = {
        ranking.application_id: ranking
        for ranking in ApplicantRanking.objects.filter(application__in=applications)
    }
    for application in applications:
        application.ranking = rankings.get(application.pk)
    return applications


def _ranked_for_mode(applications, enabled: bool, view_mode: str):
    if not enabled or view_mode == "all":
        return applications
    return sorted(
        applications,
        key=lambda application: (
            application.ranking is None,
            -(application.ranking.score if application.ranking else 0),
            application.submitted_at,
        ),
    )


def _ensure_rankings(professor, applications):
    """Generate missing rankings per opportunity when AI ranking is enabled."""
    from applications.ranking import generate_rankings

    result = {"method": "none", "note": "", "count": 0}
    grouped: dict[int, list] = {}
    for application in applications:
        grouped.setdefault(application.opportunity_id, []).append(application)
    from applications.models import ApplicantRanking

    for opportunity_id, group in grouped.items():
        ranked = ApplicantRanking.objects.filter(
            application__opportunity_id=opportunity_id,
            application__in=group,
        ).count()
        if ranked >= len(group):
            continue
        result = generate_rankings(group[0].opportunity, group)
    return result


@faculty_required
def faculty_applicants(request):
    professor = professor_for_user(request.user)
    applications = list(_application_queryset(request.user))
    status_filter = (request.GET.get("status") or "").strip()
    opportunity_filter = (request.GET.get("opportunity") or "").strip()
    if status_filter in Application.Status.values:
        applications = [a for a in applications if a.status == status_filter]
    if opportunity_filter.isdigit():
        applications = [
            a for a in applications if a.opportunity_id == int(opportunity_filter)
        ]
    ranking_note = ""
    if professor.ai_ranking_enabled:
        generated = _ensure_rankings(professor, applications)
        ranking_note = generated.get("note", "")
    applications = _attach_rankings(applications)
    view_mode = (request.GET.get("view") or "").strip()
    if view_mode not in {"ranked", "all"}:
        view_mode = "ranked" if professor.ai_ranking_enabled else "all"
    applications = _ranked_for_mode(applications, professor.ai_ranking_enabled, view_mode)
    return render(
        request,
        "faculty/applicants.html",
        {
            "professor": professor,
            "applications": applications,
            "opportunities": _owned_opportunities(request.user).order_by("-updated_at"),
            "status_filter": status_filter,
            "selected_opportunity": opportunity_filter,
            "view_mode": view_mode,
            "status_choices": Application.Status.choices,
            "ranking_note": ranking_note,
            "use_ai": professor.ai_ranking_enabled,
            "applicant_count": len(applications),
            "draft_count": _owned_opportunities(request.user)
            .filter(publication_state=ResearchOpportunity.PublicationState.DRAFT)
            .count(),
            "pending_updates": professor.pending_updates or [],
        },
    )


@faculty_required
def faculty_opportunity_applicants(request, pk: int):
    professor = professor_for_user(request.user)
    opportunity = get_object_or_404(_owned_opportunities(request.user), pk=pk)
    applications = list(_application_queryset(request.user).filter(opportunity=opportunity))
    ranking_note = ""
    if professor.ai_ranking_enabled:
        generated = _ensure_rankings(professor, applications)
        ranking_note = generated.get("note", "")
    applications = _attach_rankings(applications)
    view_mode = (request.GET.get("view") or "").strip()
    if view_mode not in {"ranked", "all"}:
        view_mode = "ranked" if professor.ai_ranking_enabled else "all"
    applications = _ranked_for_mode(applications, professor.ai_ranking_enabled, view_mode)
    return render(
        request,
        "faculty/applicants.html",
        {
            "professor": professor,
            "opportunity": opportunity,
            "applications": applications,
            "opportunities": _owned_opportunities(request.user).order_by("-updated_at"),
            "status_filter": "",
            "selected_opportunity": str(opportunity.pk),
            "view_mode": view_mode,
            "status_choices": Application.Status.choices,
            "ranking_note": ranking_note,
            "use_ai": professor.ai_ranking_enabled,
            "applicant_count": len(applications),
            "draft_count": _owned_opportunities(request.user)
            .filter(publication_state=ResearchOpportunity.PublicationState.DRAFT)
            .count(),
            "pending_updates": professor.pending_updates or [],
        },
    )


@faculty_required
@require_POST
def faculty_ai_ranking_toggle(request, pk: int):
    professor = professor_for_user(request.user)
    opportunity = get_object_or_404(_owned_opportunities(request.user), pk=pk)
    professor.ai_ranking_enabled = not professor.ai_ranking_enabled
    professor.save(update_fields=["ai_ranking_enabled", "updated_at"])
    if professor.ai_ranking_enabled:
        from applications.ranking import generate_rankings

        applications = list(opportunity.applications.select_related("student"))
        result = generate_rankings(opportunity, applications)
        if applications:
            messages.info(request, result.get("note") or "Applicants ranked.")
        else:
            messages.info(request, "AI ranking is on. Applicants will be ranked as they apply.")
    else:
        messages.success(
            request, "AI ranking is off. Applications are listed in submission order."
        )
    return redirect("faculty_opportunity_applicants", pk=opportunity.pk)


@faculty_required
@require_POST
def faculty_ranking_refresh(request, pk: int):
    professor = professor_for_user(request.user)
    opportunity = get_object_or_404(_owned_opportunities(request.user), pk=pk)
    if not professor.ai_ranking_enabled:
        messages.info(request, "Turn AI ranking on first.")
        return redirect("faculty_opportunity_applicants", pk=opportunity.pk)
    from applications.ranking import generate_rankings

    applications = list(opportunity.applications.select_related("student"))
    result = generate_rankings(opportunity, applications)
    messages.success(request, result.get("note") or "Ranking refreshed.")
    return redirect("faculty_opportunity_applicants", pk=opportunity.pk)
