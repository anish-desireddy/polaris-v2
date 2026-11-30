from django.contrib import admin

from .models import ApplicantRanking, Application, EmailDelivery, UploadedDocument


@admin.register(UploadedDocument)
class UploadedDocumentAdmin(admin.ModelAdmin):
    list_display = ("original_name", "student", "kind", "size", "uploaded_at", "is_active")
    search_fields = ("student__username", "student__email", "original_name")
    readonly_fields = ("uploaded_at", "size", "content_type", "resume_text")


@admin.register(Application)
class ApplicationAdmin(admin.ModelAdmin):
    list_display = ("student", "opportunity", "professor", "status", "submitted_at")
    list_filter = ("status", "submitted_at")
    search_fields = ("student__username", "student__email", "professor__name")
    readonly_fields = ("submitted_at", "updated_at", "status_updated_at")


@admin.register(EmailDelivery)
class EmailDeliveryAdmin(admin.ModelAdmin):
    list_display = ("application", "provider", "status", "recipient", "created_at")
    list_filter = ("provider", "status")
    readonly_fields = ("created_at",)


@admin.register(ApplicantRanking)
class ApplicantRankingAdmin(admin.ModelAdmin):
    list_display = ("application", "score", "rank", "method", "generated_at")
    list_filter = ("method",)
    readonly_fields = ("generated_at",)
