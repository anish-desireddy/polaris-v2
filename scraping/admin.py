from django.contrib import admin

from .models import ScraperRun, ScraperSchedule, ScraperSource


@admin.register(ScraperSource)
class ScraperSourceAdmin(admin.ModelAdmin):
    list_display = ("name", "start_url", "department", "enabled", "last_run_at")
    list_filter = ("enabled", "department")
    search_fields = ("name", "start_url")


@admin.register(ScraperSchedule)
class ScraperScheduleAdmin(admin.ModelAdmin):
    list_display = ("interval_days", "auto_run_enabled", "updated_at")


@admin.register(ScraperRun)
class ScraperRunAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "source",
        "status",
        "trigger",
        "started_at",
        "pages_processed",
        "professors_found",
        "review_count",
    )
    list_filter = ("status", "trigger")
    readonly_fields = ("started_at",)
