from __future__ import annotations

import json
from pathlib import Path

from django.contrib import messages
from django.db.models import OuterRef, Subquery
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from accounts.decorators import admin_required
from research.models import ReviewQueue

from .forms import ImportResultForm, ScheduleForm, ScraperSourceForm
from .models import ScraperRun, ScraperSchedule, ScraperSource
from .runner import (
    ScraperBusy,
    ScraperConfigError,
    import_result_file,
    next_scheduled_run,
    reconcile_runs,
    scraper_health,
    start_run,
)


def _source_operations():
    """Attach each source's latest run and compute pipeline totals."""
    latest_run_id = (
        ScraperRun.objects.filter(source=OuterRef("pk"))
        .order_by("-started_at")
        .values("pk")[:1]
    )
    sources = list(
        ScraperSource.objects.select_related("department")
        .annotate(latest_run_id=Subquery(latest_run_id))
        .order_by("department__college", "department__name", "name")
    )
    latest_runs = {
        run.pk: run
        for run in ScraperRun.objects.filter(
            pk__in=[source.latest_run_id for source in sources if source.latest_run_id]
        ).select_related("source")
    }
    for source in sources:
        source.latest_run = latest_runs.get(source.latest_run_id)

    enabled = [source for source in sources if source.enabled]
    attempted = [source for source in enabled if source.latest_run is not None]
    crawl_ok = [
        source
        for source in attempted
        if source.latest_run.crawl_status == ScraperRun.CrawlStatus.COMPLETED
    ]
    import_ok = [
        source
        for source in attempted
        if source.latest_run.import_status == ScraperRun.ImportStatus.COMPLETED
    ]
    failed = [
        source
        for source in attempted
        if source.latest_run.status == ScraperRun.Status.FAILED
    ]
    latest = [source.latest_run for source in attempted]
    pipeline = {
        "configured": len(enabled),
        "attempted": len(attempted),
        "crawl_ok": len(crawl_ok),
        "import_ok": len(import_ok),
        "failed": len(failed),
        "not_attempted": len(enabled) - len(attempted),
        "pages": sum(run.pages_processed for run in latest),
        "extracted": sum(run.professors_found for run in latest),
        "imported": sum(run.professors_imported for run in latest),
        "created": sum(run.professors_created for run in latest),
        "updated": sum(run.professors_updated for run in latest),
        "skipped": sum(run.professors_skipped for run in latest),
        "reviews": ReviewQueue.objects.filter(
            status=ReviewQueue.Status.PENDING
        ).count(),
        "new_reviews": sum(run.review_count for run in latest),
    }
    return sources, pipeline


def _console_context(request, source_form=None, import_form=None):
    schedule = ScraperSchedule.load()
    runs = list(ScraperRun.objects.select_related("source", "triggered_by")[:12])
    sources, pipeline = _source_operations()
    running = next(
        (
            run
            for run in runs
            if run.status in {ScraperRun.Status.RUNNING, ScraperRun.Status.QUEUED}
        ),
        None,
    )
    reviews = list(
        ReviewQueue.objects.filter(status=ReviewQueue.Status.PENDING).select_related(
            "professor", "opportunity", "run"
        )[:25]
    )
    return {
        "sources": sources,
        "pipeline": pipeline,
        "schedule": schedule,
        "schedule_form": ScheduleForm(
            initial={
                "interval_days": schedule.interval_days,
                "auto_run_enabled": schedule.auto_run_enabled,
            }
        ),
        "source_form": source_form or ScraperSourceForm(),
        "import_form": import_form or ImportResultForm(),
        "runs": runs,
        "latest_run": runs[0] if runs else None,
        "running": running,
        "health": scraper_health(),
        "reviews": reviews,
        "review_count": len(reviews),
        "next_run": next_scheduled_run(schedule),
    }


@admin_required
def console(request):
    reconcile_runs()
    context = _console_context(request)
    latest = context["latest_run"]
    context["stats_pretty"] = (
        json.dumps(latest.stats, indent=2)[:8000] if latest and latest.stats else ""
    )
    return render(request, "manage/scraper.html", context)


@admin_required
@require_POST
def add_source(request):
    form = ScraperSourceForm(request.POST)
    if form.is_valid():
        source = form.save(commit=False)
        source.created_by = request.user
        source.save()
        messages.success(request, f"Added source “{source.name}”.")
        return redirect("scraper_console")
    messages.error(request, "The source could not be added. Check the highlighted fields.")
    return render(
        request, "manage/scraper.html", _console_context(request, source_form=form)
    )


@admin_required
@require_POST
def toggle_source(request, pk: int):
    source = get_object_or_404(ScraperSource, pk=pk)
    source.enabled = not source.enabled
    source.save(update_fields=["enabled"])
    messages.success(
        request,
        f"{source.name} is now {'enabled' if source.enabled else 'disabled'}.",
    )
    return redirect("scraper_console")


@admin_required
@require_POST
def trigger_run(request, pk: int):
    source = get_object_or_404(ScraperSource, pk=pk)
    try:
        run = start_run(source, user=request.user)
        messages.success(
            request,
            f"Scraper run #{run.pk} started in the background. "
            "Results are imported automatically when it finishes.",
        )
    except ScraperBusy as exc:
        messages.warning(request, str(exc))
    except (ScraperConfigError, OSError) as exc:
        messages.error(request, f"Could not start the scraper: {exc}")
    return redirect("scraper_console")


@admin_required
@require_POST
def update_schedule(request):
    form = ScheduleForm(request.POST)
    if form.is_valid():
        schedule = ScraperSchedule.load()
        schedule.interval_days = form.cleaned_data["interval_days"]
        schedule.auto_run_enabled = form.cleaned_data["auto_run_enabled"]
        schedule.save()
        messages.success(
            request,
            "Schedule updated. Remember that the scheduler service must be running "
            "for automatic runs.",
        )
    else:
        messages.error(request, "The schedule values were not valid.")
    return redirect("scraper_console")


@admin_required
@require_POST
def import_result(request):
    form = ImportResultForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Enter a valid result file path.")
        return redirect("scraper_console")
    try:
        run = import_result_file(
            form.cleaned_data["path"],
            source=form.cleaned_data["source"],
            user=request.user,
        )
        messages.success(
            request,
            f"Imported structured results from run #{run.pk}: "
            f"{run.professors_found} professors, {run.laboratories_found} laboratories, "
            f"{run.openings_found} active openings.",
        )
    except (ScraperConfigError, OSError, ValueError) as exc:
        messages.error(request, f"Import failed: {exc}")
    return redirect("scraper_console")


@admin_required
@require_POST
def resolve_review(request, pk: int):
    review = get_object_or_404(ReviewQueue, pk=pk)
    decision = request.POST.get("decision", "resolved")
    if decision not in {ReviewQueue.Status.RESOLVED, ReviewQueue.Status.DISMISSED}:
        decision = ReviewQueue.Status.RESOLVED
    review.resolve(request.user, status=decision)
    messages.success(request, "Review item updated.")
    return redirect("scraper_console")


@admin_required
def run_detail(request, pk: int):
    run = get_object_or_404(
        ScraperRun.objects.select_related("source", "triggered_by"), pk=pk
    )
    result_exists = bool(run.result_path and Path(run.result_path).exists())
    return render(
        request,
        "manage/scraper_run.html",
        {
            "run": run,
            "log_tail": run.log_tail(200),
            "stats_pretty": json.dumps(run.stats, indent=2) if run.stats else "",
            "result_exists": result_exists,
            "reviews": run.review_items.select_related("professor")[:50],
        },
    )
