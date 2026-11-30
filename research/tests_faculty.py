"""Tests for the professor workspace, eligibility filtering and deadlines."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import Notification, User
from applications.models import ApplicantRanking, Application
from research.eligibility import AMBIGUOUS, ELIGIBLE, INELIGIBLE, classify_title
from research.models import (
    Department,
    Professor,
    ResearchOpportunity,
    ReviewQueue,
    expire_due_opportunities,
)
from scraping.ingest import ingest_result
from scraping.models import ScraperRun, ScraperSource
from scraping.sources import unique_sources


def make_scan(professors: list[dict]) -> dict:
    return {
        "schema_version": "1",
        "scan": {
            "id": "scan_faculty",
            "url": "https://www.odu.edu/computer-science/directory",
            "stats": {"pages_visited": 5},
            "ai": {"status": "ok"},
        },
        "professors": professors,
        "crawl": {"manual_review": []},
    }


def professor_payload(**overrides) -> dict:
    payload = {
        "name": "Ada Lovelace",
        "title": "Associate Professor",
        "email": "ada@odu.edu",
        "profile_url": "https://www.odu.edu/computer-science/ada-lovelace",
        "department": "Computer Science",
        "research": {
            "summary": "Systems research on dependable computing.",
            "interests": ["operating systems", "distributed systems"],
            "lab_name": "Dependable Systems Lab",
        },
        "opportunity": {
            "category": 1,
            "category_label": "Publicly documented opening",
            "confidence": 82,
            "evidence": [
                {
                    "quote": "We welcome undergraduate researchers each semester.",
                    "url": "https://www.odu.edu/computer-science/ada-lovelace",
                }
            ],
        },
        "analysis": {"status": "ok"},
        "sources": ["https://www.odu.edu/computer-science/directory"],
    }
    payload.update(overrides)
    return payload


class EligibilityTests(TestCase):
    def test_eligible_ranks(self):
        for title in (
            "Assistant Professor",
            "Associate Professor",
            "Professor",
            "Research Assistant Professor",
            "Research Associate Professor",
            "Research Professor",
            "Teaching Professor",
            "Associate Teaching Professor",
            "Teaching Associate Professor",
        ):
            verdict = classify_title(title)
            self.assertEqual(verdict.kind, ELIGIBLE, title)
            self.assertTrue(verdict.rank)
        self.assertEqual(
            classify_title("Teaching Associate Professor").rank,
            "Teaching Associate Professor",
        )

    def test_ineligible_ranks(self):
        for title in (
            "Adjunct Lecturer",
            "Master Lecturer",
            "Lecturer",
            "Instructor",
            "Graduate Assistant",
            "Library Specialist",
            "Administrative Assistant",
        ):
            self.assertEqual(classify_title(title).kind, INELIGIBLE, title)

    def test_ambiguous_ranks(self):
        for title in (
            "",
            None,
            "Faculty",
            "Department Chair",
            "Director of Research",
            "Associate Dean",
            "Assistant Vice President",
            "Professor of Practice",
            "Clinical Professor",
            "Visiting Assistant Professor",
            "Research Scientist",
        ):
            self.assertEqual(classify_title(title).kind, AMBIGUOUS, title)

    def test_leading_prof_abbreviation_is_a_professor_rank(self):
        verdict = classify_title("Prof, Chief Scientist, Dep Dir & Eminent Scholar")
        self.assertEqual(verdict.kind, ELIGIBLE)
        self.assertEqual(verdict.rank, "Professor")
        self.assertEqual(classify_title("Prof., Research Scientist").kind, ELIGIBLE)

    def test_faculty_rank_with_admin_role_is_eligible_and_admin_is_stored(self):
        cases = {
            "Prof, Associate Dean": ("Professor", "Associate Dean"),
            "Professor and Chair": ("Professor", "Chair"),
            "Associate Professor, Director of Undergraduate Studies": (
                "Associate Professor",
                "Director of Undergraduate Studies",
            ),
            "Research Professor & Graduate Director": ("Research Professor", "Graduate Director"),
        }
        for title, (rank, admin) in cases.items():
            verdict = classify_title(title)
            self.assertEqual(verdict.kind, ELIGIBLE, title)
            self.assertEqual(verdict.rank, rank, title)
            self.assertEqual(verdict.admin_title, admin, title)
        self.assertEqual(
            classify_title("Professor & Richard F. Barry Endowed Chair").admin_title, ""
        )
        self.assertEqual(classify_title("Assistant Vice President").kind, AMBIGUOUS)


class IngestFacultyFilterTests(TestCase):
    def setUp(self):
        self.source = ScraperSource.objects.create(
            name="ODU Computer Science",
            start_url="https://www.odu.edu/computer-science/directory",
        )
        self.run = ScraperRun.objects.create(source=self.source)

    def ingest(self, professors):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "research_results.json"
            path.write_text(json.dumps(make_scan(professors)), encoding="utf-8")
            return ingest_result(self.run, path)

    def test_title_in_department_field_falls_back_to_crawled_directory(self):
        self.ingest([professor_payload(department="Assistant Professor")])
        professor = Professor.objects.get()
        self.assertEqual(professor.department.name, "Computer Science")
        self.assertFalse(Department.objects.filter(name="Assistant Professor").exists())

    def test_administrative_office_is_never_a_department(self):
        self.ingest([professor_payload(department="Academic Affairs")])
        professor = Professor.objects.get()
        self.assertEqual(professor.department.name, "Computer Science")
        self.assertFalse(Department.objects.filter(name="Academic Affairs").exists())

    def test_lecturer_is_excluded(self):
        stats = self.ingest([professor_payload(title="Adjunct Lecturer")])
        self.assertEqual(Professor.objects.count(), 0)
        self.assertEqual(stats["ingest"]["professors_excluded"], 1)
        self.assertFalse(
            ReviewQueue.objects.filter(reason=ReviewQueue.Reason.TITLE_UNCERTAIN).exists()
        )

    def test_missing_title_goes_to_review_queue(self):
        stats = self.ingest([professor_payload(title="")])
        self.assertEqual(Professor.objects.count(), 0)
        self.assertEqual(stats["ingest"]["professors_excluded"], 1)
        self.assertTrue(
            ReviewQueue.objects.filter(reason=ReviewQueue.Reason.TITLE_UNCERTAIN).exists()
        )

    def test_administrative_role_is_stored_without_losing_rank(self):
        self.ingest([professor_payload(title="Associate Professor & Chair")])
        professor = Professor.objects.get()
        self.assertEqual(professor.rank, "Associate Professor")
        self.assertEqual(professor.admin_title, "Chair")

    def test_eligible_professor_gets_scraped_opportunity_published(self):
        self.ingest([professor_payload()])
        professor = Professor.objects.get()
        self.assertEqual(professor.rank, "Associate Professor")
        # The college comes from the official directory catalog, never from the
        # crawled page text.
        self.assertEqual(professor.department.college, "College of Sciences")
        opportunity = professor.opportunities.get()
        self.assertEqual(
            opportunity.publication_state,
            ResearchOpportunity.PublicationState.PUBLISHED,
        )
        self.assertTrue(opportunity.can_apply)

    def test_professor_edits_are_not_overwritten_and_update_is_offered(self):
        self.ingest([professor_payload()])
        professor = Professor.objects.get()
        professor.research_summary = "My own wording."
        professor.edited_fields = ["research_summary"]
        professor.save()

        changed = professor_payload()
        changed["research"] = {
            "summary": "Scraper found a newer summary.",
            "interests": ["operating systems"],
        }
        self.ingest([changed])

        professor.refresh_from_db()
        self.assertEqual(professor.research_summary, "My own wording.")
        self.assertEqual(professor.pending_updates[0]["field"], "research_summary")
        self.assertIn("newer summary", professor.pending_updates[0]["scraped"])

    def test_professor_edited_opportunity_fields_are_preserved(self):
        self.ingest([professor_payload()])
        opportunity = ResearchOpportunity.objects.get()
        opportunity.requirements = "Python and Linux"
        opportunity.professor_edited_fields = ["requirements"]
        opportunity.save()

        changed = professor_payload()
        changed["research"]["technologies"] = ["Java"]
        self.ingest([changed])

        opportunity.refresh_from_db()
        self.assertEqual(opportunity.requirements, "Python and Linux")


class SourceCatalogTests(TestCase):
    def test_sync_creates_official_sources_once(self):
        call_command("sync_scraper_sources", verbosity=0)
        count = ScraperSource.objects.count()
        self.assertEqual(count, len(unique_sources()))
        self.assertEqual(count, 41)
        self.assertEqual(
            set(ScraperSource.objects.values_list("department__college", flat=True)),
            {
                "Batten College of Engineering and Technology",
                "College of Arts and Letters",
                "College of Sciences",
                "Darden College of Education and Professional Studies",
                "Interdisciplinary Schools",
                "Strome College of Business",
                "University Libraries",
            },
        )
        self.assertEqual(
            ScraperSource.objects.filter(start_url__contains="odu.edu").count(), 41
        )
        call_command("sync_scraper_sources", verbosity=0)
        self.assertEqual(ScraperSource.objects.count(), count)
        department = Department.objects.get(name="Computer Science")
        self.assertEqual(department.college, "College of Sciences")
        center = Department.objects.get(name="Center for Bioelectronics")
        self.assertEqual(
            center.college, "Batten College of Engineering and Technology"
        )
        self.assertTrue(
            ScraperSource.objects.filter(
                start_url="https://guides.lib.odu.edu/bmsl/staff"
            ).exists()
        )
        for url in (
            "https://www.odu.edu/biological-sciences/directory",
            "https://www.odu.edu/center-bioelectronics",
            "https://guides.lib.odu.edu/bmsl/staff",
            "https://www.odu.edu/library/directory",
        ):
            self.assertTrue(ScraperSource.objects.filter(start_url=url).exists(), url)


class FacultyWorkspaceTests(TestCase):
    def setUp(self):
        self.department = Department.objects.create(
            name="Computer Science", code="CS", college="College of Sciences"
        )
        self.faculty = User.objects.create_user(
            username="prof",
            password="pass12345",
            email="ada@odu.edu",
            first_name="Ada",
            last_name="Lovelace",
            role=User.Roles.FACULTY,
        )
        self.student = User.objects.create_user(
            username="student",
            password="pass12345",
            email="sam@odu.edu",
            role=User.Roles.STUDENT,
        )
        self.professor = Professor.objects.create(
            identity_key="email:ada@odu.edu",
            name="Ada Lovelace",
            email="ada@odu.edu",
            title="Associate Professor",
            rank="Associate Professor",
            department=self.department,
            research_interests="operating systems",
        )
        self.opportunity = ResearchOpportunity.objects.create(
            professor=self.professor,
            department=self.department,
            origin=ResearchOpportunity.Origin.SCRAPER,
            title="Undergraduate systems researcher",
            description="Work with our dependable systems group on kernel tracing.",
            requirements="Python, Linux",
            status=ResearchOpportunity.Status.ACTIVE,
            publication_state=ResearchOpportunity.PublicationState.PUBLISHED,
        )

    def test_dashboard_links_scraped_profile_by_email(self):
        self.client.force_login(self.faculty)
        response = self.client.get(reverse("faculty_dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Ada Lovelace")
        self.professor.refresh_from_db()
        self.assertEqual(self.professor.faculty_user_id, self.faculty.pk)

    def test_scraped_opportunity_is_editable_and_visible_to_students(self):
        self.client.force_login(self.faculty)
        response = self.client.get(reverse("faculty_opportunities"))
        self.assertContains(response, "Undergraduate systems researcher")

        self.client.post(
            reverse("faculty_opportunity_edit", args=[self.opportunity.pk]),
            {
                "title": "Undergraduate systems researcher",
                "description": "Work with our dependable systems group on kernel tracing.",
                "requirements": "Python, Linux, eBPF",
                "status": ResearchOpportunity.Status.ACTIVE,
                "positions_available": "2",
                "compensation": ResearchOpportunity.Compensation.PAID,
                "weekly_hours": "8 hours",
                "resume_required": "on",
                "custom_questions_text": "What interests you about systems?\nWhat is your availability?",
                "deadline": (timezone.localdate() + timezone.timedelta(days=20)).isoformat(),
                "action": "publish",
            },
        )
        self.opportunity.refresh_from_db()
        self.assertEqual(self.opportunity.requirements, "Python, Linux, eBPF")
        self.assertEqual(self.opportunity.positions_available, 2)
        self.assertEqual(len(self.opportunity.custom_questions), 2)
        self.assertIn("requirements", self.opportunity.professor_edited_fields)

        self.client.force_login(self.student)
        response = self.client.get(reverse("opportunity_detail", args=[self.opportunity.pk]))
        self.assertContains(response, "Python, Linux, eBPF")
        self.assertContains(response, "What interests you about systems?")

    def test_close_and_repost(self):
        self.professor.faculty_user = self.faculty
        self.professor.save(update_fields=["faculty_user"])
        self.client.force_login(self.faculty)
        self.client.post(reverse("faculty_opportunity_close", args=[self.opportunity.pk]))
        self.opportunity.refresh_from_db()
        self.assertEqual(
            self.opportunity.publication_state,
            ResearchOpportunity.PublicationState.CLOSED,
        )
        self.client.post(reverse("faculty_opportunity_reopen", args=[self.opportunity.pk]))
        self.opportunity.refresh_from_db()
        self.assertEqual(
            self.opportunity.publication_state,
            ResearchOpportunity.PublicationState.PUBLISHED,
        )

    def test_deadline_expires_listing_without_deleting(self):
        self.opportunity.deadline = timezone.localdate() - timezone.timedelta(days=1)
        self.opportunity.save()
        expire_due_opportunities()
        self.opportunity.refresh_from_db()
        self.assertEqual(
            self.opportunity.publication_state,
            ResearchOpportunity.PublicationState.EXPIRED,
        )
        self.client.force_login(self.student)
        response = self.client.get(reverse("explore"))
        self.assertNotContains(response, "Undergraduate systems researcher")

    def test_faculty_cannot_manage_another_professors_listing(self):
        other = User.objects.create_user(
            username="other",
            password="pass12345",
            email="other@odu.edu",
            role=User.Roles.FACULTY,
        )
        self.client.force_login(other)
        response = self.client.get(
            reverse("faculty_opportunity_edit", args=[self.opportunity.pk])
        )
        self.assertEqual(response.status_code, 404)


class ApplicantRankingTests(TestCase):
    def setUp(self):
        department = Department.objects.create(name="Computer Science")
        self.professor = Professor.objects.create(
            identity_key="email:ada@odu.edu",
            name="Ada Lovelace",
            email="ada@odu.edu",
            department=department,
            title="Associate Professor",
        )
        self.faculty = User.objects.create_user(
            username="prof",
            password="pass12345",
            email="ada@odu.edu",
            role=User.Roles.FACULTY,
        )
        self.professor.faculty_user = self.faculty
        self.professor.save()
        self.opportunity = ResearchOpportunity.objects.create(
            professor=self.professor,
            department=department,
            title="Systems research assistant",
            description="Kernel and distributed systems work for undergraduates.",
            requirements="Python, Linux, C",
            status=ResearchOpportunity.Status.ACTIVE,
            publication_state=ResearchOpportunity.PublicationState.PUBLISHED,
        )
        self.students = []
        for index in range(2):
            student = User.objects.create_user(
                username=f"student{index}",
                password="pass12345",
                email=f"s{index}@odu.edu",
                role=User.Roles.STUDENT,
            )
            student.student_profile.major = "Computer Science"
            student.student_profile.skills = "Python, Linux" if index == 0 else "Writing"
            student.student_profile.save()
            self.students.append(student)
            Application.objects.create(
                student=student,
                opportunity=self.opportunity,
                professor=self.professor,
                message="I would like to join the lab.",
            )

    def test_ranking_off_shows_all_applicants_without_scoring(self):
        self.client.force_login(self.faculty)
        response = self.client.get(
            reverse("faculty_opportunity_applicants", args=[self.opportunity.pk])
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(ApplicantRanking.objects.count(), 0)
        self.assertContains(response, "Turn ranking on")

    def test_ranking_on_produces_explanations_without_changing_status(self):
        self.client.force_login(self.faculty)
        self.client.post(
            reverse("faculty_ai_ranking_toggle", args=[self.opportunity.pk])
        )
        self.professor.refresh_from_db()
        self.assertTrue(self.professor.ai_ranking_enabled)
        self.assertEqual(ApplicantRanking.objects.count(), 2)
        self.assertTrue(
            ApplicantRanking.objects.filter(method__in=["ai", "keyword"]).exists()
        )
        self.assertFalse(
            Application.objects.exclude(status=Application.Status.SUBMITTED).exists()
        )
        response = self.client.get(
            reverse("faculty_opportunity_applicants", args=[self.opportunity.pk])
        )
        self.assertContains(response, "AI Applicant Ranking")

    def test_ranking_is_opportunity_specific(self):
        other_opportunity = ResearchOpportunity.objects.create(
            professor=self.professor,
            title="Science communication assistant",
            description="Write about research for the public.",
            requirements="Writing",
            status=ResearchOpportunity.Status.ACTIVE,
        )
        self.client.force_login(self.faculty)
        self.client.post(
            reverse("faculty_ai_ranking_toggle", args=[self.opportunity.pk])
        )
        self.assertFalse(
            ApplicantRanking.objects.filter(
                application__opportunity=other_opportunity
            ).exists()
        )

    def test_accepting_sends_internal_notification(self):
        application = Application.objects.first()
        self.client.force_login(self.faculty)
        self.client.post(
            reverse("faculty_application_status", args=[application.pk]),
            {"status": Application.Status.ACCEPTED, "faculty_note": "Great fit."},
        )
        application.refresh_from_db()
        self.assertEqual(application.status, Application.Status.ACCEPTED)
        self.assertTrue(
            Notification.objects.filter(
                user=application.student,
                kind=Notification.Kind.APPLICATION_STATUS,
            ).exists()
        )
        self.client.force_login(application.student)
        response = self.client.get(reverse("notifications"))
        self.assertContains(response, "Application update")
