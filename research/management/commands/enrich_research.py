"""Generate grounded AI summaries and opportunity classifications.

Examples:

    python manage.py enrich_research --summaries --limit 10 --report var/pilot.json
    python manage.py enrich_research --classify --limit 10
    python manage.py enrich_research --summaries --professor-id 42 --force
    python manage.py enrich_research --classify --retry-failed

Only stored database text is sent to Ollama; no page is re-crawled. Manual or
edited opportunities are skipped by design.
"""

from __future__ import annotations

import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db.models import Count, Q

from research.ai import ollama_status
from research.ai_enrich import (
    PROMPT_VERSION,
    classification_result,
    classify_opportunity,
    summarize_professor,
    summary_result,
)
from research.models import AIResearchSummary, Professor, ResearchOpportunity


class Command(BaseCommand):
    help = "Summarize professors and classify opportunities using local Ollama."

    def add_arguments(self, parser):
        parser.add_argument("--summaries", action="store_true", help="Generate professor summaries.")
        parser.add_argument("--classify", action="store_true", help="Classify scraped opportunities.")
        parser.add_argument("--limit", type=int, default=0, help="Maximum records per task (0 = all).")
        parser.add_argument(
            "--professor-id", type=int, action="append", default=[], help="Only these professor ids."
        )
        parser.add_argument(
            "--opportunity-id", type=int, action="append", default=[], help="Only these opportunity ids."
        )
        parser.add_argument(
            "--retry-failed", action="store_true", help="Re-run records whose last attempt failed."
        )
        parser.add_argument("--force", action="store_true", help="Re-process completed records.")
        parser.add_argument("--model", default="", help="Override the configured Ollama model.")
        parser.add_argument("--timeout", type=float, default=180, help="Per-record timeout in seconds.")
        parser.add_argument("--report", default="", help="Write a JSON result file here.")
        parser.add_argument("--quiet", action="store_true", help="Only print the final summary.")

    def handle(self, *args, **options):
        do_summaries = options["summaries"] or not options["classify"]
        do_classify = options["classify"] or not options["summaries"]
        model = options["model"] or None

        status = ollama_status(timeout=3)
        if not status["available"] or not status["model_installed"]:
            raise CommandError(
                f"Ollama is not ready: {status['message'] or 'model missing'}. "
                "Start it with `ollama serve` and install the configured model."
            )

        report: dict = {
            "generated_at": None,
            "prompt_version": PROMPT_VERSION,
            "model": model or status["model"],
            "summaries": [],
            "classifications": [],
        }

        if do_summaries:
            queryset = Professor.objects.select_related("department").order_by("pk")
            if options["professor_id"]:
                queryset = queryset.filter(pk__in=options["professor_id"])
            if options["retry_failed"]:
                queryset = queryset.filter(ai_summary__status=AIResearchSummary.Status.FAILED)
            elif not options["force"] and not options["professor_id"]:
                queryset = queryset.exclude(ai_summary__status=AIResearchSummary.Status.COMPLETE)
            if options["limit"]:
                queryset = queryset[: options["limit"]]
            professors = list(queryset)
            self.stdout.write(f"Summarizing {len(professors)} professor(s) with {model or status['model']}…")
            for index, professor in enumerate(professors, start=1):
                summary = summarize_professor(professor, model=model, timeout=options["timeout"])
                row = summary_result(summary)
                report["summaries"].append(row)
                if not options["quiet"]:
                    detail = row["error"] or (
                        f"{len(row['summary'].split())} words, {len(row['evidence'])} quote(s)"
                    )
                    self.stdout.write(f"  [{index}/{len(professors)}] {professor.name}: {row['status']} — {detail}")

        if do_classify:
            queryset = (
                ResearchOpportunity.objects.select_related("professor", "professor__department")
                .filter(origin=ResearchOpportunity.Origin.SCRAPER)
                .order_by("pk")
            )
            if options["opportunity_id"]:
                queryset = queryset.filter(pk__in=options["opportunity_id"])
            elif options["professor_id"]:
                queryset = queryset.filter(professor_id__in=options["professor_id"])
            if options["retry_failed"]:
                queryset = queryset.filter(
                    Q(ai_classified_at__isnull=True)
                    | Q(ai_rationale__icontains="did not return valid JSON")
                    | Q(ai_rationale__icontains="Not enough stored public text")
                )
            elif not options["force"] and not options["opportunity_id"]:
                queryset = queryset.filter(ai_classified_at__isnull=True)
            if options["limit"]:
                queryset = queryset[: options["limit"]]
            opportunities = list(queryset)
            self.stdout.write(f"Classifying {len(opportunities)} opportunity record(s)…")
            for index, opportunity in enumerate(opportunities, start=1):
                result = classify_opportunity(opportunity, model=model, timeout=options["timeout"])
                if result is None:
                    continue
                row = classification_result(result)
                report["classifications"].append(row)
                if not options["quiet"]:
                    self.stdout.write(
                        f"  [{index}/{len(opportunities)}] {row['name']}: {row['status']} — "
                        f"{row['rationale'][:110]}"
                    )

        summary_counts = {
            value: count
            for value, count in AIResearchSummary.objects.values_list("status")
            .annotate(total=Count("pk"))
            .order_by()
        }
        classification_counts = {
            value: count
            for value, count in ResearchOpportunity.objects.values_list("status")
            .annotate(total=Count("pk"))
            .order_by()
        }
        from django.utils import timezone

        report["generated_at"] = timezone.now().isoformat()
        report["summary_counts_total"] = summary_counts
        report["classification_counts_total"] = classification_counts

        if options["report"]:
            path = Path(options["report"]).expanduser()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
            self.stdout.write(f"Wrote {path}")

        self.stdout.write(
            self.style.SUCCESS(
                f"Done: {len(report['summaries'])} summarized, "
                f"{len(report['classifications'])} classified."
            )
        )
        self.stdout.write(f"Summary status totals: {summary_counts}")
        self.stdout.write(f"Opportunity status totals: {classification_counts}")
