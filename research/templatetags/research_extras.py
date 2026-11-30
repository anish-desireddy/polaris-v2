from django import template
from django.utils import timezone

from research.models import split_terms

register = template.Library()


@register.filter
def terms(value):
    return split_terms(value)


@register.filter
def initials(value):
    parts = [part for part in str(value or "").split() if part]
    if not parts:
        return "?"
    if len(parts) == 1:
        return parts[0][:1].upper()
    return (parts[0][:1] + parts[-1][:1]).upper()


@register.filter
def verified_label(value):
    if not value:
        return "Not verified"
    now = timezone.now()
    days = (now - value).days
    if days <= 0:
        return "Verified today"
    if days == 1:
        return "Verified yesterday"
    if days < 30:
        return f"Verified {days} days ago"
    return f"Verified {value:%b %d, %Y}"


@register.filter
def status_badge(status):
    from research.models import ResearchOpportunity

    meta = ResearchOpportunity.STATUS_META.get(
        status, ResearchOpportunity.STATUS_META[ResearchOpportunity.Status.NEEDS_REVIEW]
    )
    return meta["css"]
