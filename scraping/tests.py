import json
import shutil
import tempfile
from pathlib import Path

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import User

from research.models import (
    Laboratory,
    Professor,
    ResearchLink,
    ResearchOpportunity,
    ReviewQueue,
)
from scraping.ingest import ingest_result
from scraping.models import ScraperRun, ScraperSource
from scraping.runner import import_result_file


def make_result(*, category=1, evidence=True, lab_name="Vision Lab", professors=None):
    if professors is not None:
        return {
            "schema_version": "1.0",
            "scan": {
                "id": "scan_test",
                "url": "https://www.cs.odu.edu/",
                "final_url": "https://www.cs.odu.edu/",
                "summary": {},
                "stats": {"pages_visited": 12},
                "ai": {"status": "complete"},
                "warnings": [],
            },
            "professors": professors,
            "crawl": {"manual_review": []},
        }
    return {
        "schema_version": "1.0",
        "scan": {
            "id": "scan_test",
            "url": "https://www.cs.odu.edu/",
            "final_url": "https://www.cs.odu.edu/",
            "summary": {"professors_identified": 1},
            "stats": {"pages_visited": 12},
            "ai": {"status": "complete"},
            "warnings": [],
        },
        "professors": [
            {
                "id": "prof_001",
                "name": "Alice Zhang",
                "title": "Assistant Professor",
                "department": "Computer Science",
                "university": "Old Dominion University",
                "email": "azhang@odu.edu",
                "profile_url": "https://www.odu.edu/directory/alice-zhang/",
                "research": {
                    "interests": ["machine learning"],
                    "technologies": ["Python", "PyTorch"],
                    "lab_name": lab_name,
                    "summary": "Computer vision and applied deep learning.",
                    "ai_generated": True,
                },
                "sources": ["https://www.odu.edu/directory/alice-zhang/"],
                "opportunity": {
                    "category": category,
                    "category_label": "Confirmed open position"
                    if category == 1
                    else "Potential opportunity",
                    "confidence": 80 if category == 1 else 20,
                    "evidence": [
                        {
                            "url": "https://www.odu.edu/directory/alice-zhang/",
                            "quote": "We are recruiting undergraduate researchers for the vision lab.",
                            "page_title": "Alice Zhang",
                            "date": "2026-01-15",
                            "current": True,
                            "reasons": ["explicit opening"],
                        }
                    ]
                    if evidence
                    else [],
                },
                "analysis": {"status": "complete", "provider": "ollama"},
            }
        ],
        "crawl": {"manual_review": []},
    }


class ScraperOperationsTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            username="scraper-admin",
            email="admin@odu.edu",
            password="TestPass!234",
            role=User.Roles.ADMIN,
        )
        self.source = ScraperSource.objects.create(
            name="Biological Sciences",
            start_url="https://www.odu.edu/biological-sciences/directory",
        )

    def test_dashboard_separates_crawl_import_and_skipped_counts(self):
        ScraperRun.objects.create(
            source=self.source,
            status=ScraperRun.Status.COMPLETED,
            crawl_status=ScraperRun.CrawlStatus.COMPLETED,
            import_status=ScraperRun.ImportStatus.COMPLETED,
            pages_processed=48,
            professors_found=44,
            professors_imported=29,
            professors_created=1,
            professors_updated=28,
            professors_skipped=15,
            review_count=4,
        )
        self.client.force_login(self.admin)
        response = self.client.get(reverse("scraper_console"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Sources attempted")
        self.assertContains(response, "Crawls succeeded")
        self.assertContains(response, "Imports succeeded")
        self.assertContains(response, "44")
        self.assertContains(response, "29")
        self.assertContains(response, "15")
        self.assertContains(response, "Import")

    def test_dashboard_shows_source_failure_with_full_error(self):
        ScraperRun.objects.create(
            source=self.source,
            status=ScraperRun.Status.FAILED,
            crawl_status=ScraperRun.CrawlStatus.FAILED,
            import_status=ScraperRun.ImportStatus.NOT_RUN,
            error_message="HTTP 500 from the source directory",
        )
        self.source.last_failure_at = timezone.now()
        self.source.last_error = "HTTP 500 from the source directory"
        self.source.save(update_fields=["last_failure_at", "last_error"])
        self.client.force_login(self.admin)
        response = self.client.get(reverse("scraper_console"))
        self.assertContains(response, "HTTP 500 from the source directory")
        self.assertContains(response, "Failed")
        self.assertContains(response, "0 not attempted")


class IngestionTests(TestCase):
    def setUp(self):
        self.tempdir = tempfile.mkdtemp(prefix="odu-ingest-tests-")
        self.addCleanup(shutil.rmtree, self.tempdir, ignore_errors=True)

    def write(self, payload, name="research_results.json"):
        path = Path(self.tempdir) / name
        path.write_text(json.dumps(payload), encoding="utf-8")
        return path

    def new_run(self, trigger=ScraperRun.Trigger.IMPORT):
        return ScraperRun.objects.create(
            status=ScraperRun.Status.RUNNING,
            trigger=trigger,
            started_at=timezone.now(),
        )

    def test_ingest_creates_professor_lab_and_opportunity(self):
        run = self.new_run()
        stats = ingest_result(run, self.write(make_result()))
        self.assertEqual(Professor.objects.count(), 1)
        self.assertEqual(Laboratory.objects.count(), 1)
        opportunity = ResearchOpportunity.objects.get()
        self.assertEqual(opportunity.status, ResearchOpportunity.Status.ACTIVE)
        self.assertEqual(opportunity.professor.name, "Alice Zhang")
        self.assertEqual(
            opportunity.external_key, "scraper:email:azhang@odu.edu"
        )
        self.assertTrue(opportunity.evidence)
        self.assertEqual(stats["ingest"]["openings"], 1)
        run.refresh_from_db()
        self.assertEqual(run.pages_processed, 12)
        self.assertEqual(run.professors_found, 1)
        self.assertEqual(run.laboratories_found, 1)
        self.assertEqual(run.openings_found, 1)

    def test_reingest_updates_without_duplicates(self):
        run1 = self.new_run()
        path = self.write(make_result())
        ingest_result(run1, path)
        run2 = self.new_run()
        ingest_result(run2, path)
        self.assertEqual(Professor.objects.count(), 1)
        self.assertEqual(Laboratory.objects.count(), 1)
        self.assertEqual(ResearchOpportunity.objects.count(), 1)
        run2.refresh_from_db()
        self.assertEqual(run2.professors_found, 1)

    def test_active_opening_is_not_downgraded_when_evidence_disappears(self):
        run1 = self.new_run()
        ingest_result(run1, self.write(make_result(category=1, evidence=True)))
        run2 = self.new_run()
        ingest_result(
            run2,
            self.write(
                make_result(category=4, evidence=False, lab_name="Vision Lab"),
                name="second.json",
            ),
        )
        opportunity = ResearchOpportunity.objects.get()
        self.assertEqual(opportunity.status, ResearchOpportunity.Status.ACTIVE)
        self.assertTrue(
            ReviewQueue.objects.filter(
                reason=ReviewQueue.Reason.STATUS_UNCERTAIN,
                status=ReviewQueue.Status.PENDING,
            ).exists()
        )
        self.assertEqual(Professor.objects.count(), 1)
        self.assertEqual(ResearchOpportunity.objects.count(), 1)

    def test_missing_professor_in_later_crawl_is_not_deleted(self):
        run1 = self.new_run()
        ingest_result(run1, self.write(make_result()))
        run2 = self.new_run()
        ingest_result(run2, self.write(make_result(professors=[]), name="empty.json"))
        self.assertEqual(Professor.objects.count(), 1)
        self.assertEqual(ResearchOpportunity.objects.count(), 1)
        run2.refresh_from_db()
        self.assertEqual(run2.professors_found, 0)

    def test_category_four_without_research_needs_review(self):
        run = self.new_run()
        payload = make_result(category=4, evidence=False, lab_name="")
        payload["professors"][0]["research"]["summary"] = ""
        payload["professors"][0]["research"]["interests"] = []
        payload["professors"][0]["research"]["technologies"] = []
        ingest_result(run, self.write(payload))
        opportunity = ResearchOpportunity.objects.get()
        self.assertEqual(opportunity.status, ResearchOpportunity.Status.NEEDS_REVIEW)

    def test_implausible_lab_names_are_ignored(self):
        run = self.new_run()
        payload = make_result(lab_name="others about me and my research group")
        ingest_result(run, self.write(payload))
        self.assertEqual(Laboratory.objects.count(), 0)

    def test_research_links_are_classified_deduped_and_deactivated(self):
        payload = make_result()
        payload["professors"][0]["research_links"] = [
            {
                "url": "https://ntyet.github.io/",
                "anchor_text": "https://ntyet.github.io/",
                "heading": "Research",
            },
            {
                "url": "https://sites.google.com/view/sinjini/home",
                "anchor_text": "https://sites.google.com/view/sinjini/home",
                "heading": "Research",
            },
            {
                "url": "https://gsong-math.github.io/",
                "anchor_text": "Guohui Song - ODU",
                "heading": "Contact",
            },
            {
                "url": "https://github.com/mpokojovy",
                "anchor_text": "GitHub",
                "heading": "Research",
            },
            # Navigation and same-page fragments must not become links.
            {
                "url": "https://www.odu.edu/computer-science/",
                "anchor_text": "Research",
                "heading": "Research",
            },
            {
                "url": "https://www.odu.edu/directory/alice-zhang/#research",
                "anchor_text": "Research",
                "heading": "Research",
            },
        ]
        run = self.new_run()
        stats = ingest_result(run, self.write(payload))
        self.assertEqual(ResearchLink.objects.count(), 4)
        self.assertEqual(stats["ingest"]["research_links_created"], 4)
        self.assertTrue(
            ResearchLink.objects.filter(link_type=ResearchLink.LinkType.PERSONAL_SITE).exists()
        )
        self.assertFalse(
            ResearchLink.objects.filter(normalized_url__endswith="#research").exists()
        )

        run2 = self.new_run()
        ingest_result(run2, self.write(payload, name="second.json"))
        self.assertEqual(ResearchLink.objects.count(), 4)

        # A blank/old payload without link data must not deactivate known links.
        old_payload = make_result()
        old_payload["professors"][0]["research"]["lab_links"] = [
            {"url": "https://example.org/vision-lab/", "label": "Vision Lab"}
        ]
        run3 = self.new_run()
        ingest_result(run3, self.write(old_payload, name="old.json"))
        self.assertEqual(ResearchLink.objects.filter(is_active=True).count(), 5)

    def test_link_health_only_404_and_410_deactivate(self):
        payload = make_result()
        payload["professors"][0]["research_links"] = [
            {"url": "https://example.org/ok", "anchor_text": "Website", "http_status": 200},
            {"url": "https://example.org/forbidden", "anchor_text": "Website", "http_status": 403},
            {"url": "https://example.org/rate", "anchor_text": "Website", "http_status": 429},
            {"url": "https://example.org/down", "anchor_text": "Website", "http_status": 503},
            {"url": "https://example.org/gone", "anchor_text": "Website", "http_status": 404},
            {"url": "https://example.org/gone2", "anchor_text": "Website", "http_status": 410},
        ]
        run = self.new_run()
        ingest_result(run, self.write(payload))
        by_url = {link.url: link for link in ResearchLink.objects.all()}
        for url in ("https://example.org/ok", "https://example.org/forbidden", "https://example.org/rate", "https://example.org/down"):
            self.assertTrue(by_url[url].is_active, url)
        self.assertFalse(by_url["https://example.org/gone"].is_active)
        self.assertFalse(by_url["https://example.org/gone2"].is_active)
        self.assertIn("Unchecked", by_url["https://example.org/forbidden"].health_label)
        self.assertIn("Unchecked", by_url["https://example.org/rate"].health_label)
        self.assertIn("Unchecked", by_url["https://example.org/down"].health_label)

        # An empty explicit link list is not evidence of a dead link.
        changed = make_result()
        changed["professors"][0]["research_links"] = []
        run2 = self.new_run()
        ingest_result(run2, self.write(changed, name="empty-links.json"))
        self.assertEqual(ResearchLink.objects.filter(is_active=True).count(), 4)

    def test_manually_edited_link_survives_reimport(self):
        payload = make_result()
        payload["professors"][0]["research_links"] = [
            {
                "url": "https://github.com/mpokojovy",
                "anchor_text": "GitHub",
                "heading": "Research",
            }
        ]
        run = self.new_run()
        ingest_result(run, self.write(payload))
        link = ResearchLink.objects.get()
        link.anchor_text = "My GitHub profile"
        link.link_type = ResearchLink.LinkType.RESEARCH_PAGE
        link.confidence = ResearchLink.Confidence.MANUAL
        link.is_edited = True
        link.save()

        changed = make_result()
        changed["professors"][0]["research_links"] = []
        run2 = self.new_run()
        ingest_result(run2, self.write(changed, name="changed.json"))
        link.refresh_from_db()
        self.assertEqual(link.anchor_text, "My GitHub profile")
        self.assertEqual(link.link_type, ResearchLink.LinkType.RESEARCH_PAGE)
        self.assertEqual(link.confidence, ResearchLink.Confidence.MANUAL)
        self.assertTrue(link.is_active)

    def test_profile_research_signals_are_ingested(self):
        payload = make_result()
        payload["professors"][0]["research"].update(
            {
                "has_research_section": True,
                "research_section_text": "We study dependable systems.",
                "lab_mention_no_url": "Our laboratory welcomes undergraduates.",
            }
        )
        run = self.new_run()
        ingest_result(run, self.write(payload))
        professor = Professor.objects.get()
        self.assertTrue(professor.has_research_section)
        self.assertEqual(professor.research_section_text, "We study dependable systems.")
        self.assertIn("laboratory", professor.lab_mention_no_url)

    def test_import_result_file_marks_run_completed(self):
        source = ScraperSource.objects.create(
            name="Test source", start_url="https://www.cs.odu.edu/"
        )
        path = self.write(make_result())
        run = import_result_file(path, source=source)
        self.assertEqual(run.status, ScraperRun.Status.COMPLETED)
        self.assertEqual(run.trigger, ScraperRun.Trigger.IMPORT)
        self.assertEqual(run.professors_found, 1)
        self.assertEqual(run.crawl_status, ScraperRun.CrawlStatus.COMPLETED)
        self.assertEqual(run.import_status, ScraperRun.ImportStatus.COMPLETED)
        self.assertEqual(run.professors_imported, 1)
        self.assertEqual(run.professors_created, 1)
        self.assertEqual(run.professors_updated, 0)
        self.assertEqual(run.professors_skipped, 0)
        self.assertEqual(ResearchOpportunity.objects.count(), 1)
        source.refresh_from_db()
        self.assertIsNotNone(source.last_success_at)
        self.assertEqual(source.last_error, "")

    def test_import_records_skipped_and_updated_counts(self):
        source = ScraperSource.objects.create(
            name="Test source", start_url="https://www.cs.odu.edu/"
        )
        payload = make_result()
        payload["professors"].append(
            {
                "name": "Sam Lecturer",
                "title": "Lecturer",
                "department": "Computer Science",
                "profile_url": "https://www.odu.edu/directory/sam-lecturer/",
            }
        )
        path = self.write(payload)
        run = import_result_file(path, source=source)
        self.assertEqual(run.professors_found, 2)
        self.assertEqual(run.professors_imported, 1)
        self.assertEqual(run.professors_skipped, 1)

        self.assertEqual(
            run.stats["ingest"]["skip_reasons"]["ineligible_title"], 1
        )
        second = import_result_file(path, source=source)
        self.assertEqual(second.professors_imported, 1)
        self.assertEqual(second.professors_created, 0)
        self.assertEqual(second.professors_updated, 1)
        self.assertEqual(Professor.objects.count(), 1)

    def test_edited_professor_field_is_not_overwritten_by_import(self):
        source = ScraperSource.objects.create(
            name="Test source", start_url="https://www.cs.odu.edu/"
        )
        payload = make_result()
        path = self.write(payload)
        import_result_file(path, source=source)
        professor = Professor.objects.get()
        professor.research_summary = "Professor-written summary."
        professor.edited_fields = ["research_summary"]
        professor.save(update_fields=["research_summary", "edited_fields"])

        changed = make_result()
        changed["professors"][0]["research"]["summary"] = "New scraped summary."
        import_result_file(self.write(changed, name="changed.json"), source=source)

        professor.refresh_from_db()
        self.assertEqual(professor.research_summary, "Professor-written summary.")
        self.assertEqual(
            professor.pending_updates[0]["scraped"], "New scraped summary."
        )
