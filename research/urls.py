from django.urls import path

from . import views

urlpatterns = [
    path("dashboard/", views.student_dashboard, name="student_dashboard"),
    path("labs/", views.labs_directory, name="labs"),
    path("labs/<int:pk>/", views.lab_detail, name="lab_detail"),
    path("explore/", views.explore, name="explore"),
    path("explore/results/", views.explore_results, name="explore_results"),
    path(
        "explore/professor/<int:pk>/",
        views.professor_detail,
        name="professor_detail",
    ),
    path("explore/<int:pk>/", views.opportunity_detail, name="opportunity_detail"),
    path(
        "faculty/opportunities/",
        views.faculty_opportunities,
        name="faculty_opportunities",
    ),
    path(
        "faculty/opportunities/new/",
        views.faculty_opportunity_new,
        name="faculty_opportunity_new",
    ),
    path(
        "faculty/opportunities/<int:pk>/edit/",
        views.faculty_opportunity_edit,
        name="faculty_opportunity_edit",
    ),
    path(
        "faculty/opportunities/<int:pk>/publish/",
        views.faculty_opportunity_publish,
        name="faculty_opportunity_publish",
    ),
    path(
        "faculty/opportunities/<int:pk>/unpublish/",
        views.faculty_opportunity_unpublish,
        name="faculty_opportunity_unpublish",
    ),
    path(
        "faculty/opportunities/<int:pk>/close/",
        views.faculty_opportunity_close,
        name="faculty_opportunity_close",
    ),
    path(
        "faculty/opportunities/<int:pk>/reopen/",
        views.faculty_opportunity_reopen,
        name="faculty_opportunity_reopen",
    ),
    path(
        "faculty/opportunities/<int:pk>/applicants/",
        views.faculty_opportunity_applicants,
        name="faculty_opportunity_applicants",
    ),
    path(
        "faculty/opportunities/<int:pk>/ai-ranking/",
        views.faculty_ai_ranking_toggle,
        name="faculty_ai_ranking_toggle",
    ),
    path(
        "faculty/opportunities/<int:pk>/ranking/refresh/",
        views.faculty_ranking_refresh,
        name="faculty_ranking_refresh",
    ),
    path("faculty/labs/", views.faculty_labs, name="faculty_labs"),
    path("faculty/applicants/", views.faculty_applicants, name="faculty_applicants"),
    path(
        "faculty/scraped-updates/",
        views.faculty_scraped_update,
        name="faculty_scraped_update",
    ),
]
