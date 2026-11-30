"""Repair department data created from unreliable scraper text.

Older imports stored the crawler's ``department`` string verbatim, which put
academic titles ("Assistant Professor"), offices ("Academic Affairs") and
colleges into the Department table. This command:

* merges duplicate spellings onto the official directory names ("&" vs "and"),
* restores each major unit's college,
* backfills the verified faculty rank from the stored academic title, and
* removes now-empty non-department rows.

It is idempotent and safe to run after any import:

    python manage.py repair_departments --dry-run
    python manage.py repair_departments
"""

from __future__ import annotations

from django.core.management.base import BaseCommand
from django.db import transaction

from research.departments import canonical_department, is_department_unit
from research.eligibility import ELIGIBLE, classify_title
from research.models import Department, Laboratory, Professor, ResearchOpportunity
from scraping.models import ScraperSource


class Command(BaseCommand):
    help = "Merge mis-parsed departments and backfill faculty ranks."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run", action="store_true", help="Report changes without writing."
        )

    def handle(self, *args, **options):
        dry_run = options["dry_run"]
        merged = 0
        rank_filled = 0
        removed = 0

        with transaction.atomic():
            for professor in Professor.objects.filter(rank=""):
                verdict = classify_title(professor.title)
                if verdict.kind != ELIGIBLE:
                    continue
                professor.rank = verdict.rank[:120]
                if not dry_run:
                    professor.save(update_fields=["rank", "updated_at"])
                rank_filled += 1

            for department in list(Department.objects.all()):
                canonical = canonical_department(department.name)
                if canonical is None:
                    continue
                name, college, code = canonical
                if name == department.name:
                    if college and department.college != college and not dry_run:
                        department.college = college
                        department.save(update_fields=["college"])
                    continue
                target = Department.objects.filter(name=name).first()
                self.stdout.write(f"  merge {department.name!r} -> {name!r}")
                if not dry_run:
                    if target is None:
                        target = Department.objects.create(
                            name=name[:200], college=college[:200], code=code[:20]
                        )
                    elif college and not target.college:
                        target.college = college
                        target.save(update_fields=["college"])
                    Professor.objects.filter(department=department).update(department=target)
                    Laboratory.objects.filter(department=department).update(department=target)
                    ResearchOpportunity.objects.filter(department=department).update(
                        department=target
                    )
                    ScraperSource.objects.filter(department=department).update(
                        department=target
                    )
                    department.delete()
                merged += 1

            for department in list(Department.objects.all()):
                if is_department_unit(department.name):
                    continue
                unassigned = Professor.objects.filter(department=department).count()
                unassigned += Laboratory.objects.filter(department=department).count()
                unassigned += ResearchOpportunity.objects.filter(department=department).count()
                self.stdout.write(
                    f"  remove non-department {department.name!r} "
                    f"(unassign {unassigned} record(s))"
                )
                if not dry_run:
                    # Never keep a title/office as a department. Records stay,
                    # but without a false affiliation until their directory is
                    # crawled again.
                    Professor.objects.filter(department=department).update(department=None)
                    Laboratory.objects.filter(department=department).update(department=None)
                    ResearchOpportunity.objects.filter(department=department).update(
                        department=None
                    )
                    ScraperSource.objects.filter(department=department).update(department=None)
                    department.delete()
                removed += 1

        prefix = "Would" if dry_run else "Did"
        self.stdout.write(
            self.style.SUCCESS(
                f"{prefix}: backfill {rank_filled} rank(s), merge {merged} department(s), "
                f"remove {removed} non-department row(s)."
            )
        )
