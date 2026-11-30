"""Expire opportunities whose deadline has passed.

Deadlines are also enforced when pages are rendered, but this command can be
scheduled so the database is updated even when nobody is browsing:

    python manage.py expire_opportunities
"""

from __future__ import annotations

from django.core.management.base import BaseCommand
from django.utils import timezone

from research.models import ResearchOpportunity


class Command(BaseCommand):
    help = "Mark published opportunities past their deadline as expired."

    def handle(self, *args, **options):
        today = timezone.localdate()
        due = ResearchOpportunity.objects.filter(
            publication_state=ResearchOpportunity.PublicationState.PUBLISHED,
            deadline__lt=today,
        )
        count = due.count()
        due.update(
            publication_state=ResearchOpportunity.PublicationState.EXPIRED,
            closed_at=timezone.now(),
            updated_at=timezone.now(),
        )
        self.stdout.write(
            self.style.SUCCESS(f"{count} opportunit{'y' if count == 1 else 'ies'} expired.")
        )
