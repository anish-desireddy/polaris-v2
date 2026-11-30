from django import forms
from django.conf import settings
from django.contrib.auth.forms import AuthenticationForm, UserCreationForm

from .models import FacultyProfile, StudentProfile, User


class BootstrapFormMixin:
    """Apply Bootstrap classes without repeating widget config everywhere."""

    def _apply_styles(self):
        for name, field in self.fields.items():
            widget = field.widget
            if isinstance(widget, (forms.CheckboxInput, forms.RadioSelect)):
                continue
            existing = widget.attrs.get("class", "")
            if isinstance(widget, forms.Select):
                widget.attrs["class"] = f"{existing} form-select".strip()
            else:
                widget.attrs["class"] = f"{existing} form-control".strip()
            if field.required:
                widget.attrs.setdefault("required", "required")


class PlatformAuthenticationForm(BootstrapFormMixin, AuthenticationForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["username"].label = "Username"
        self.fields["password"].label = "Password"
        self._apply_styles()


class RegisterForm(BootstrapFormMixin, UserCreationForm):
    first_name = forms.CharField(max_length=150, label="First name")
    last_name = forms.CharField(max_length=150, label="Last name")
    email = forms.EmailField(label="University email")
    role = forms.ChoiceField(
        choices=[
            (User.Roles.STUDENT, "Student — explore and apply to research"),
            (User.Roles.FACULTY, "Faculty / staff — review applications"),
        ],
        initial=User.Roles.STUDENT,
        widget=forms.RadioSelect,
        label="I am a",
    )
    faculty_code = forms.CharField(
        required=False,
        label="Faculty access code",
        help_text="Only required if your administrator configured one.",
    )

    class Meta(UserCreationForm.Meta):
        model = User
        fields = (
            "first_name",
            "last_name",
            "email",
            "username",
            "role",
            "faculty_code",
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field_name in ("username", "password1", "password2"):
            self.fields[field_name].help_text = ""
        self.fields["username"].label = "Username"
        self.fields["username"].help_text = "You will use this to sign in."
        self.fields["password1"].label = "Password"
        self.fields["password2"].label = "Confirm password"
        self._apply_styles()

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("An account with this email already exists.")
        return email

    def clean(self):
        cleaned = super().clean()
        role = cleaned.get("role")
        code = (cleaned.get("faculty_code") or "").strip()
        if role == User.Roles.FACULTY:
            required_code = settings.FACULTY_SIGNUP_CODE
            if required_code and code != required_code:
                self.add_error(
                    "faculty_code",
                    "That faculty access code is not valid. Ask your administrator.",
                )
        return cleaned

    def save(self, commit=True):
        user = super().save(commit=False)
        user.email = self.cleaned_data["email"]
        user.first_name = self.cleaned_data["first_name"].strip()
        user.last_name = self.cleaned_data["last_name"].strip()
        user.role = self.cleaned_data["role"]
        if commit:
            user.save()
        return user


class StudentProfileForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = StudentProfile
        fields = [
            "major",
            "academic_year",
            "department",
            "research_interests",
            "skills",
            "bio",
            "portfolio_url",
            "linkedin_url",
            "github_url",
        ]
        widgets = {
            "research_interests": forms.Textarea(attrs={"rows": 3}),
            "skills": forms.Textarea(attrs={"rows": 3}),
            "bio": forms.Textarea(attrs={"rows": 4}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._apply_styles()


class FacultyProfileForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = FacultyProfile
        fields = ["title", "department", "office", "phone", "bio"]
        widgets = {"bio": forms.Textarea(attrs={"rows": 4})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._apply_styles()


class AccountSettingsForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = User
        fields = ["first_name", "last_name", "email"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._apply_styles()

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if (
            User.objects.filter(email__iexact=email)
            .exclude(pk=self.instance.pk)
            .exists()
        ):
            raise forms.ValidationError("Another account already uses this email.")
        return email
