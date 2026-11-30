from __future__ import annotations

from django import forms

from accounts.forms import BootstrapFormMixin

from .documents import validate_resume_upload
from .models import Application, UploadedDocument


class ResumeUploadForm(BootstrapFormMixin, forms.Form):
    file = forms.FileField(
        label="Resume (PDF)",
        help_text="PDF only, up to 5 MB.",
        widget=forms.ClearableFileInput(attrs={"accept": "application/pdf"}),
    )

    def clean_file(self):
        uploaded = self.cleaned_data["file"]
        validate_resume_upload(uploaded)
        return uploaded


class ApplicationDraftForm(BootstrapFormMixin, forms.Form):
    resume = forms.ModelChoiceField(
        queryset=UploadedDocument.objects.none(),
        required=False,
        empty_label=None,
        label="Choose a saved resume",
    )
    new_resume = forms.FileField(
        required=False,
        label="Or upload a different resume",
        help_text="PDF only, up to 5 MB. This becomes available in your profile.",
        widget=forms.ClearableFileInput(attrs={"accept": "application/pdf"}),
    )
    portfolio_url = forms.URLField(
        required=False, label="Portfolio URL (optional)"
    )
    message = forms.CharField(
        required=False,
        label="Personal message (optional)",
        widget=forms.Textarea(
            attrs={
                "rows": 5,
                "placeholder": "Briefly explain your interest in this research and what you can contribute.",
            }
        ),
        max_length=4000,
    )

    def __init__(self, *args, student=None, questions=None, essay_required=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.student = student
        self.question_fields = []
        if student is not None:
            self.fields["resume"].queryset = student.documents.filter(
                kind=UploadedDocument.Kind.RESUME, is_active=True
            )
        for index, question in enumerate(questions or []):
            name = f"question_{index}"
            self.fields[name] = forms.CharField(
                required=False,
                label=question,
                max_length=1500,
                widget=forms.Textarea(attrs={"rows": 2}),
            )
            self.question_fields.append((name, question))
        self.answer_fields = [self[name] for name, _ in self.question_fields]
        if essay_required:
            self.fields["message"].required = True
            self.fields["message"].label = "Written response (required)"
        self._apply_styles()
        self.fields["resume"].widget.attrs.update({"class": "form-select"})

    def answers(self) -> dict:
        return {
            question: (self.cleaned_data.get(name) or "").strip()
            for name, question in self.question_fields
            if (self.cleaned_data.get(name) or "").strip()
        }

    def clean_new_resume(self):
        uploaded = self.cleaned_data.get("new_resume")
        if uploaded:
            validate_resume_upload(uploaded)
        return uploaded

    def clean(self):
        cleaned = super().clean()
        if not cleaned.get("resume") and not cleaned.get("new_resume"):
            raise forms.ValidationError(
                "Select a saved resume or upload a PDF resume before continuing."
            )
        return cleaned


class FacultyStatusForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = Application
        fields = ["status", "faculty_note"]
        widgets = {"faculty_note": forms.Textarea(attrs={"rows": 3})}
        labels = {"faculty_note": "Private note (optional)"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._apply_styles()
