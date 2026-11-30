"""Records for the existing scraper's runs and schedule."""

from __future__ import annotations

from pathlib import Path

from django.conf import settings
from django.db import models
from django.utils import timezone


class ScraperSource(models.Model):
    """A starting URL that the team's existing scraper should crawl."""

    name = models.CharField(max_length=160)
    start_url = models.URLField(max_length=500)
    department = models.ForeignKey(
        "research.Department",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="scraper_sources",
    )
    enabled = models.BooleanField(default=True)
    notes = models.CharField(max_length=300, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="scraper_sources",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    last_run_at = models.DateTimeField(null=True, blank=True)
    last_success_at = models.DateTimeField(null=True, blank=True)
    last_failure_at = models.DateTimeField(null=True, blank=True)
    last_error = models.TextField(blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return f"{self.name} ({self.start_url})"


class ScraperSchedule(models.Model):
    """Single-row configuration for automatic runs."""

    interval_days = models.PositiveSmallIntegerField(
        default=14, help_text="How often the scraper should run automatically."
    )
    auto_run_enabled = models.BooleanField(
        default=True, help_text="When off, only manual runs are allowed."
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Scraper schedule"
        verbose_name_plural = "Scraper schedule"

    def __str__(self) -> str:
        return f"Every {self.interval_days} days"

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def load(cls) -> "ScraperSchedule":
        # SCRAPER_INTERVAL_DAYS seeds the first row; after that the database
        # value is authoritative and editable in the admin console.
        default_days = max(1, int(settings.SCRAPER_INTERVAL_DAYS))
        schedule, _ = cls.objects.get_or_create(
            pk=1, defaults={"interval_days": default_days}
        )
        return schedule


class ScraperRun(models.Model):
    class Status(models.TextChoices):
        QUEUED = "queued", "Queued"
        RUNNING = "running", "Running"
        COMPLETED = "completed", "Completed"
        FAILED = "failed", "Failed"

    class CrawlStatus(models.TextChoices):
        PENDING = "pending", "Pending"
        RUNNING = "running", "Running"
        COMPLETED = "completed", "Completed"
        FAILED = "failed", "Failed"

    class ImportStatus(models.TextChoices):
        NOT_RUN = "not_run", "Not run"
        PENDING = "pending", "Pending"
        RUNNING = "running", "Running"
        COMPLETED = "completed", "Completed"
        FAILED = "failed", "Failed"

    class Trigger(models.TextChoices):
        MANUAL = "manual", "Manual"
        SCHEDULED = "scheduled", "Scheduled"
        IMPORT = "import", "Imported result file"

    source = models.ForeignKey(
        ScraperSource, on_delete=models.SET_NULL, null=True, related_name="runs"
    )
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.QUEUED)
    trigger = models.CharField(
        max_length=20, choices=Trigger.choices, default=Trigger.MANUAL
    )
    triggered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="scraper_runs",
    )
    started_at = models.DateTimeField(default=timezone.now)
    finished_at = models.DateTimeField(null=True, blank=True)

    # Crawl completion and database import completion are deliberately separate:
    # a successful scraper process is not proof that Django imported its output.
    crawl_status = models.CharField(
        max_length=20, choices=CrawlStatus.choices, default=CrawlStatus.PENDING
    )
    import_status = models.CharField(
        max_length=20, choices=ImportStatus.choices, default=ImportStatus.NOT_RUN
    )
    pages_processed = models.PositiveIntegerField(default=0)
    professors_found = models.PositiveIntegerField(default=0)
    professors_imported = models.PositiveIntegerField(default=0)
    professors_created = models.PositiveIntegerField(default=0)
    professors_updated = models.PositiveIntegerField(default=0)
    professors_skipped = models.PositiveIntegerField(default=0)
    laboratories_found = models.PositiveIntegerField(default=0)
    openings_found = models.PositiveIntegerField(default=0)
    review_count = models.PositiveIntegerField(default=0)
    import_error = models.TextField(blank=True)

    stage = models.CharField(max_length=80, blank=True)
    progress = models.PositiveSmallIntegerField(default=0)
    ai_status = models.CharField(max_length=80, blank=True)
    error_message = models.TextField(blank=True)
    log_path = models.CharField(max_length=500, blank=True)
    result_path = models.CharField(max_length=500, blank=True)
    output_dir = models.CharField(max_length=500, blank=True)
    bridge_pid = models.PositiveIntegerField(null=True, blank=True)
    stats = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-started_at"]

    def __str__(self) -> str:
        return f"Run {self.pk} · {self.get_status_display()}"

    @property
    def is_finished(self) -> bool:
        return self.status in {self.Status.COMPLETED, self.Status.FAILED}

    @property
    def duration_seconds(self) -> int | None:
        if not self.finished_at:
            return None
        return max(0, int((self.finished_at - self.started_at).total_seconds()))

    @property
    def duration_display(self) -> str:
        seconds = self.duration_seconds
        if seconds is None:
            return "—"
        if seconds < 60:
            return f"{seconds}s"
        minutes, remaining = divmod(seconds, 60)
        return f"{minutes}m {remaining}s"

    @property
    def crawl_and_import_completed(self) -> bool:
        return (
            self.crawl_status == self.CrawlStatus.COMPLETED
            and self.import_status == self.ImportStatus.COMPLETED
        )

    def log_tail(self, lines: int = 60) -> str:
        if not self.log_path:
            return ""
        try:
            text = Path(self.log_path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
        return "\n".join(text.splitlines()[-lines:])
