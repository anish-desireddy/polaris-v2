"""Long-running scheduler for automatic scraper runs.

Default interval is 14 days and is configurable in the admin console (or via
SCRAPER_INTERVAL_DAYS on first setup). Use --once to run one check and exit,
which is convenient for cron.

    python manage.py run_scheduler
    python manage.py run_scheduler --once
"""

import time

from django.core.management.base import BaseCommand
from django.utils import timezone

from scraping.models import ScraperRun, ScraperSchedule
from scraping.runner import (
    ScraperBusy,
    ScraperConfigError,
    due_sources,
    next_scheduled_run,
    reconcile_runs,
    record_source_failure,
    run_and_wait,
)


class Command(BaseCommand):
    help = "Run the existing scraper automatically on the configured interval."

    def add_arguments(self, parser):
        parser.add_argument(
            "--once", action="store_true", help="Check once, run due sources, then exit."
        )
        parser.add_argument(
            "--interval",
            type=int,
            help="Override the interval in days for this process (does not save).",
        )

    def handle(self, *args, **options):
        self.stdout.write(
            "Scraper scheduler started. Press Ctrl+C to stop. "
            "Only one scraper run can be active at a time."
        )
        while True:
            try:
                self._tick(options)
            except KeyboardInterrupt:
                self.stdout.write("\nScheduler stopped.")
                return
            except Exception as exc:  # the service should survive one bad tick
                self.stderr.write(f"Scheduler error: {exc}")
            if options.get("once"):
                return
            try:
                time.sleep(60)
            except KeyboardInterrupt:
                self.stdout.write("\nScheduler stopped.")
                return

    def _tick(self, options):
        reconcile_runs()
        schedule = ScraperSchedule.load()
        if options.get("interval"):
            schedule.interval_days = max(1, int(options["interval"]))
        if not schedule.auto_run_enabled:
            self.stdout.write("Automatic runs are disabled; skipping.")
            return
        if ScraperRun.objects.filter(
            status__in=[ScraperRun.Status.QUEUED, ScraperRun.Status.RUNNING]
        ).exists():
            self.stdout.write("A scraper run is already active; skipping this check.")
            return

        due = due_sources(schedule)
        if not due:
            nxt = next_scheduled_run(schedule)
            when = timezone.localtime(nxt).strftime("%Y-%m-%d %H:%M") if nxt else "unknown"
            self.stdout.write(f"No sources are due. Next check window: {when}.")
            return

        for source in due:
            self.stdout.write(
                f"[{timezone.localtime():%Y-%m-%d %H:%M}] "
                f"Running scheduled scrape: {source.name} ({source.start_url})"
            )
            try:
                run = run_and_wait(
                    source, trigger=ScraperRun.Trigger.SCHEDULED
                )
            except (ScraperBusy, ScraperConfigError, OSError) as exc:
                run = record_source_failure(
                    source, str(exc), trigger=ScraperRun.Trigger.SCHEDULED
                )
                self.stderr.write(
                    f"Could not run {source.name}; recorded failed run #{run.pk}: {exc}"
                )
                continue
            if run.status == ScraperRun.Status.COMPLETED:
                self.stdout.write(
                    f"Run #{run.pk} completed: {run.professors_found} extracted, "
                    f"{run.professors_imported} imported, "
                    f"{run.professors_skipped} skipped, "
                    f"{run.openings_found} active openings, "
                    f"{run.review_count} review items."
                )
            else:
                self.stderr.write(
                    f"Run #{run.pk} failed: {run.error_message or 'unknown error'}"
                )
