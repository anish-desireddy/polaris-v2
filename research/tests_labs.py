"""Tests for the Explore Labs directory and faculty affiliation maintenance."""

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from research.models import Department, LabAffiliation, Laboratory, Professor


def make_lab(department, professor, *, name, entity_type=Laboratory.EntityType.LABORATORY,
             status=Laboratory.VerificationStatus.VERIFIED, published=True,
             excluded=False, description="Sourced research description.",
             undergraduate=Laboratory.UndergraduateOpportunity.UNKNOWN):
    return Laboratory.objects.create(
        identity_key=f"test-lab:{name.lower()}",
        audit_id=f"test:{name.lower()}",
        name=name,
        entity_type=entity_type,
        department=department,
        college=department.college,
        professor=professor,
        description=description,
        website="https://example.org/research",
        source_url="https://example.org/research",
        source_urls=["https://example.org/research"],
        verification_status=status,
        is_published=published,
        is_excluded=excluded,
        undergraduate_opportunities=undergraduate,
        last_verified=timezone.now(),
    )


class LabDirectoryTests(TestCase):
    def setUp(self):
        self.department = Department.objects.create(
            name="Computer Science", code="CS", college="College of Sciences"
        )
        self.psychology = Department.objects.create(
            name="Psychology", code="PSY", college="College of Sciences"
        )
        self.student = User.objects.create_user(
            username="lab-student",
            email="lab-student@odu.edu",
            password="TestPass!234",
            role=User.Roles.STUDENT,
        )
        self.faculty_user = User.objects.create_user(
            username="lab-faculty",
            email="lab-faculty@odu.edu",
            password="TestPass!234",
            role=User.Roles.FACULTY,
        )
        self.professor = Professor.objects.create(
            identity_key="test:lab-prof",
            name="Alex Rivera",
            email="arivera@odu.edu",
            title="Associate Professor",
            rank="Associate Professor",
            department=self.department,
            profile_url="https://www.odu.edu/directory/alex-rivera/",
        )
        self.faculty_professor = Professor.objects.create(
            identity_key="test:lab-faculty-prof",
            name="Dana Faculty",
            email="dfaculty@odu.edu",
            title="Professor",
            rank="Professor",
            department=self.department,
            faculty_user=self.faculty_user,
        )
        self.verified = make_lab(
            self.department,
            self.professor,
            name="Verified Systems Lab",
            description="Distributed systems and resilient infrastructure.",
            undergraduate=Laboratory.UndergraduateOpportunity.YES,
        )
        self.verified.undergraduate_note = "The lab advertises undergraduate research."
        self.verified.save(update_fields=["undergraduate_note"])
        self.center = make_lab(
            self.psychology,
            self.professor,
            name="Verified Research Center",
            entity_type=Laboratory.EntityType.CENTER,
            description="Community-engaged psychology research.",
        )
        self.review = make_lab(
            self.psychology,
            self.professor,
            name="Review Psychology Lab",
            status=Laboratory.VerificationStatus.NEEDS_REVIEW,
            published=False,
            description="This must remain unpublished.",
        )
        self.excluded = make_lab(
            self.department,
            self.professor,
            name="Prototype Demo Lab",
            excluded=True,
            published=False,
            description="Preserved but excluded.",
        )
        LabAffiliation.objects.create(
            laboratory=self.verified,
            professor=self.professor,
            role=LabAffiliation.Role.PI,
            is_primary=True,
            is_verified=True,
            evidence="Official lab page names Rivera as PI.",
            last_verified=timezone.now(),
        )
        LabAffiliation.objects.create(
            laboratory=self.center,
            professor=self.professor,
            role=LabAffiliation.Role.DIRECTOR,
            is_primary=True,
            is_verified=True,
            evidence="Official center page names Rivera as director.",
            last_verified=timezone.now(),
        )
        LabAffiliation.objects.create(
            laboratory=self.review,
            professor=self.professor,
            role=LabAffiliation.Role.PI,
            is_verified=False,
            is_active=True,
            last_verified=timezone.now(),
        )
        self.client.force_login(self.student)

    def test_directory_only_lists_published_verified_entities(self):
        response = self.client.get(reverse("labs"))
        self.assertEqual(response.status_code, 200)
        names = [lab.name for lab in response.context["results"]]
        self.assertEqual(names, ["Verified Research Center", "Verified Systems Lab"])
        self.assertNotIn("Review Psychology Lab", names)
        self.assertNotIn("Prototype Demo Lab", names)
        self.assertContains(response, "Verified Systems Lab")
        self.assertNotContains(response, "Review Psychology Lab")
        self.assertContains(response, "Undergraduate research advertised")

    def test_type_and_department_filters(self):
        response = self.client.get(reverse("labs"), {"type": "center"})
        self.assertEqual([lab.name for lab in response.context["results"]], ["Verified Research Center"])

        response = self.client.get(reverse("labs"), {"department": self.department.pk})
        self.assertEqual([lab.name for lab in response.context["results"]], ["Verified Systems Lab"])

    def test_research_area_search_finds_description_and_people(self):
        response = self.client.get(reverse("labs"), {"q": "distributed systems"})
        self.assertEqual([lab.name for lab in response.context["results"]], ["Verified Systems Lab"])

        response = self.client.get(reverse("labs"), {"q": "Alex Rivera"})
        names = {lab.name for lab in response.context["results"]}
        self.assertEqual(names, {"Verified Systems Lab", "Verified Research Center"})

    def test_detail_page_and_unpublished_records_are_404(self):
        response = self.client.get(reverse("lab_detail", args=[self.verified.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Verified Systems Lab")
        self.assertContains(response, "Principal investigator")
        self.assertContains(response, "Polaris profile")
        self.assertContains(response, "Official website")
        self.assertContains(response, "The lab advertises undergraduate research.")

        self.assertEqual(
            self.client.get(reverse("lab_detail", args=[self.review.pk])).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(reverse("lab_detail", args=[self.excluded.pk])).status_code,
            404,
        )

    def test_unknown_undergraduate_status_is_not_shown_as_a_yes(self):
        response = self.client.get(reverse("lab_detail", args=[self.center.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "did not explicitly advertise or rule out")

    def test_navigation_links_to_labs_for_students(self):
        response = self.client.get(reverse("labs"))
        self.assertContains(response, reverse("labs"))
        self.assertContains(response, "Explore Labs")


class FacultyLabAffiliationTests(TestCase):
    def setUp(self):
        self.department = Department.objects.create(
            name="Computer Science", code="CS", college="College of Sciences"
        )
        self.user = User.objects.create_user(
            username="lab-affiliation-faculty",
            email="lab-affiliation-faculty@odu.edu",
            password="TestPass!234",
            role=User.Roles.FACULTY,
        )
        self.professor = Professor.objects.create(
            identity_key="test:affiliation-prof",
            name="Dana Faculty",
            email="dfaculty@odu.edu",
            title="Professor",
            rank="Professor",
            department=self.department,
            faculty_user=self.user,
        )
        self.lab = make_lab(self.department, self.professor, name="Faculty Systems Lab")
        self.other = make_lab(self.department, self.professor, name="Faculty Data Lab")
        self.existing = LabAffiliation.objects.create(
            laboratory=self.lab,
            professor=self.professor,
            role=LabAffiliation.Role.PI,
            is_primary=True,
            is_verified=True,
            last_verified=timezone.now(),
        )
        self.client.force_login(self.user)

    def test_faculty_can_add_a_pending_affiliation(self):
        response = self.client.post(
            reverse("faculty_labs"),
            {"action": "add", "laboratory": self.other.pk, "role": LabAffiliation.Role.FACULTY},
        )
        self.assertRedirects(response, reverse("faculty_labs"))
        affiliation = LabAffiliation.objects.get(laboratory=self.other, professor=self.professor)
        self.assertFalse(affiliation.is_verified)
        self.assertTrue(affiliation.is_faculty_edited)
        self.assertTrue(affiliation.is_active)

    def test_faculty_can_update_role_and_hide_affiliation(self):
        response = self.client.post(
            reverse("faculty_labs"),
            {
                "action": "role",
                "affiliation_id": self.existing.pk,
                "role": LabAffiliation.Role.DIRECTOR,
            },
        )
        self.assertRedirects(response, reverse("faculty_labs"))
        self.existing.refresh_from_db()
        self.assertEqual(self.existing.role, LabAffiliation.Role.DIRECTOR)
        self.assertTrue(self.existing.is_faculty_edited)

        self.client.post(
            reverse("faculty_labs"),
            {"action": "toggle", "affiliation_id": self.existing.pk},
        )
        self.existing.refresh_from_db()
        self.assertFalse(self.existing.is_active)

    def test_faculty_cannot_edit_another_professors_affiliation(self):
        other_user = User.objects.create_user(
            username="other-faculty",
            email="other-faculty@odu.edu",
            password="TestPass!234",
            role=User.Roles.FACULTY,
        )
        other_professor = Professor.objects.create(
            identity_key="test:other-faculty",
            name="Other Faculty",
            email="other-faculty@odu.edu",
            rank="Professor",
            department=self.department,
            faculty_user=other_user,
        )
        other_lab = make_lab(self.department, other_professor, name="Other Faculty Lab")
        other_affiliation = LabAffiliation.objects.create(
            laboratory=other_lab,
            professor=other_professor,
            role=LabAffiliation.Role.PI,
            is_verified=True,
        )
        response = self.client.post(
            reverse("faculty_labs"),
            {
                "action": "role",
                "affiliation_id": other_affiliation.pk,
                "role": LabAffiliation.Role.FACULTY,
            },
        )
        self.assertEqual(response.status_code, 404)
