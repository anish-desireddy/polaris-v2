from django.urls import reverse

from .models import User


def dashboard_url_for(user) -> str:
    if not getattr(user, "is_authenticated", False):
        return reverse("login")
    if user.role == User.Roles.ADMIN:
        return reverse("scraper_console")
    if user.role == User.Roles.FACULTY:
        return reverse("faculty_dashboard")
    return reverse("student_dashboard")
