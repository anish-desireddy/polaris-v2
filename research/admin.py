from django.contrib import admin

from .models import (
    Department,
    LabAffiliation,
    Laboratory,
    Professor,
    ResearchLink,
    ResearchOpportunity,
    ReviewQueue,
)


@admin.register(Department)
class DepartmentAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "college", "url")
    list_filter = ("college",)
    search_fields = ("name", "code", "college")


@admin.register(Professor)
class ProfessorAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "title",
        "rank",
        "department",
        "email",
        "faculty_user",
        "last_verified",
    )
    list_filter = ("department", "rank", "ai_ranking_enabled", "university")
    search_fields = ("name", "email", "research_interests", "lab_name", "rank")
    autocomplete_fields = ("faculty_user",)
    readonly_fields = ("identity_key", "first_seen", "updated_at")


@admin.register(ResearchLink)
class ResearchLinkAdmin(admin.ModelAdmin):
    list_display = (
        "url",
        "professor",
        "link_type",
        "confidence",
        "http_status",
        "is_active",
        "is_edited",
    )
    list_filter = ("link_type", "confidence", "is_active", "is_edited")
    search_fields = ("url", "anchor_text", "heading", "professor__name")
    readonly_fields = ("normalized_url", "found_at")


@admin.register(Laboratory)
class LaboratoryAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "entity_type",
        "department",
        "professor",
        "verification_status",
        "is_published",
        "last_verified",
    )
    search_fields = ("name", "aliases_text", "description", "professor__name")
    list_filter = (
        "entity_type",
        "verification_status",
        "is_published",
        "is_excluded",
        "department",
    )
    readonly_fields = ("created_at", "updated_at")


@admin.register(LabAffiliation)
class LabAffiliationAdmin(admin.ModelAdmin):
    list_display = (
        "professor",
        "laboratory",
        "role",
        "is_primary",
        "is_verified",
        "is_active",
        "is_faculty_edited",
    )
    list_filter = ("role", "is_verified", "is_active", "is_faculty_edited")
    search_fields = ("professor__name", "laboratory__name", "evidence")
    readonly_fields = ("created_at", "updated_at")


@admin.register(ResearchOpportunity)
class ResearchOpportunityAdmin(admin.ModelAdmin):
    list_display = (
        "display_title",
        "professor",
        "status",
        "publication_state",
        "deadline",
        "origin",
        "department",
        "last_verified",
    )
    list_filter = ("status", "publication_state", "origin", "department")
    search_fields = (
        "title",
        "professor__name",
        "description",
        "professor__research_interests",
    )
    readonly_fields = ("first_seen", "updated_at", "external_key")


@admin.register(ReviewQueue)
class ReviewQueueAdmin(admin.ModelAdmin):
    list_display = ("reason", "professor", "status", "created_at", "resolved_by")
    list_filter = ("reason", "status")
    search_fields = ("professor__name", "detail", "source_url")
    readonly_fields = ("created_at", "resolved_at")
