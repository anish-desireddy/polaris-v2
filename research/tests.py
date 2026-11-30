from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import StudentProfile, User
from research.matching import recommend_for_student
from research.models import (
    Department,
    Laboratory,
    Professor,
    ResearchOpportunity,
)


class ExploreAndMatchingTests(TestCase):
    def setUp(self):
        self.cs = Department.objects.create(name="Computer Science", code="CS")
        self.bio = Department.objects.create(name="Biological Sciences", code="BIOL")
        self.student = User.objects.create_user(
            username="s1",
            email="s1@odu.edu",
            password="TestPass!234",
            role=User.Roles.STUDENT,
            first_name="Sam",
            last_name="Rivera",
        )
        self.profile = StudentProfile.objects.get(user=self.student)
        self.profile.major = "Computer Science"
        self.profile.academic_year = StudentProfile.AcademicYear.JUNIOR
        self.profile.department = self.cs
        self.profile.research_interests = "machine learning, computer vision"
        self.profile.skills = "Python, PyTorch"
        self.profile.save()

        self.ml_prof = Professor.objects.create(
            identity_key="test:ml",
            name="Alice Zhang",
            email="azhang@odu.edu",
            title="Assistant Professor",
            rank="Assistant Professor",
            department=self.cs,
            research_interests="machine learning, computer vision",
            research_summary="Computer vision and applied deep learning.",
            lab_name="Vision Learning Lab",
        )
        self.ml_lab = Laboratory.objects.create(
            identity_key="test:vision-lab",
            name="Vision Learning Lab",
            department=self.cs,
            professor=self.ml_prof,
        )
        self.ml_opportunity = ResearchOpportunity.objects.create(
            external_key="test:ml-opp",
            professor=self.ml_prof,
            laboratory=self.ml_lab,
            department=self.cs,
            status=ResearchOpportunity.Status.POTENTIAL,
            source_url="https://www.odu.edu/example/zhang",
            last_verified=timezone.now(),
        )

        self.poetry_prof = Professor.objects.create(
            identity_key="test:poetry",
            name="Bob Lee",
            email="blee@odu.edu",
            title="Professor",
            rank="Professor",
            department=self.bio,
            research_interests="poetry, creative writing",
            research_summary="Contemporary poetry and literary criticism.",
            lab_name="Poetry Studio",
        )
        self.poetry_opportunity = ResearchOpportunity.objects.create(
            external_key="test:poetry-opp",
            professor=self.poetry_prof,
            department=self.bio,
            status=ResearchOpportunity.Status.ACTIVE,
            title="Undergraduate Poetry Assistant",
            source_url="https://www.odu.edu/example/lee",
            last_verified=timezone.now(),
        )

    def test_search_by_professor_name(self):
        self.client.force_login(self.student)
        response = self.client.get(reverse("explore"), {"q": "Zhang"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Alice Zhang")
        self.assertNotContains(response, "Bob Lee")

    def test_search_matches_research_topic_and_lab(self):
        self.client.force_login(self.student)
        response = self.client.get(reverse("explore"), {"q": "computer vision"})
        self.assertContains(response, "Vision Learning Lab")
        self.assertNotContains(response, "Poetry Studio")

    def test_department_and_status_filters_combine(self):
        self.client.force_login(self.student)
        response = self.client.get(
            reverse("explore"),
            {"department": self.cs.pk, "status": "potential"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Alice Zhang")
        self.assertNotContains(response, "Bob Lee")

    def test_active_filter_excludes_potential(self):
        self.client.force_login(self.student)
        response = self.client.get(reverse("explore"), {"status": "active"})
        self.assertContains(response, "Bob Lee")
        self.assertNotContains(response, "Alice Zhang")

    def test_interest_filter(self):
        self.client.force_login(self.student)
        response = self.client.get(reverse("explore"), {"interest": "poetry"})
        self.assertContains(response, "Bob Lee")
        self.assertNotContains(response, "Alice Zhang")

    def test_explore_partial_returns_only_results(self):
        self.client.force_login(self.student)
        response = self.client.get(reverse("explore_results"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Vision Learning Lab")
        self.assertNotContains(response, "<header")

    def test_opportunity_detail_shows_source_and_status(self):
        self.client.force_login(self.student)
        response = self.client.get(
            reverse("opportunity_detail", args=[self.ml_opportunity.pk])
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Potential opportunity")
        self.assertContains(response, "https://www.odu.edu/example/zhang")

    @override_settings(AI_MATCHING_ENABLED=False)
    def test_dashboard_renders_and_uses_relevance_not_availability(self):
        self.client.force_login(self.student)
        response = self.client.get(reverse("student_dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Recommended for you")
        # The relevant but non-open lab must outrank the irrelevant open posting.
        content = response.content.decode()
        self.assertLess(content.index("Alice Zhang"), content.index("Bob Lee"))

    @override_settings(AI_MATCHING_ENABLED=False)
    def test_recommendation_shape_and_separate_availability(self):
        payload = recommend_for_student(self.profile, limit=5)
        results = payload["results"]
        self.assertGreaterEqual(len(results), 2)
        self.assertEqual(results[0]["professor"].pk, self.ml_prof.pk)
        self.assertFalse(results[0]["is_active"])
        self.assertIn("status_label", results[0])
        self.assertTrue(any(reason for reason in results[0]["reasons"]))
        self.assertFalse(payload["ai_used"])
