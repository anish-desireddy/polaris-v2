"""Internal notifications.

The prototype keeps every notice on the platform. Microsoft Graph / Outlook
delivery is documented in ``applications/email_service.py`` and the README but
is deliberately not enabled: no email can be sent from a professor's mailbox
without their explicit authorization.
"""

from __future__ import annotations

from django.urls import reverse

from .models import Notification


def notify(user, title: str, body: str = "", url: str = "", kind: str = "system") -> Notification:
    return Notification.objects.create(
        user=user,
        title=title[:200],
        body=body,
        url=url[:300],
        kind=kind,
    )


def notify_application_status(application) -> Notification | None:
    """Tell the student their application status changed (in-platform only)."""
    student = application.student
    professor = application.professor
    status = application.get_status_display()
    if application.status == application.Status.ACCEPTED:
        body = (
            f"{professor.name} accepted your application for "
            f"'{application.opportunity.display_title}'. Follow-up details will arrive "
            f"through this platform or the faculty member's ODU email."
        )
    elif application.status == application.Status.REJECTED:
        body = (
            f"{professor.name} has finished reviewing applications for "
            f"'{application.opportunity.display_title}'. This application was not "
            f"selected, but other opportunities remain open."
        )
    else:
        body = (
            f"Your application to '{application.opportunity.display_title}' with "
            f"{professor.name} is now marked {status}."
        )
    return notify(
        student,
        f"Application update: {status}",
        body,
        reverse("application_detail", args=[application.pk]),
        Notification.Kind.APPLICATION_STATUS,
    )


def notify_professor(professor, title: str, body: str, url: str = "") -> Notification | None:
    if not professor.faculty_user_id:
        return None
    return notify(
        professor.faculty_user,
        title,
        body,
        url,
        Notification.Kind.SCRAPED_UPDATE,
    )


def unread_count(user) -> int:
    if not getattr(user, "is_authenticated", False):
        return 0
    return Notification.objects.filter(user=user, is_read=False).count()
