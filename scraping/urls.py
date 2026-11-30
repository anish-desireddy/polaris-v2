from django.urls import path

from . import views

urlpatterns = [
    path("scraper/", views.console, name="scraper_console"),
    path("scraper/sources/add/", views.add_source, name="scraper_add_source"),
    path(
        "scraper/sources/<int:pk>/toggle/",
        views.toggle_source,
        name="scraper_toggle_source",
    ),
    path("scraper/sources/<int:pk>/run/", views.trigger_run, name="scraper_trigger_run"),
    path("scraper/schedule/", views.update_schedule, name="scraper_update_schedule"),
    path("scraper/import/", views.import_result, name="scraper_import_result"),
    path("scraper/runs/<int:pk>/", views.run_detail, name="scraper_run_detail"),
    path(
        "scraper/reviews/<int:pk>/resolve/",
        views.resolve_review,
        name="scraper_resolve_review",
    ),
]
