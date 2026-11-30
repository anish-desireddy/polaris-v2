"""Import the audited ODU research-entity dataset into the directory schema.

The command is idempotent and refuses to finish unless the reconciled counts
match the audit: 103 audited records, 91 published/verified, 12 review-only,
74 verified professor affiliations, and the preserved demo excluded.
"""

from __future__ import annotations

import json
from collections import Counter
from datetime import date, datetime, time
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from research.models import Department, LabAffiliation, Laboratory, Professor

DEFAULT_EXPORT = (
    settings.BASE_DIR / "reports" / "labs_discovery_2026-11-30" / "labs.json"
)
EXPECTED_RECORDS = 103
EXPECTED_VERIFIED = 91
EXPECTED_REVIEW = 12
EXPECTED_VERIFIED_AFFILIATIONS = 74

# The audit's WS-DL record retained the scraper's VMASC department. The
# official group is Computer Science (ws-dl.cs.odu.edu), so reconcile it here.
DEPARTMENT_OVERRIDES = {
    "existing-2": ("Computer Science", "College of Sciences"),
}


def _date_value(raw: str | None) -> datetime:
    try:
        checked = date.fromisoformat(raw or "2026-11-30")
    except ValueError:
        checked = date(2026, 11, 30)
    return timezone.make_aware(
        datetime.combine(checked, time(12)), timezone.get_default_timezone()
    )


def _role_for(record: dict) -> str:
    if record["id"] == "existing-22":
        return LabAffiliation.Role.DIRECTOR
    if record["entity_type"] in {
        Laboratory.EntityType.CENTER,
        Laboratory.EntityType.INSTITUTE,
    }:
        return LabAffiliation.Role.DIRECTOR
    if record["entity_type"] == Laboratory.EntityType.RESEARCH_GROUP:
        return LabAffiliation.Role.FACULTY
    return LabAffiliation.Role.PI


class Command(BaseCommand):
    help = "Import the audited 91 verified research entities and 12 review records."

    def add_arguments(self, parser):
        parser.add_argument(
            "--export",
            default=str(DEFAULT_EXPORT),
            help="Path to the audited labs.json export.",
        )

    @transaction.atomic
    def handle(self, *args, **options):
        export_path = Path(options["export"])
        if not export_path.exists():
            raise CommandError(f"Export not found: {export_path}")
        payload = json.loads(export_path.read_text(encoding="utf-8"))
        records = payload.get("records") or []
        if len(records) != EXPECTED_RECORDS:
            raise CommandError(
                f"Expected {EXPECTED_RECORDS} audited records, found {len(records)}."
            )

        existing_records = [r for r in records if r["source_kind"] == "existing"]
        new_records = [r for r in records if r["source_kind"] == "new"]
        if len(existing_records) != 53 or len(new_records) != 50:
            raise CommandError(
                "Audit split changed: expected 53 existing and 50 new records."
            )

        counters = Counter()
        missing_professors = []
        imported_ids = set()

        for record in records:
            audit_id = record["id"]
            if record["source_kind"] == "existing":
                laboratory = Laboratory.objects.filter(pk=record["db_pk"]).first()
                if laboratory is None:
                    raise CommandError(
                        f"Existing lab row {record['db_pk']} is missing; refusing to import."
                    )
                counters["existing_updated"] += 1
            else:
                laboratory = Laboratory.objects.filter(audit_id=audit_id).first()
                if laboratory is None:
                    laboratory = Laboratory(
                        identity_key=f"directory:{audit_id}"[:255],
                        name=record["name"],
                    )
                    counters["new_created"] += 1
                else:
                    counters["new_updated"] += 1

            department_name, college = DEPARTMENT_OVERRIDES.get(
                audit_id, (record["department"], record["college"])
            )
            department, department_created = Department.objects.get_or_create(
                name=department_name,
                defaults={"college": college or ""},
            )
            if department_created:
                counters["departments_created"] += 1
            elif college and not department.college:
                department.college = college
                department.save(update_fields=["college"])

            professors = []
            for entry in record.get("professors") or []:
                professor = Professor.objects.filter(pk=entry.get("pk")).first()
                if professor is None:
                    missing_professors.append((audit_id, entry))
                else:
                    professors.append(professor)

            aliases = [str(value) for value in (record.get("aliases") or []) if value]
            if record.get("stored_name") and record["stored_name"] != record["name"]:
                aliases.append(record["stored_name"])
            aliases = list(dict.fromkeys(aliases))
            source_urls = list(dict.fromkeys(record.get("source_urls") or []))
            evidence = record.get("evidence") or []
            primary_url = (
                (evidence[0].get("url") if evidence else "")
                or record.get("website")
                or (source_urls[0] if source_urls else "")
            )
            is_verified = record["status"] == "verified"

            # Preserve a curated description. Otherwise use the audit's short,
            # sourced research focus; never synthesize one.
            description = record.get("research_focus") or ""
            if laboratory.pk and laboratory.description.strip():
                description = laboratory.description

            laboratory.audit_id = audit_id
            laboratory.name = record["name"]
            laboratory.aliases = aliases
            laboratory.aliases_text = "; ".join(aliases)
            laboratory.entity_type = record["entity_type"]
            laboratory.department = department
            laboratory.college = college or department.college
            laboratory.description = description
            laboratory.website = record.get("website") or ""
            laboratory.source_url = primary_url
            laboratory.source_urls = source_urls
            laboratory.evidence = evidence
            laboratory.verification_status = record["status"]
            laboratory.is_published = is_verified
            laboratory.is_excluded = False
            laboratory.undergraduate_opportunities = (
                record.get("undergraduate_opportunities") or "unknown"
            )
            laboratory.undergraduate_note = record.get("undergraduate_note") or ""
            laboratory.last_verified = _date_value(record.get("checked"))

            professor_pks = {professor.pk for professor in professors}
            if professors and (
                laboratory.professor_id is None
                or laboratory.professor_id not in professor_pks
            ):
                laboratory.professor = professors[0]
            laboratory.save()
            imported_ids.add(laboratory.pk)

            for index, professor in enumerate(professors):
                affiliation, created = LabAffiliation.objects.get_or_create(
                    laboratory=laboratory,
                    professor=professor,
                    defaults={
                        "role": _role_for(record),
                        "is_primary": index == 0,
                        "source_url": primary_url,
                        "evidence": (
                            record.get("affiliation_note")
                            or (evidence[0].get("quote") if evidence else "")
                        ),
                        "is_verified": is_verified,
                        "is_active": True,
                        "last_verified": laboratory.last_verified,
                    },
                )
                if created:
                    counters["affiliations_created"] += 1
                elif affiliation.is_faculty_edited:
                    counters["affiliations_preserved"] += 1
                else:
                    affiliation.role = _role_for(record)
                    affiliation.is_primary = index == 0
                    affiliation.source_url = primary_url
                    affiliation.evidence = (
                        record.get("affiliation_note")
                        or (evidence[0].get("quote") if evidence else "")
                    )
                    affiliation.is_verified = is_verified
                    affiliation.is_active = True
                    affiliation.last_verified = laboratory.last_verified
                    affiliation.save()
                    counters["affiliations_updated"] += 1

        demo = Laboratory.objects.filter(
            identity_key__startswith="lab:applied intelligence lab"
        ).first()
        if demo is None:
            demo = Laboratory.objects.filter(
                name__icontains="Prototype Demo"
            ).first()
        if demo is not None:
            demo.is_excluded = True
            demo.is_published = False
            demo.verification_status = Laboratory.VerificationStatus.NEEDS_REVIEW
            demo.save(
                update_fields=[
                    "is_excluded",
                    "is_published",
                    "verification_status",
                    "updated_at",
                ]
            )
            counters["demo_excluded"] += 1

        if missing_professors:
            raise CommandError(
                "Professor records missing; import rolled back: "
                + ", ".join(f"{audit_id}:{entry.get('pk')}" for audit_id, entry in missing_professors)
            )

        imported = Laboratory.objects.filter(pk__in=imported_ids)
        published = imported.filter(
            is_published=True,
            is_excluded=False,
            verification_status=Laboratory.VerificationStatus.VERIFIED,
        ).count()
        review = imported.filter(
            is_excluded=False,
            verification_status=Laboratory.VerificationStatus.NEEDS_REVIEW,
        ).count()
        excluded = Laboratory.objects.filter(is_excluded=True).count()
        verified_affiliations = LabAffiliation.objects.filter(
            laboratory_id__in=imported_ids,
            is_verified=True,
            is_active=True,
        ).count()
        total_affiliations = LabAffiliation.objects.filter(
            laboratory_id__in=imported_ids
        ).count()

        if (
            imported.count() != EXPECTED_RECORDS
            or published != EXPECTED_VERIFIED
            or review != EXPECTED_REVIEW
            or excluded != 1
            or verified_affiliations != EXPECTED_VERIFIED_AFFILIATIONS
        ):
            raise CommandError(
                "Reconciliation failed; import rolled back. "
                f"records={imported.count()}, published={published}, "
                f"review={review}, excluded={excluded}, "
                f"verified_affiliations={verified_affiliations}."
            )

        result = {
            "export": str(export_path),
            "records": imported.count(),
            "published_verified": published,
            "needs_review": review,
            "excluded": excluded,
            "verified_affiliations": verified_affiliations,
            "total_affiliations": total_affiliations,
            "existing_rows": imported.filter(audit_id__startswith="existing-").count(),
            "new_rows": imported.filter(audit_id__startswith="new-").count(),
            "counters": dict(counters),
        }
        self.stdout.write(json.dumps(result, indent=2))
