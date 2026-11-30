"""The Explore page must reflect real, eligible scraped records."""

from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from research.models import Department, Professor, ResearchLink, ResearchOpportunity


class ExploreDirectoryTests(TestCase):
    def setUp(self):
        self.student = User.objects.create_user(
            username="explore-student",
            email="explore@odu.edu",
            password="TestPass!234",
            role=User.Roles.STUDENT,
            first_name="Sam",
            last_name="Rivera",
        )
        self.cs = Department.objects.create(
            name="Computer Science", code="CS", college="College of Sciences"
        )
        self.math = Department.objects.create(
            name="Mathematics and Statistics", code="MATH", college="College of Sciences"
        )
        self.english = Department.objects.create(
            name="English", code="ENGL", college="College of Arts and Letters"
        )
        self.empty = Department.objects.create(
            name="Physics", code="PHYS", college="College of Sciences"
        )
        self.title_dept = Department.objects.create(name="Assistant Professor")

        self.alpha = Professor.objects.create(
            identity_key="explore:alpha",
            name="Alice Zhang",
            email="azhang@odu.edu",
            title="Associate Professor",
            rank="Associate Professor",
            department=self.cs,
            research_interests="machine learning, robotics",
            research_areas="computer vision",
            research_summary="Robotics and applied machine learning.",
            summary_is_ai=True,
            lab_name="Vision Learning Lab",
            profile_url="https://www.odu.edu/directory/alice-zhang/",
            last_verified=timezone.now(),
        )
        self.alpha_opportunity = ResearchOpportunity.objects.create(
            external_key="explore:alpha-opp",
            professor=self.alpha,
            department=self.cs,
            status=ResearchOpportunity.Status.ACTIVE,
            title="Undergraduate Robotics Assistant",
            description="Assist with robotics experiments in the lab.",
            requirements="Python, ROS",
            deadline=timezone.localdate() + timedelta(days=20),
            source_url="https://www.odu.edu/directory/alice-zhang/",
            last_verified=timezone.now(),
        )

        self.beta = Professor.objects.create(
            identity_key="explore:beta",
            name="Ben Okafor",
            email="bokafor@odu.edu",
            title="Assistant Professor",
            rank="Assistant Professor",
            department=self.math,
            research_interests="numerical analysis",
            research_summary="Numerical methods for differential equations.",
            profile_url="https://www.odu.edu/directory/ben-okafor/",
            last_verified=timezone.now(),
        )

        self.gamma = Professor.objects.create(
            identity_key="explore:gamma",
            name="Carla Mendes",
            email="cmendes@odu.edu",
            title="Professor",
            rank="Professor",
            department=self.english,
            research_interests="poetry",
            last_verified=timezone.now(),
        )

        self.lecturer = Professor.objects.create(
            identity_key="explore:lecturer",
            name="Dana Lecturer",
            email="dlecturer@odu.edu",
            title="Senior Lecturer",
            rank="",
            department=self.cs,
            research_summary="Teaching-focused record that must stay out of Explore.",
        )
        self.mislabeled = Professor.objects.create(
            identity_key="explore:mislabeled",
            name="Eli Misfiled",
            title="Assistant Professor",
            rank="Assistant Professor",
            department=self.title_dept,
        )

        self.client.force_login(self.student)

    def context_departments(self):
        response = self.client.get(reverse("explore"))
        return response, {department.name for department in response.context["departments"]}

    def test_departments_are_generated_from_eligible_faculty(self):
        response, names = self.context_departments()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(names, {"Computer Science", "Mathematics and Statistics", "English"})
        self.assertNotIn("Physics", names)
        self.assertNotIn("Assistant Professor", names)

    def test_department_counts_match_eligible_faculty(self):
        response = self.client.get(reverse("explore"))
        counts = {
            department.name: department.faculty_count
            for department in response.context["departments"]
        }
        self.assertEqual(counts["Computer Science"], 1)
        self.assertEqual(counts["Mathematics and Statistics"], 1)
        self.assertEqual(counts["English"], 1)

    def test_department_with_one_emeritus_professor_still_appears(self):
        Professor.objects.create(
            identity_key="explore:cs-emeritus",
            name="Evelyn Emerita",
            title="Professor Emerita",
            rank="Professor",
            is_emeritus=True,
            department=self.cs,
        )
        response = self.client.get(reverse("explore"))
        counts = {
            department.name: department.faculty_count
            for department in response.context["departments"]
        }
        self.assertEqual(counts["Computer Science"], 1)
        science_group = next(
            group
            for group in response.context["college_groups"]
            if group["college"] == "College of Sciences"
        )
        self.assertEqual(science_group["count"], 2)
        filtered = self.client.get(
            reverse("explore"), {"college": "College of Sciences"}
        )
        self.assertEqual(filtered.context["result_count"], science_group["count"])

    def test_default_order_is_tiered_by_active_research_link(self):
        ResearchLink.objects.create(
            professor=self.alpha,
            url="https://example.org/vision-lab",
            normalized_url="https://example.org/vision-lab",
            link_type=ResearchLink.LinkType.LAB,
            is_active=True,
        )
        ResearchLink.objects.create(
            professor=self.gamma,
            url="https://example.org/carla",
            normalized_url="https://example.org/carla",
            link_type=ResearchLink.LinkType.PERSONAL_SITE,
            is_active=True,
        )
        response = self.client.get(reverse("explore"))
        html = response.content.decode()
        self.assertLess(html.index("Alice Zhang"), html.index("Carla Mendes"))
        self.assertLess(html.index("Carla Mendes"), html.index("Ben Okafor"))
        self.assertContains(response, "Ben Okafor")

    def test_card_labels_lab_and_other_research_links(self):
        ResearchLink.objects.create(
            professor=self.alpha,
            url="https://example.org/vision-lab",
            normalized_url="https://example.org/vision-lab",
            link_type=ResearchLink.LinkType.LAB,
            is_active=True,
        )
        ResearchLink.objects.create(
            professor=self.gamma,
            url="https://example.org/carla",
            normalized_url="https://example.org/carla",
            link_type=ResearchLink.LinkType.RESEARCH_PAGE,
            is_active=True,
        )
        response = self.client.get(reverse("explore"))
        self.assertContains(response, "Lab website ↗")
        self.assertContains(response, "Website ↗")
        self.assertNotContains(response, "Lab site ↗")
        self.assertNotContains(response, "Personal site ↗")

    def test_inactive_research_link_is_not_shown(self):
        ResearchLink.objects.create(
            professor=self.beta,
            url="https://example.org/dead",
            normalized_url="https://example.org/dead",
            link_type=ResearchLink.LinkType.LAB,
            is_active=False,
        )
        response = self.client.get(reverse("explore"), {"q": "Ben"})
        self.assertNotContains(response, "Lab website ↗")
        self.assertNotContains(response, "Website ↗")

    def test_legacy_website_is_used_only_without_any_research_link(self):
        self.beta.lab_website = "https://example.org/ben-lab"
        self.beta.save(update_fields=["lab_website"])
        response = self.client.get(reverse("explore"), {"q": "Ben"})
        self.assertContains(response, "Lab website ↗")
        ResearchLink.objects.create(
            professor=self.beta,
            url="https://example.org/dead",
            normalized_url="https://example.org/dead",
            link_type=ResearchLink.LinkType.PERSONAL_SITE,
            is_active=False,
        )
        response = self.client.get(reverse("explore"), {"q": "Ben"})
        self.assertNotContains(response, "Lab website ↗")
        self.assertNotContains(response, "Website ↗")

    def test_open_position_badge_is_only_for_active_opportunities(self):
        ResearchOpportunity.objects.create(
            external_key="explore:beta-potential",
            professor=self.beta,
            department=self.math,
            status=ResearchOpportunity.Status.POTENTIAL,
            title="Possible summer project",
        )
        response = self.client.get(reverse("explore"), {"q": "Ben"})
        self.assertNotContains(response, "Open position")
        self.assertContains(response, "Potential opportunity")
        active = self.client.get(reverse("explore"), {"q": "Alice"})
        self.assertContains(active, "Open position")

    def test_faculty_without_an_opportunity_is_listed_as_a_profile(self):
        response = self.client.get(reverse("explore"))
        self.assertContains(response, "Ben Okafor")
        self.assertContains(response, "Research profile")
        self.assertContains(response, "No confirmed undergraduate opening is documented")

    def test_needs_review_placeholder_is_not_a_public_opening(self):
        ResearchOpportunity.objects.create(
            external_key="explore:beta-review",
            professor=self.beta,
            department=self.math,
            status=ResearchOpportunity.Status.NEEDS_REVIEW,
            publication_state=ResearchOpportunity.PublicationState.PUBLISHED,
        )
        response = self.client.get(reverse("explore"), {"q": "Ben"})
        self.assertContains(response, "Research profile")
        self.assertNotContains(response, "View details")
        beta = next(
            item for item in response.context["results"] if item.pk == self.beta.pk
        )
        self.assertIsNone(beta.primary_opportunity)
        detail = self.client.get(reverse("professor_detail", args=[self.beta.pk]))
        self.assertNotContains(detail, "Needs review")
        self.assertContains(detail, "No confirmed undergraduate opening is documented")

    def test_ineligible_faculty_are_hidden(self):
        Professor.objects.create(
            identity_key="explore:emeritus",
            name="Evelyn Emerita",
            title="Professor Emerita",
            rank="Professor",
            is_emeritus=True,
            department=self.cs,
        )
        response = self.client.get(reverse("explore"))
        self.assertNotContains(response, "Dana Lecturer")
        self.assertNotContains(response, "Evelyn Emerita")
        shown = self.client.get(reverse("explore"), {"emeritus": "1"})
        self.assertContains(shown, "Evelyn Emerita")
        self.assertContains(shown, "Emeritus")

    def test_department_filter_isolates_records(self):
        response = self.client.get(reverse("explore"), {"department": self.math.pk})
        self.assertContains(response, "Ben Okafor")
        self.assertNotContains(response, "Alice Zhang")
        self.assertNotContains(response, "Carla Mendes")

    def test_college_filter_combines_with_search(self):
        response = self.client.get(
            reverse("explore"),
            {"college": "College of Arts and Letters", "q": "poetry"},
        )
        self.assertContains(response, "Carla Mendes")
        self.assertNotContains(response, "Alice Zhang")

    def test_profiles_filter_excludes_active_openings(self):
        response = self.client.get(reverse("explore"), {"status": "profiles"})
        self.assertContains(response, "Ben Okafor")
        self.assertNotContains(response, "Alice Zhang")

    def test_active_filter_only_shows_confirmed_openings(self):
        response = self.client.get(reverse("explore"), {"status": "active"})
        self.assertContains(response, "Alice Zhang")
        self.assertNotContains(response, "Ben Okafor")

    def test_search_matches_opportunity_text(self):
        response = self.client.get(reverse("explore"), {"q": "Robot"})
        self.assertContains(response, "Alice Zhang")
        self.assertNotContains(response, "Carla Mendes")

    def test_sort_by_name(self):
        response = self.client.get(reverse("explore"), {"sort": "name"})
        html = response.content.decode()
        self.assertLess(html.index("Alice Zhang"), html.index("Ben Okafor"))
        self.assertLess(html.index("Ben Okafor"), html.index("Carla Mendes"))

    def test_card_labels_ai_summary_and_sources(self):
        response = self.client.get(reverse("explore"), {"q": "Alice"})
        self.assertContains(response, "AI-generated summary of public source material")
        self.assertContains(response, "Faculty profile ↗")
        self.assertContains(response, "Deadline")

    def test_partial_updates_do_not_include_page_chrome(self):
        response = self.client.get(reverse("explore_results"))
        self.assertContains(response, "Alice Zhang")
        self.assertNotContains(response, "<header")

    def test_professor_detail_links_from_card_and_shows_sourced_fields(self):
        response = self.client.get(reverse("explore"), {"q": "Alice"})
        self.assertContains(
            response, reverse("professor_detail", args=[self.alpha.pk])
        )
        detail = self.client.get(reverse("professor_detail", args=[self.alpha.pk]))
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, "Alice Zhang")
        self.assertContains(detail, "Associate Professor")
        self.assertContains(detail, "Computer Science")
        self.assertContains(detail, "machine learning")
        self.assertContains(detail, "Open position")
        self.assertContains(detail, "AI-generated summary from public pages")
        self.assertContains(detail, "https://www.odu.edu/directory/alice-zhang/")

    def test_professor_detail_hides_ineligible_and_emeritus_by_default(self):
        self.assertEqual(
            self.client.get(
                reverse("professor_detail", args=[self.lecturer.pk])
            ).status_code,
            404,
        )
        emeritus = Professor.objects.create(
            identity_key="explore:detail-emeritus",
            name="Evelyn Emerita",
            title="Professor Emerita",
            rank="Professor",
            is_emeritus=True,
            department=self.cs,
        )
        self.assertEqual(
            self.client.get(
                reverse("professor_detail", args=[emeritus.pk])
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(
                reverse("professor_detail", args=[emeritus.pk]),
                {"emeritus": "1"},
            ).status_code,
            200,
        )
