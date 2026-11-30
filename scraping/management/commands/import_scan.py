from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from scraping.models import ScraperSource
from scraping.runner import ScraperConfigError, import_result_file, latest_available_result


class Command(BaseCommand):
    help = (
        "Import the existing scraper's structured research_results.json into the "
        "database. This does not run a crawl."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--path",
            help="Path to research_results.json (defaults to the newest scraper output).",
        )
        parser.add_argument("--source-id", type=int, help="Optional ScraperSource id.")

    def handle(self, *args, **options):
        path = options.get("path") or latest_available_result(settings.SCRAPER_PATH)
        if not path:
            raise CommandError(
                "No result file was provided and none was found under "
                f"{settings.SCRAPER_PATH}/outputs. Pass --path."
            )
        source = None
        if options.get("source_id"):
            try:
                source = ScraperSource.objects.get(pk=options["source_id"])
            except ScraperSource.DoesNotExist:
                raise CommandError("That scraper source does not exist.")

        try:
            run = import_result_file(path, source=source)
        except (ScraperConfigError, OSError, ValueError) as exc:
            raise CommandError(str(exc)) from exc

        self.stdout.write(self.style.SUCCESS(f"Imported run #{run.pk} from {path}"))
        self.stdout.write(
            f"  Pages: {run.pages_processed}  "
            f"Professors: {run.professors_found}  "
            f"Laboratories: {run.laboratories_found}  "
            f"Openings: {run.openings_found}  "
            f"Review items: {run.review_count}"
        )
