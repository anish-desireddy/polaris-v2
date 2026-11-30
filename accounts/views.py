from __future__ import annotations

from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST
from django.views.generic import FormView

from applications.documents import save_resume
from applications.forms import ResumeUploadForm
from research.faculty import link_professor_to_user, professor_for_user
from research.forms import ProfessorProfileForm
from research.models import Department, ResearchLink, ResearchOpportunity

from .decorators import faculty_required, student_required
from .forms import (
    AccountSettingsForm,
    FacultyProfileForm,
    PlatformAuthenticationForm,
    RegisterForm,
    StudentProfileForm,
)
from .models import FacultyProfile, Notification, StudentProfile, User
from .utils import dashboard_url_for


class PlatformLoginView(LoginView):
    template_name = "auth/login.html"
    authentication_form = PlatformAuthenticationForm
    redirect_authenticated_user = True

    def get_success_url(self):
        return reverse("after_login")


class RegisterView(FormView):
    template_name = "auth/register.html"
    form_class = RegisterForm

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            return redirect(dashboard_url_for(request.user))
        return super().dispatch(request, *args, **kwargs)

    def form_valid(self, form):
        user = form.save()
        login(
            self.request,
            user,
            backend="django.contrib.auth.backends.ModelBackend",
        )
        if user.role == User.Roles.FACULTY:
            linked = link_professor_to_user(user)
            if linked is not None:
                messages.success(
                    self.request,
                    f"Your account was created and linked to your scraped ODU profile. "
                    f"Welcome, {linked.name}.",
                )
                return redirect(dashboard_url_for(user))
        messages.success(
            self.request,
            "Your account was created. Complete your profile so we can match you "
            "with research opportunities.",
        )
        return redirect(dashboard_url_for(user))


def after_login(request):
    return redirect(dashboard_url_for(request.user))


def home(request):
    if request.user.is_authenticated:
        return redirect(dashboard_url_for(request.user))
    active_count = ResearchOpportunity.objects.filter(
        status=ResearchOpportunity.Status.ACTIVE
    ).count()
    professor_count = (
        ResearchOpportunity.objects.values("professor_id").distinct().count()
    )
    return render(
        request,
        "home.html",
        {
            "active_count": active_count,
            "professor_count": professor_count,
            "department_count": Department.objects.count(),
        },
    )


def _snapshot(instance, fields):
    values = {}
    for field in fields:
        value = getattr(instance, field)
        values[field] = getattr(value, "pk", value)
    return values


@student_required
def student_profile(request):
    profile, _ = StudentProfile.objects.get_or_create(user=request.user)
    profile_form = StudentProfileForm(instance=profile)
    resume_form = ResumeUploadForm()

    if request.method == "POST":
        if "upload_resume" in request.POST:
            resume_form = ResumeUploadForm(request.POST, request.FILES)
            if resume_form.is_valid():
                document = save_resume(request.user, resume_form.cleaned_data["file"])
                profile.resume = document
                profile.save(update_fields=["resume", "updated_at"])
                messages.success(request, "Your resume was uploaded and set as your default.")
                return redirect("student_profile")
        else:
            profile_form = StudentProfileForm(request.POST, instance=profile)
            if profile_form.is_valid():
                profile_form.save()
                messages.success(request, "Profile saved.")
                return redirect("student_profile")

    return render(
        request,
        "profile.html",
        {
            "profile": profile,
            "profile_form": profile_form,
            "resume_form": resume_form,
            "completeness": profile.completeness(),
            "documents": request.user.documents.filter(
                kind="resume", is_active=True
            ),
        },
    )


@faculty_required
def faculty_profile(request):
    profile, _ = FacultyProfile.objects.get_or_create(user=request.user)
    professor = link_professor_to_user(request.user)
    form = FacultyProfileForm(
        instance=profile,
        initial={"title": profile.title, "department": profile.department_id},
    )
    professor_form = ProfessorProfileForm(instance=professor) if professor else None

    if request.method == "POST":
        if request.POST.get("form_name") == "scraped" and professor is not None:
            professor_form = ProfessorProfileForm(request.POST, instance=professor)
            if professor_form.is_valid():
                before = _snapshot(professor, ProfessorProfileForm.Meta.fields)
                professor = professor_form.save(commit=False)
                after = _snapshot(professor, ProfessorProfileForm.Meta.fields)
                changed = [
                    field for field, value in after.items() if before.get(field) != value
                ]
                if changed:
                    professor.edited_fields = sorted(
                        set(professor.edited_fields or []) | set(changed)
                    )
                    professor.pending_updates = [
                        entry
                        for entry in (professor.pending_updates or [])
                        if entry.get("field") not in changed
                    ]
                professor.save()
                profile.title = professor.title
                profile.department = professor.department
                profile.save(update_fields=["title", "department", "updated_at"])
                messages.success(
                    request,
                    "Your profile information was updated. Scraping will not overwrite "
                    "fields you changed.",
                )
                return redirect("faculty_profile")
        else:
            form = FacultyProfileForm(request.POST, instance=profile)
            if form.is_valid():
                form.save()
                messages.success(request, "Faculty profile saved.")
                return redirect("faculty_profile")
    return render(
        request,
        "faculty/profile.html",
        {
            "profile": profile,
            "form": form,
            "professor": professor,
            "professor_form": professor_form,
            "research_links": (
                professor.research_links.all().order_by("link_type", "url")
                if professor
                else ResearchLink.objects.none()
            ),
            "professors": request.user.professors.all().prefetch_related("laboratories"),
        },
    )


@faculty_required
@require_POST
def faculty_link_feedback(request, pk: int):
    professor = professor_for_user(request.user)
    if professor is None:
        return HttpResponseForbidden("No scraped professor record is linked to this account.")
    link = get_object_or_404(ResearchLink, pk=pk)
    if link.professor_id != professor.pk and not request.user.is_staff:
        return HttpResponseForbidden("This link does not belong to your profile.")
    feedback = request.POST.get("feedback", "")
    if feedback not in {"outdated", "incorrect"}:
        feedback = ""
    link.professor_feedback = feedback
    link.is_edited = True
    link.save(update_fields=["professor_feedback", "is_edited"])
    messages.success(request, "Link feedback saved. Scraping will preserve your flag.")
    return redirect("faculty_profile")


@login_required
def notification_list(request):
    notifications = request.user.notifications.all()[:80]
    return render(
        request,
        "notifications.html",
        {"notifications": notifications, "unread": request.user.notifications.filter(is_read=False).count()},
    )


@login_required
@require_POST
def notifications_mark_read(request):
    request.user.notifications.filter(is_read=False).update(is_read=True)
    messages.success(request, "Notifications marked as read.")
    return redirect(request.POST.get("next") or "notifications")


def account_settings(request):
    if request.method == "POST":
        form = AccountSettingsForm(request.POST, instance=request.user)
        if form.is_valid():
            form.save()
            messages.success(request, "Account details updated.")
            return redirect("account_settings")
    else:
        form = AccountSettingsForm(instance=request.user)
    return render(request, "settings.html", {"form": form})


def permission_denied(request, exception=None):
    return render(request, "errors/403.html", status=403)


def page_not_found(request, exception=None):
    return render(request, "errors/404.html", status=404)


def server_error(request):
    return render(request, "errors/500.html", status=500)
