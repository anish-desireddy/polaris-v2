from django.urls import path

from . import views

urlpatterns = [
    path("applications/", views.application_list, name="application_list"),
    path("applications/apply/<int:pk>/", views.apply, name="apply"),
    path("applications/review/", views.application_review, name="application_review"),
    path(
        "applications/<int:pk>/",
        views.application_detail,
        name="application_detail",
    ),
    path(
        "applications/resume/<int:pk>/",
        views.download_resume,
        name="download_resume",
    ),
    path("faculty/", views.faculty_dashboard, name="faculty_dashboard"),
    path(
        "faculty/applications/<int:pk>/",
        views.faculty_application_detail,
        name="faculty_application_detail",
    ),
    path(
        "faculty/applications/<int:pk>/status/",
        views.faculty_application_status,
        name="faculty_application_status",
    ),
]
