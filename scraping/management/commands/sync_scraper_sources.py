"""Create or update the official ODU directory crawl sources.

    python manage.py sync_scraper_sources
    python manage.py sync_scraper_sources --disable-others

Replaces the old single "cs.odu.edu" style source with the official college and
department directories. Idempotent: re-running does not duplicate sources.
"""

from __future__ import annotations

from django.core.management.base import BaseCommand

from research.models import Department
from scraping.models import ScraperSource
from scraping.sources import (
    department_names,
    source_name,
    source_notes,
    unique_sources,
)


class Command(BaseCommand):
    help = "Seed the scraper source list from the official ODU directories."

    def add_arguments(self, parser):
        parser.add_argument(
            "--disable-others",
            action="store_true",
            help="Disable sources that are not part of the official directory list.",
        )

    def handle(self, *args, **options):
        departments: dict[str, Department] = {}
        for college, name, code in department_names():
            department, created = Department.objects.get_or_create(
                name=name, defaults={"code": code, "college": college}
            )
            changed = []
            if college and department.college != college:
                department.college = college
                changed.append("college")
            if code and not department.code:
                department.code = code
                changed.append("code")
            if changed:
                department.save(update_fields=changed)
            departments[name] = department
            if created:
                self.stdout.write(f"  department: {name} ({college})")

        official_urls: set[str] = set()
        created_count = 0
        updated_count = 0
        for source in unique_sources():
            department = departments.get(source.department)
            url = source.url
            official_urls.add(url.rstrip("/").lower())
            existing = ScraperSource.objects.filter(start_url=url).first()
            if existing is None:
                ScraperSource.objects.create(
                    name=source_name(source),
                    start_url=url,
                    department=department,
                    enabled=True,
                    notes=source_notes(source),
                )
                created_count += 1
            else:
                changed = []
                if existing.name != source_name(source):
                    existing.name = source_name(source)
                    changed.append("name")
                if department and existing.department_id != department.pk:
                    existing.department = department
                    changed.append("department")
                if existing.notes != source_notes(source):
                    existing.notes = source_notes(source)
                    changed.append("notes")
                if changed:
                    existing.save(update_fields=changed)
                updated_count += 1

        disabled = 0
        if options["disable_others"]:
            for extra in ScraperSource.objects.filter(enabled=True):
                if extra.start_url.rstrip("/").lower() not in official_urls:
                    extra.enabled = False
                    extra.save(update_fields=["enabled"])
                    disabled += 1

        self.stdout.write(
            self.style.SUCCESS(
                f"ODU directory sources ready: {created_count} created, "
                f"{updated_count} already present, {len(unique_sources())} total."
            )
        )
        if disabled:
            self.stdout.write(f"Disabled {disabled} non-directory source(s).")
        self.stdout.write(
            "Only people whose listed title is Assistant/Associate/Full Professor "
            "(or an equivalent research-professor rank) become professor records."
        )
