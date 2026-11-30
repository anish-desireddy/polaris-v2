import time

from django.core.management.base import BaseCommand, CommandError

from scraping.models import ScraperRun, ScraperSource
from scraping.runner import (
    ScraperBusy,
    ScraperConfigError,
    due_sources,
    record_source_failure,
    run_and_wait,
    scraper_health,
)


class Command(BaseCommand):
    help = "Run the existing scraper for one source (or all enabled sources) and import results."

    def add_arguments(self, parser):
        parser.add_argument("--source-id", type=int, help="Run one ScraperSource by id.")
        parser.add_argument(
            "--no-wait",
            action="store_true",
            help="Start the run and exit without waiting for completion.",
        )

    def handle(self, *args, **options):
        health = scraper_health()
        if not health["path_exists"]:
            raise CommandError(health["message"])
        if not health["python"]:
            raise CommandError(health["message"])

        if options.get("source_id"):
            try:
                sources = [
                    ScraperSource.objects.get(pk=options["source_id"])
                ]
            except ScraperSource.DoesNotExist:
                raise CommandError("That scraper source does not exist.")
        else:
            sources = list(ScraperSource.objects.filter(enabled=True))
        if not sources:
            raise CommandError(
                "No enabled scraper sources. Add one at /manage/scraper/ "
                "or pass --source-id."
            )

        if options.get("no_wait") and len(sources) > 1:
            raise CommandError(
                "--no-wait can only start one source. Pass --source-id when using --no-wait."
            )

        failures = 0
        for source in sources:
            self.stdout.write(f"Starting scraper for {source.name} ({source.start_url})")
            try:
                if options.get("no_wait"):
                    from scraping.runner import start_run

                    run = start_run(source)
                    self.stdout.write(
                        self.style.SUCCESS(f"Started run #{run.pk}; not waiting.")
                    )
                    continue
                run = run_and_wait(source)
            except (ScraperBusy, ScraperConfigError, OSError) as exc:
                failures += 1
                run = record_source_failure(source, str(exc))
                self.stderr.write(
                    self.style.ERROR(f"Source failed before crawl #{run.pk}: {exc}")
                )
                continue

            if run.status == ScraperRun.Status.COMPLETED:
                self.stdout.write(
                    self.style.SUCCESS(
                        f"Run #{run.pk} completed in {run.duration_display}: "
                        f"{run.pages_processed} pages, "
                        f"{run.professors_found} extracted, "
                        f"{run.professors_imported} imported "
                        f"({run.professors_created} new, {run.professors_updated} updated, "
                        f"{run.professors_skipped} skipped), "
                        f"{run.laboratories_found} laboratories, "
                        f"{run.openings_found} active openings, "
                        f"{run.review_count} review items."
                    )
                )
            else:
                failures += 1
                self.stderr.write(
                    self.style.ERROR(
                        f"Run #{run.pk} failed: {run.error_message or 'unknown error'}"
                    )
                )
            if run.log_path:
                self.stdout.write(f"Log: {run.log_path}")
            time.sleep(1)

        if failures:
            raise CommandError(
                f"{failures} of {len(sources)} source(s) failed; remaining sources were still processed."
            )
