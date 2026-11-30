from __future__ import annotations

import logging
import os
from pathlib import Path

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError
from django.db.models import Count
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.decorators import faculty_required, student_required
from accounts.models import FacultyProfile
from accounts.notifications import notify_application_status
from research.faculty import professor_for_user
from research.models import (
    Laboratory,
    ResearchOpportunity,
    expire_due_opportunities,
)

from .documents import save_resume
from .email_service import deliver_application, email_integration_status
from .forms import ApplicationDraftForm, FacultyStatusForm, ResumeUploadForm
from .models import Application, UploadedDocument

logger = logging.getLogger("applications")

SESSION_KEY = "application_draft"


@student_required
def application_list(request):
    applications = request.user.applications.select_related(
        "opportunity", "professor", "opportunity__laboratory"
    ).all()
    counts = {
        row["status"]: row["total"]
        for row in applications.values("status").annotate(total=Count("id"))
    }
    return render(
        request,
        "applications/list.html",
        {
            "applications": applications,
            "counts": counts,
            "total": applications.count(),
        },
    )


@student_required
def apply(request, pk: int):
    opportunity = get_object_or_404(
        ResearchOpportunity.objects.select_related("professor", "laboratory", "department"),
        pk=pk,
    )
    if not opportunity.can_apply:
        messages.warning(
            request,
            "This opportunity is not currently open for applications. "
            "You can contact the professor instead.",
        )
        return redirect("opportunity_detail", pk=opportunity.pk)

    if Application.objects.filter(student=request.user, opportunity=opportunity).exists():
        messages.info(request, "You have already applied to this opportunity.")
        return redirect("opportunity_detail", pk=opportunity.pk)

    profile = getattr(request.user, "student_profile", None)
    if profile is None:
        messages.error(request, "Complete your student profile before applying.")
        return redirect("student_profile")
    if not profile.resume_id and not request.user.documents.exists():
        messages.info(
            request,
            "Upload a PDF resume on your profile before applying to an opportunity.",
        )
        return redirect("student_profile")

    initial = {
        "resume": profile.resume_id,
        "portfolio_url": profile.portfolio_url,
    }
    form = ApplicationDraftForm(
        request.POST or None,
        request.FILES or None,
        student=request.user,
        questions=opportunity.custom_questions or [],
        essay_required=opportunity.essay_required,
        initial=initial,
    )
    if request.method == "POST" and form.is_valid():
        document = form.cleaned_data.get("resume")
        if form.cleaned_data.get("new_resume"):
            document = save_resume(request.user, form.cleaned_data["new_resume"])
            profile.resume = document
            profile.save(update_fields=["resume", "updated_at"])
        request.session[SESSION_KEY] = {
            "opportunity_id": opportunity.pk,
            "resume_id": document.pk if document else None,
            "portfolio_url": form.cleaned_data.get("portfolio_url") or "",
            "message": form.cleaned_data.get("message") or "",
            "answers": form.answers(),
        }
        return redirect("application_review")

    return render(
        request,
        "applications/apply.html",
        {
            "form": form,
            "opportunity": opportunity,
            "profile": profile,
            "step": 1,
        },
    )


@student_required
def application_review(request):
    draft = request.session.get(SESSION_KEY)
    if not draft:
        messages.info(request, "Choose an opportunity to apply to first.")
        return redirect("explore")
    opportunity = get_object_or_404(
        ResearchOpportunity.objects.select_related("professor", "laboratory", "department"),
        pk=draft.get("opportunity_id"),
    )
    resume = (
        get_object_or_404(UploadedDocument, pk=draft["resume_id"], student=request.user)
        if draft.get("resume_id")
        else None
    )
    if not opportunity.can_apply:
        messages.warning(request, "This opportunity is no longer open for applications.")
        return redirect("opportunity_detail", pk=opportunity.pk)
    if Application.objects.filter(student=request.user, opportunity=opportunity).exists():
        request.session.pop(SESSION_KEY, None)
        messages.info(request, "You have already applied to this opportunity.")
        return redirect("application_list")

    if request.method == "POST":
        if request.POST.get("confirm") != "on":
            messages.error(request, "Please confirm the information is accurate before submitting.")
        else:
            try:
                application = Application.objects.create(
                    student=request.user,
                    opportunity=opportunity,
                    professor=opportunity.professor,
                    resume=resume,
                    portfolio_url=draft.get("portfolio_url") or "",
                    message=draft.get("message") or "",
                    answers=draft.get("answers") or {},
                    status=Application.Status.SUBMITTED,
                )
            except IntegrityError:
                request.session.pop(SESSION_KEY, None)
                messages.info(request, "You have already applied to this opportunity.")
                return redirect("application_list")
            deliver_application(application)
            request.session.pop(SESSION_KEY, None)
            messages.success(
                request,
                "Application submitted. It is now visible in the faculty member's "
                "on-platform inbox. No email was sent.",
            )
            return redirect("application_detail", pk=application.pk)

    return render(
        request,
        "applications/review.html",
        {
            "draft": draft,
            "opportunity": opportunity,
            "resume": resume,
            "step": 2,
        },
    )


@student_required
def application_detail(request, pk: int):
    application = get_object_or_404(
        Application.objects.select_related(
            "opportunity", "opportunity__laboratory", "professor", "resume"
        ),
        pk=pk,
        student=request.user,
    )
    return render(
        request,
        "applications/detail.html",
        {
            "application": application,
            "delivery": application.latest_delivery,
            "email_status": email_integration_status(),
        },
    )


@login_required
def download_resume(request, pk: int):
    document = get_object_or_404(UploadedDocument, pk=pk)
    user = request.user
    allowed = (
        user.role == user.Roles.ADMIN
        or document.student_id == user.pk
        or Application.objects.filter(
            professor__faculty_user=user, resume=document
        ).exists()
    )
    if not allowed:
        raise PermissionDenied("You do not have access to this resume.")
    if not document.file:
        raise Http404("Resume file is missing.")
    path = Path(document.file.path)
    try:
        resolved = path.resolve()
        media_root = Path(settings.MEDIA_ROOT).resolve()
        if media_root not in resolved.parents and resolved != media_root:
            raise Http404("Invalid file location.")
    except OSError:
        raise Http404("Resume file is missing.")
    if not resolved.exists():
        raise Http404("Resume file is missing.")
    safe_name = os.path.basename(document.original_name or "resume.pdf")
    return FileResponse(
        resolved.open("rb"),
        content_type="application/pdf",
        as_attachment=True,
        filename=safe_name,
    )


# ---------------------------------------------------------------------------
# Faculty inbox
# ---------------------------------------------------------------------------


@faculty_required
def faculty_dashboard(request):
    FacultyProfile.objects.get_or_create(user=request.user)
    expire_due_opportunities()
    professor = professor_for_user(request.user)
    professors = list(request.user.professors.all())
    professor_ids = [professor.pk for professor in professors]
    applications = (
        Application.objects.filter(professor_id__in=professor_ids)
        .select_related(
            "student",
            "student__student_profile",
            "opportunity",
            "opportunity__laboratory",
            "resume",
        )
        .order_by("-submitted_at")
    )
    status_counts = {
        row["status"]: row["total"]
        for row in applications.values("status").annotate(total=Count("id"))
    }
    laboratories = Laboratory.objects.filter(professor_id__in=professor_ids)
    opportunities = list(
        ResearchOpportunity.objects.filter(professor_id__in=professor_ids)
        .select_related("laboratory", "department")
        .order_by("-updated_at")
    )
    from applications.models import ApplicantRanking

    rankings = {
        ranking.application_id: ranking
        for ranking in ApplicantRanking.objects.filter(
            application__professor_id__in=professor_ids
        )
    }
    application_cards = list(applications[:12])
    for application in application_cards:
        application.ranking = rankings.get(application.pk)
    upcoming = [
        opportunity
        for opportunity in opportunities
        if opportunity.is_published and opportunity.deadline
    ]
    upcoming.sort(key=lambda opportunity: opportunity.deadline)
    return render(
        request,
        "faculty/dashboard.html",
        {
            "professor": professor,
            "professors": professors,
            "professor_count": len(professors),
            "applications": application_cards,
            "application_count": applications.count(),
            "applicant_count": applications.exclude(
                status=Application.Status.REJECTED
            ).count(),
            "status_counts": status_counts,
            "laboratories": laboratories,
            "opportunities": opportunities,
            "published_opportunities": [
                opportunity for opportunity in opportunities if opportunity.is_published
            ],
            "draft_count": len(
                [
                    opportunity
                    for opportunity in opportunities
                    if opportunity.publication_state
                    == ResearchOpportunity.PublicationState.DRAFT
                ]
            ),
            "scraped_count": len(
                [
                    opportunity
                    for opportunity in opportunities
                    if opportunity.origin == ResearchOpportunity.Origin.SCRAPER
                ]
            ),
            "pending_updates": professor.pending_updates or [],
            "upcoming_deadlines": upcoming[:4],
            "email_status": email_integration_status(),
            "under_review": status_counts.get(
                Application.Status.UNDER_REVIEW, 0
            )
            + status_counts.get(Application.Status.SUBMITTED, 0),
        },
    )


@faculty_required
def faculty_application_detail(request, pk: int):
    application = get_object_or_404(
        Application.objects.select_related(
            "student",
            "student__student_profile",
            "student__student_profile__department",
            "opportunity",
            "opportunity__laboratory",
            "professor",
            "resume",
        ),
        pk=pk,
        professor__faculty_user=request.user,
    )
    from .models import ApplicantRanking

    form = FacultyStatusForm(instance=application)
    return render(
        request,
        "faculty/application_detail.html",
        {
            "application": application,
            "professor": application.professor,
            "student_profile": getattr(application.student, "student_profile", None),
            "form": form,
            "ranking": ApplicantRanking.objects.filter(application=application).first(),
            "delivery": application.latest_delivery,
            "email_status": email_integration_status(),
        },
    )


@faculty_required
@require_POST
def faculty_application_status(request, pk: int):
    application = get_object_or_404(
        Application, pk=pk, professor__faculty_user=request.user
    )
    previous_status = application.status
    form = FacultyStatusForm(request.POST, instance=application)
    if form.is_valid():
        application = form.save(commit=False)
        application.status_updated_at = timezone.now()
        application.save()
        if application.status != previous_status:
            notify_application_status(application)
            if application.status == Application.Status.ACCEPTED:
                messages.success(
                    request,
                    "Student accepted. Their application status is updated and an internal "
                    "notification was prepared. No email was sent.",
                )
            else:
                messages.success(
                    request,
                    "Application status updated and the student was notified on the platform.",
                )
        else:
            messages.success(request, "Application note saved.")
    else:
        messages.error(request, "That status change was not valid.")
    return redirect("faculty_application_detail", pk=application.pk)
