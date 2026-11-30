"""Private student documents and application workflow."""

from __future__ import annotations

import os
import uuid

from django.conf import settings
from django.db import models
from django.utils import timezone


def resume_upload_path(instance: "UploadedDocument", filename: str) -> str:
    """Store resumes under an unguessable name, outside any public web root."""
    return f"resumes/{instance.student_id}/{uuid.uuid4().hex}.pdf"


class UploadedDocument(models.Model):
    class Kind(models.TextChoices):
        RESUME = "resume", "Resume"

    student = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="documents"
    )
    kind = models.CharField(max_length=20, choices=Kind.choices, default=Kind.RESUME)
    file = models.FileField(upload_to=resume_upload_path)
    original_name = models.CharField(max_length=255)
    content_type = models.CharField(max_length=100, blank=True)
    size = models.PositiveIntegerField(default=0)
    resume_text = models.TextField(
        blank=True,
        help_text="Optional extracted text used only for matching suggestions.",
    )
    is_active = models.BooleanField(default=True)
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-uploaded_at"]

    def __str__(self) -> str:
        return f"{self.original_name} ({self.student.display_name})"

    @property
    def pretty_size(self) -> str:
        kb = self.size / 1024
        if kb >= 1024:
            return f"{kb / 1024:.1f} MB"
        return f"{max(1, round(kb))} KB"

    def save(self, *args, **kwargs):
        if self.file and not self.original_name:
            self.original_name = os.path.basename(self.file.name)
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        storage = self.file.storage
        name = self.file.name
        super().delete(*args, **kwargs)
        if name:
            try:
                storage.delete(name)
            except OSError:
                pass


class Application(models.Model):
    class Status(models.TextChoices):
        SUBMITTED = "submitted", "Submitted"
        UNDER_REVIEW = "under_review", "Under review"
        ACCEPTED = "accepted", "Accepted"
        REJECTED = "rejected", "Rejected"

    STATUS_CSS = {
        Status.SUBMITTED: "status-submitted",
        Status.UNDER_REVIEW: "status-reviewing",
        Status.ACCEPTED: "status-accepted",
        Status.REJECTED: "status-rejected",
    }

    student = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="applications"
    )
    opportunity = models.ForeignKey(
        "research.ResearchOpportunity", on_delete=models.CASCADE, related_name="applications"
    )
    professor = models.ForeignKey(
        "research.Professor", on_delete=models.CASCADE, related_name="applications_received"
    )
    resume = models.ForeignKey(
        UploadedDocument,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="applications",
    )
    portfolio_url = models.URLField(blank=True)
    message = models.TextField(blank=True, max_length=4000)
    answers = models.JSONField(
        default=dict,
        blank=True,
        help_text="Answers to the professor's additional application questions.",
    )
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.SUBMITTED
    )
    faculty_note = models.TextField(
        blank=True, help_text="Private note visible to the faculty member and administrators."
    )
    submitted_at = models.DateTimeField(auto_now_add=True)
    status_updated_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-submitted_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["student", "opportunity"],
                name="unique_application_per_opportunity",
            )
        ]
        indexes = [
            models.Index(fields=["status"]),
            models.Index(fields=["professor", "status"]),
        ]

    def __str__(self) -> str:
        return f"{self.student.display_name} → {self.opportunity.display_title}"

    @property
    def status_css(self) -> str:
        return self.STATUS_CSS.get(self.status, "status-submitted")

    @property
    def answer_items(self) -> list[dict]:
        if not isinstance(self.answers, dict):
            return []
        return [
            {"question": question, "answer": answer}
            for question, answer in self.answers.items()
        ]

    @property
    def latest_delivery(self):
        return self.deliveries.order_by("-created_at").first()


class ApplicantRanking(models.Model):
    """AI-assisted, opportunity-specific decision support for one applicant.

    This is never an automatic decision and never a universal student score:
    one row exists per (application, opportunity) pair.
    """

    application = models.OneToOneField(
        Application, on_delete=models.CASCADE, related_name="ai_ranking"
    )
    score = models.PositiveSmallIntegerField(default=0)
    rank = models.PositiveSmallIntegerField(null=True, blank=True)
    rationale = models.TextField(blank=True)
    strengths = models.JSONField(default=list, blank=True)
    gaps = models.JSONField(default=list, blank=True)
    method = models.CharField(max_length=40, blank=True)
    model = models.CharField(max_length=120, blank=True)
    generated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-score", "rank"]

    def __str__(self) -> str:
        return f"Ranking {self.score} for {self.application.student.display_name}"


class EmailDelivery(models.Model):
    """Honest record of whether an application email was actually delivered.

    The prototype uses the internal inbox only. No code path claims an email was
    sent unless a provider returned success.
    """

    class Provider(models.TextChoices):
        INTERNAL = "internal", "Internal faculty inbox"
        OUTLOOK = "outlook", "Microsoft Outlook / Graph"

    class Status(models.TextChoices):
        NOT_CONFIGURED = "not_configured", "Not configured"
        NOT_ATTEMPTED = "not_attempted", "Not attempted"
        SENT = "sent", "Sent"
        FAILED = "failed", "Failed"

    application = models.ForeignKey(
        Application, on_delete=models.CASCADE, related_name="deliveries"
    )
    provider = models.CharField(max_length=20, choices=Provider.choices)
    status = models.CharField(max_length=20, choices=Status.choices)
    recipient = models.EmailField(blank=True)
    detail = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.get_provider_display()}: {self.get_status_display()}"
