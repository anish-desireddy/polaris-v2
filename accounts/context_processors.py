"""Small, deliberately non-blocking context helpers for the navigation."""

from django.conf import settings


def navigation(request):
    context = {
        "email_delivery_mode": settings.EMAIL_DELIVERY_MODE,
        "ai_matching_enabled": settings.AI_MATCHING_ENABLED,
        "nav_pending_applications": 0,
        "nav_application_count": 0,
        "nav_pending_reviews": 0,
        "nav_unread_notifications": 0,
    }
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return context

    try:
        from .notifications import unread_count

        context["nav_unread_notifications"] = unread_count(user)
        if user.role == user.Roles.STUDENT:
            context["nav_application_count"] = user.applications.count()
        elif user.role == user.Roles.FACULTY:
            from applications.models import Application

            context["nav_pending_applications"] = Application.objects.filter(
                professor__faculty_user=user,
                status__in=[
                    Application.Status.SUBMITTED,
                    Application.Status.UNDER_REVIEW,
                ],
            ).count()
        elif user.role == user.Roles.ADMIN:
            from research.models import ReviewQueue

            context["nav_pending_reviews"] = ReviewQueue.objects.filter(
                status=ReviewQueue.Status.PENDING
            ).count()
    except Exception:
        # Navigation must never break a page render.
        pass
    return context
