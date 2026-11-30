from django.contrib.auth import views as auth_views
from django.urls import path, reverse_lazy

from . import views

urlpatterns = [
    path("", views.home, name="home"),
    path("login/", views.PlatformLoginView.as_view(), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("register/", views.RegisterView.as_view(), name="register"),
    path("after-login/", views.after_login, name="after_login"),
    path("profile/", views.student_profile, name="student_profile"),
    path("faculty/profile/", views.faculty_profile, name="faculty_profile"),
    path(
        "faculty/links/<int:pk>/feedback/",
        views.faculty_link_feedback,
        name="faculty_link_feedback",
    ),
    path("settings/", views.account_settings, name="account_settings"),
    path("notifications/", views.notification_list, name="notifications"),
    path(
        "notifications/read/",
        views.notifications_mark_read,
        name="notifications_mark_read",
    ),
    path(
        "settings/password/",
        auth_views.PasswordChangeView.as_view(
            template_name="auth/password_change.html",
            success_url=reverse_lazy("password_change_done"),
        ),
        name="password_change",
    ),
    path(
        "settings/password/done/",
        auth_views.PasswordChangeDoneView.as_view(
            template_name="auth/password_change_done.html"
        ),
        name="password_change_done",
    ),
]
