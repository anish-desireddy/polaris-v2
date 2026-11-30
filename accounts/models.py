"""Users, roles, and the student/faculty profiles."""

from __future__ import annotations

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.db import models


class User(AbstractUser):
    class Roles(models.TextChoices):
        STUDENT = "student", "Student"
        FACULTY = "faculty", "Faculty / Staff"
        ADMIN = "admin", "Administrator"

    role = models.CharField(
        max_length=20,
        choices=Roles.choices,
        default=Roles.STUDENT,
        help_text="Controls which dashboard and pages this account can access.",
    )

    def save(self, *args, **kwargs):
        # Superusers are always administrators so Django admin access and the
        # scraper console stay consistent.
        if self.is_superuser:
            self.role = self.Roles.ADMIN
        super().save(*args, **kwargs)

    @property
    def is_student(self) -> bool:
        return self.role == self.Roles.STUDENT

    @property
    def is_faculty(self) -> bool:
        return self.role == self.Roles.FACULTY

    @property
    def is_admin_role(self) -> bool:
        return self.role == self.Roles.ADMIN

    @property
    def display_name(self) -> str:
        full = self.get_full_name().strip()
        return full or self.username

    def __str__(self) -> str:
        return f"{self.display_name} ({self.get_role_display()})"


class StudentProfile(models.Model):
    class AcademicYear(models.TextChoices):
        FRESHMAN = "freshman", "Freshman"
        SOPHOMORE = "sophomore", "Sophomore"
        JUNIOR = "junior", "Junior"
        SENIOR = "senior", "Senior"
        GRADUATE = "graduate", "Graduate student"
        OTHER = "other", "Other / not listed"

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="student_profile"
    )
    major = models.CharField(max_length=120, blank=True)
    academic_year = models.CharField(
        max_length=20, choices=AcademicYear.choices, blank=True
    )
    department = models.ForeignKey(
        "research.Department",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="students",
    )
    research_interests = models.TextField(
        blank=True, help_text="Separate interests with commas or new lines."
    )
    skills = models.TextField(
        blank=True, help_text="Languages, tools, and methods you are comfortable with."
    )
    bio = models.TextField(blank=True, max_length=2000)
    portfolio_url = models.URLField(blank=True)
    linkedin_url = models.URLField(blank=True)
    github_url = models.URLField(blank=True)
    resume = models.ForeignKey(
        "applications.UploadedDocument",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return f"Student profile: {self.user.display_name}"

    @property
    def interest_terms(self) -> list[str]:
        raw = (self.research_interests or "").replace("\n", ",")
        return [term.strip() for term in raw.split(",") if term.strip()]

    @property
    def skill_terms(self) -> list[str]:
        raw = (self.skills or "").replace("\n", ",")
        return [term.strip() for term in raw.split(",") if term.strip()]

    def completeness(self) -> int:
        """Return a 0-100 completeness percentage for onboarding guidance."""
        checks = [
            bool(self.user.first_name and self.user.last_name),
            bool(self.major),
            bool(self.academic_year),
            bool(self.department_id),
            bool(self.research_interests.strip()),
            bool(self.skills.strip()),
            bool(self.bio.strip()),
            bool(self.resume_id),
        ]
        return int(round(100 * sum(checks) / len(checks)))


class FacultyProfile(models.Model):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="faculty_profile"
    )
    title = models.CharField(max_length=160, blank=True)
    department = models.ForeignKey(
        "research.Department",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="faculty",
    )
    office = models.CharField(max_length=120, blank=True)
    phone = models.CharField(max_length=40, blank=True)
    bio = models.TextField(blank=True, max_length=2000)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return f"Faculty profile: {self.user.display_name}"


class Notification(models.Model):
    """Internal, on-platform notification (no email is sent)."""

    class Kind(models.TextChoices):
        APPLICATION_STATUS = "application_status", "Application status"
        OPPORTUNITY = "opportunity", "Opportunity"
        SCRAPED_UPDATE = "scraped_update", "Scraped information update"
        SYSTEM = "system", "System"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications"
    )
    kind = models.CharField(max_length=30, choices=Kind.choices, default=Kind.SYSTEM)
    title = models.CharField(max_length=200)
    body = models.TextField(blank=True)
    url = models.CharField(max_length=300, blank=True)
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["user", "is_read"])]

    def __str__(self) -> str:
        return f"{self.title} → {self.user.display_name}"
