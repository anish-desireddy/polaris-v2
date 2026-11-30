from __future__ import annotations

import ipaddress
from urllib.parse import urlparse

from django import forms

from accounts.forms import BootstrapFormMixin

from .models import ScraperSource


def _is_private_host(hostname: str) -> bool:
    host = (hostname or "").lower()
    if host in {"localhost", "0.0.0.0", "::1"} or host.endswith(".localhost"):
        return True
    try:
        address = ipaddress.ip_address(host)
        return address.is_private or address.is_loopback or address.is_link_local
    except ValueError:
        return False


class ScraperSourceForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = ScraperSource
        fields = ["name", "start_url", "department", "notes", "enabled"]
        widgets = {
            "notes": forms.TextInput(attrs={"placeholder": "Optional note for the team"}),
        }
        labels = {
            "start_url": "Starting URL",
            "enabled": "Enable scheduled runs",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._apply_styles()

    def clean_start_url(self):
        url = self.cleaned_data["start_url"].strip()
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise forms.ValidationError("Enter a full http:// or https:// URL.")
        if _is_private_host(parsed.hostname):
            raise forms.ValidationError(
                "Private or local addresses are not allowed as crawl targets."
            )
        return url


class ScheduleForm(BootstrapFormMixin, forms.Form):
    interval_days = forms.IntegerField(
        min_value=1, max_value=365, initial=14, label="Run every (days)"
    )
    auto_run_enabled = forms.BooleanField(
        required=False,
        initial=True,
        label="Enable automatic scheduled runs",
        help_text="The scheduler command must also be running.",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._apply_styles()


class ImportResultForm(BootstrapFormMixin, forms.Form):
    path = forms.CharField(
        label="Path to research_results.json",
        max_length=500,
        help_text="Use the existing scraper's structured JSON output. This does not run a crawl.",
    )
    source = forms.ModelChoiceField(
        queryset=ScraperSource.objects.all(),
        required=False,
        empty_label="No source association",
        label="Associate with source",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._apply_styles()
