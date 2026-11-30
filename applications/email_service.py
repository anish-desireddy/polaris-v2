"""Email delivery abstraction.

The prototype's source of truth is the on-platform faculty inbox. Microsoft
Graph/Outlook delivery is intentionally not enabled. This module records an
honest delivery status for every application and gives a future integration a
clear seam: implement ``send`` in ``OutlookGraphService`` and return a ``SENT``
outcome only after Graph returns success.
"""

from __future__ import annotations

from dataclasses import dataclass

from django.conf import settings

from .models import EmailDelivery


@dataclass
class DeliveryOutcome:
    provider: str
    status: str
    detail: str
    recipient: str = ""


class InternalInboxService:
    provider = EmailDelivery.Provider.INTERNAL

    def send(self, application) -> DeliveryOutcome:
        recipient = application.professor.email or ""
        detail = (
            "The application is available in the faculty member's on-platform inbox. "
            "No email was sent."
        )
        if not recipient:
            detail += " No public faculty email address is available for this record."
        return DeliveryOutcome(
            provider=self.provider,
            status=EmailDelivery.Status.NOT_CONFIGURED,
            detail=detail,
            recipient=recipient,
        )


class OutlookGraphService:
    provider = EmailDelivery.Provider.OUTLOOK

    @staticmethod
    def is_configured() -> bool:
        return all(
            [
                settings.OUTLOOK_TENANT_ID,
                settings.OUTLOOK_CLIENT_ID,
                settings.OUTLOOK_CLIENT_SECRET,
                settings.OUTLOOK_SENDER_EMAIL,
            ]
        )

    def send(self, application) -> DeliveryOutcome:
        recipient = application.professor.email or ""
        if not self.is_configured():
            return DeliveryOutcome(
                provider=self.provider,
                status=EmailDelivery.Status.NOT_CONFIGURED,
                detail=(
                    "Outlook/Graph credentials are not configured. "
                    "No email was sent; the internal inbox remains the delivery method."
                ),
                recipient=recipient,
            )
        # Deliberately not implemented in the prototype. Do not return SENT here
        # until a real Graph API call has succeeded.
        return DeliveryOutcome(
            provider=self.provider,
            status=EmailDelivery.Status.FAILED,
            detail=(
                "Microsoft Graph delivery is not enabled in this prototype. "
                "No email was sent. The application is still available in the internal inbox."
            ),
            recipient=recipient,
        )


def get_email_service():
    if settings.EMAIL_DELIVERY_MODE == "outlook":
        return OutlookGraphService()
    return InternalInboxService()


def email_integration_status() -> dict:
    configured = OutlookGraphService.is_configured()
    mode = settings.EMAIL_DELIVERY_MODE
    if mode == "outlook" and configured:
        return {
            "mode": "outlook",
            "label": "Outlook configured (delivery not enabled)",
            "configured": True,
            "detail": (
                "Graph credentials are present, but automatic email delivery is disabled "
                "in this prototype."
            ),
        }
    if mode == "outlook":
        return {
            "mode": "outlook",
            "label": "Outlook not configured",
            "configured": False,
            "detail": "Outlook/Graph credentials are missing. Applications stay in the internal inbox.",
        }
    return {
        "mode": "internal",
        "label": "Internal inbox only",
        "configured": False,
        "detail": "Applications are visible to faculty on this platform. No email is sent.",
    }


def deliver_application(application) -> EmailDelivery:
    outcome = get_email_service().send(application)
    return EmailDelivery.objects.create(
        application=application,
        provider=outcome.provider,
        status=outcome.status,
        recipient=outcome.recipient[:254],
        detail=outcome.detail,
    )
