from __future__ import annotations

import re

from django import forms
from django.utils import timezone

from accounts.forms import BootstrapFormMixin

from .models import LabAffiliation, Laboratory, Professor, ResearchOpportunity, split_terms


class ProfessorProfileForm(BootstrapFormMixin, forms.ModelForm):
    """Fields of the scraped professor record a faculty member may correct."""

    class Meta:
        model = Professor
        fields = [
            "name",
            "title",
            "admin_title",
            "email",
            "department",
            "research_interests",
            "research_areas",
            "research_summary",
            "lab_name",
            "lab_website",
            "personal_website",
            "profile_url",
        ]
        widgets = {
            "research_interests": forms.Textarea(attrs={"rows": 3}),
            "research_areas": forms.Textarea(attrs={"rows": 2}),
            "research_summary": forms.Textarea(attrs={"rows": 5}),
        }
        labels = {
            "name": "Full name",
            "title": "Academic title",
            "admin_title": "Administrative role",
            "email": "University email",
            "research_interests": "Research interests",
            "research_areas": "Research areas",
            "research_summary": "Research summary",
            "lab_name": "Laboratory or group",
            "lab_website": "Lab or group website",
            "personal_website": "Personal research website",
            "profile_url": "Official faculty profile URL",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._apply_styles()


class FacultyOpportunityForm(BootstrapFormMixin, forms.ModelForm):
    laboratory = forms.ModelChoiceField(
        queryset=Laboratory.objects.none(),
        required=False,
        label="Laboratory",
        help_text="Choose one of your existing laboratory records.",
    )
    lab_name = forms.CharField(
        required=False,
        label="Or add a laboratory name",
        max_length=200,
        help_text="A new laboratory record will be created for you.",
    )
    custom_questions_text = forms.CharField(
        required=False,
        label="Additional questions for applicants",
        help_text="One question per line. Answers appear with the application.",
        widget=forms.Textarea(attrs={"rows": 3}),
    )
    status = forms.ChoiceField(
        choices=[
            (ResearchOpportunity.Status.ACTIVE, "Open — accepting applications"),
            (ResearchOpportunity.Status.POTENTIAL, "Potential — students may inquire"),
        ],
        initial=ResearchOpportunity.Status.ACTIVE,
        label="Listing status",
    )

    class Meta:
        model = ResearchOpportunity
        fields = [
            "title",
            "description",
            "responsibilities",
            "requirements",
            "preferred_skills",
            "accepted_majors",
            "positions_available",
            "compensation",
            "weekly_hours",
            "resume_required",
            "essay_required",
            "deadline",
            "application_instructions",
            "contact_instructions",
            "status",
            "source_url",
        ]
        widgets = {
            "description": forms.Textarea(attrs={"rows": 5}),
            "responsibilities": forms.Textarea(attrs={"rows": 4}),
            "requirements": forms.Textarea(attrs={"rows": 3}),
            "preferred_skills": forms.Textarea(attrs={"rows": 2}),
            "accepted_majors": forms.Textarea(attrs={"rows": 2}),
            "application_instructions": forms.Textarea(attrs={"rows": 3}),
            "contact_instructions": forms.Textarea(attrs={"rows": 3}),
            "deadline": forms.DateInput(attrs={"type": "date"}),
        }
        labels = {
            "title": "Opportunity title",
            "description": "Short description",
            "responsibilities": "Detailed responsibilities",
            "requirements": "Required qualifications",
            "preferred_skills": "Preferred skills",
            "accepted_majors": "Student majors or backgrounds accepted",
            "positions_available": "Number of positions available",
            "compensation": "Paid, unpaid, or course credit",
            "weekly_hours": "Expected weekly time commitment",
            "resume_required": "Require a resume",
            "essay_required": "Require a written response",
            "deadline": "Application deadline (optional)",
            "application_instructions": "Application requirements",
            "contact_instructions": "Contact or additional instructions",
            "source_url": "External reference URL (optional)",
        }

    def __init__(self, *args, professor=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.professor = professor
        if professor is not None:
            self.fields["laboratory"].queryset = professor.laboratories.all()
        if self.instance and self.instance.pk:
            self.fields["custom_questions_text"].initial = "\n".join(
                self.instance.custom_questions or []
            )
        if self.instance and self.instance.pk and self.instance.laboratory_id:
            self.fields["lab_name"].initial = ""
        self.fields["deadline"].widget.attrs["min"] = timezone.localdate().isoformat()
        self._apply_styles()

    def clean_title(self):
        title = (self.cleaned_data.get("title") or "").strip()
        if title and len(title) < 4:
            raise forms.ValidationError("Give the posting a clear title.")
        return title

    def clean(self):
        cleaned = super().clean()
        laboratory = cleaned.get("laboratory")
        lab_name = (cleaned.get("lab_name") or "").strip()
        if laboratory and lab_name:
            self.add_error(
                "lab_name",
                "Choose an existing laboratory or enter a new name, not both.",
            )
        cleaned["lab_name"] = re.sub(r"\s+", " ", lab_name)
        questions = []
        for line in (cleaned.get("custom_questions_text") or "").splitlines():
            question = line.strip(" -•\t")
            if len(question) >= 4 and question not in questions:
                questions.append(question[:300])
        cleaned["custom_questions"] = questions[:8]
        deadline = cleaned.get("deadline")
        cleaned["deadline_is_past"] = bool(deadline and deadline < timezone.localdate())
        return cleaned

    def apply_to_instance(self, opportunity: ResearchOpportunity) -> ResearchOpportunity:
        """Save the cleaned form values onto the opportunity (no publication change)."""
        cleaned = self.cleaned_data
        for field in self.Meta.fields:
            value = cleaned.get(field)
            if field == "laboratory":
                continue
            if field == "deadline":
                opportunity.deadline = value
                continue
            if field == "status":
                opportunity.status = value or ResearchOpportunity.Status.ACTIVE
                continue
            setattr(opportunity, field, value)
        opportunity.custom_questions = cleaned.get("custom_questions") or []
        laboratory = cleaned.get("laboratory")
        lab_name = cleaned.get("lab_name")
        professor = self.professor
        if laboratory:
            opportunity.laboratory = laboratory
        elif lab_name and professor is not None:
            lab_key = re.sub(r"[^a-z0-9]+", "-", lab_name.lower()).strip("-")
            laboratory, _ = Laboratory.objects.get_or_create(
                identity_key=f"manual-lab:{professor.pk}:{lab_key}"[:255],
                defaults={
                    "name": lab_name,
                    "department": professor.department,
                    "professor": professor,
                    "verification_status": Laboratory.VerificationStatus.NEEDS_REVIEW,
                    "is_published": False,
                    "last_verified": timezone.now(),
                },
            )
            opportunity.laboratory = laboratory
        return opportunity


class AddLabAffiliationForm(BootstrapFormMixin, forms.ModelForm):
    """Request an affiliation with an existing published research entity."""

    class Meta:
        model = LabAffiliation
        fields = ["laboratory", "role"]
        labels = {
            "laboratory": "Research entity",
            "role": "Your role",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["laboratory"].queryset = Laboratory.objects.filter(
            is_published=True,
            is_excluded=False,
            verification_status=Laboratory.VerificationStatus.VERIFIED,
        ).order_by("name")
        self.fields["role"].initial = LabAffiliation.Role.FACULTY
        self._apply_styles()


class LabAffiliationRoleForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = LabAffiliation
        fields = ["role"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._apply_styles()


class RankingToggleForm(forms.Form):
    enabled = forms.BooleanField(required=False)
