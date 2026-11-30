from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import FacultyProfile, StudentProfile, User
from research.models import Department, Professor, ResearchLink


class AccountAndRoleTests(TestCase):
    def setUp(self):
        self.student = User.objects.create_user(
            username="student1",
            email="student1@odu.edu",
            password="TestPass!234",
            first_name="Sam",
            last_name="Rivera",
            role=User.Roles.STUDENT,
        )
        self.faculty = User.objects.create_user(
            username="faculty1",
            email="faculty1@odu.edu",
            password="TestPass!234",
            first_name="Jordan",
            last_name="Ellis",
            role=User.Roles.FACULTY,
        )
        self.admin = User.objects.create_superuser(
            username="admin1", email="admin1@odu.edu", password="TestPass!234"
        )

    def test_role_profiles_are_created(self):
        self.assertTrue(StudentProfile.objects.filter(user=self.student).exists())
        self.assertTrue(FacultyProfile.objects.filter(user=self.faculty).exists())
        self.assertEqual(self.admin.role, User.Roles.ADMIN)

    def test_faculty_can_flag_a_research_link(self):
        department = Department.objects.create(name="Computer Science")
        professor = Professor.objects.create(
            identity_key="feedback-prof",
            name="Feedback Professor",
            email="faculty1@odu.edu",
            title="Associate Professor",
            rank="Associate Professor",
            department=department,
            faculty_user=self.faculty,
        )
        link = ResearchLink.objects.create(
            professor=professor,
            url="https://example.org/old-site",
            normalized_url="https://example.org/old-site",
            link_type=ResearchLink.LinkType.PERSONAL_SITE,
        )
        self.client.force_login(self.faculty)
        response = self.client.post(
            reverse("faculty_link_feedback", args=[link.pk]),
            {"feedback": "outdated"},
        )
        self.assertEqual(response.status_code, 302)
        link.refresh_from_db()
        self.assertEqual(link.professor_feedback, "outdated")
        self.assertTrue(link.is_edited)

    def test_student_cannot_access_faculty_or_admin_pages(self):
        self.client.force_login(self.student)
        for name in (
            "faculty_dashboard",
            "faculty_profile",
            "faculty_opportunities",
            "scraper_console",
        ):
            response = self.client.get(reverse(name))
            self.assertEqual(response.status_code, 403, name)

    def test_faculty_cannot_access_student_pages(self):
        self.client.force_login(self.faculty)
        for name in ("student_dashboard", "student_profile", "application_list"):
            response = self.client.get(reverse(name))
            self.assertEqual(response.status_code, 403, name)

    @override_settings(AI_MATCHING_ENABLED=False)
    def test_login_redirects_student_to_dashboard(self):
        response = self.client.post(
            reverse("login"),
            {"username": "student1", "password": "TestPass!234"},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.redirect_chain[-1][0], reverse("student_dashboard"))

    def test_login_redirects_faculty_to_faculty_dashboard(self):
        response = self.client.post(
            reverse("login"),
            {"username": "faculty1", "password": "TestPass!234"},
            follow=False,
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse("after_login"))
        self.client.force_login(self.faculty)
        response = self.client.get(reverse("after_login"))
        self.assertRedirects(
            response,
            reverse("faculty_dashboard"),
            fetch_redirect_response=False,
        )

    def test_admin_after_login_goes_to_scraper_console(self):
        self.client.force_login(self.admin)
        response = self.client.get(reverse("after_login"))
        self.assertRedirects(
            response,
            reverse("scraper_console"),
            fetch_redirect_response=False,
        )

    @mock.patch("scraping.views.scraper_health")
    @mock.patch("scraping.views.reconcile_runs")
    def test_admin_console_renders(self, reconcile, health):
        reconcile.return_value = None
        health.return_value = {
            "scraper_path": "/tmp/scraper",
            "path_exists": False,
            "python": "",
            "ready": False,
            "message": "Not configured",
            "ollama": {"available": False, "model_installed": False, "model": "llama3.2"},
            "email_mode": "internal",
            "latest_result": "",
        }
        self.client.force_login(self.admin)
        response = self.client.get(reverse("scraper_console"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Scraper operations")

    def test_faculty_cannot_open_scraper_console(self):
        self.client.force_login(self.faculty)
        response = self.client.get(reverse("scraper_console"))
        self.assertEqual(response.status_code, 403)

    @override_settings(AI_MATCHING_ENABLED=False)
    def test_registration_creates_role_profile_and_signs_in(self):
        response = self.client.post(
            reverse("register"),
            {
                "first_name": "Alex",
                "last_name": "Chen",
                "email": "alex.chen@odu.edu",
                "username": "alexchen",
                "role": User.Roles.STUDENT,
                "password1": "UniquePass!987",
                "password2": "UniquePass!987",
            },
        )
        self.assertEqual(response.status_code, 302)
        user = User.objects.get(username="alexchen")
        self.assertEqual(user.role, User.Roles.STUDENT)
        self.assertTrue(StudentProfile.objects.filter(user=user).exists())
        self.assertEqual(int(self.client.session["_auth_user_id"]), user.pk)

    @override_settings(AI_MATCHING_ENABLED=False)
    def test_faculty_registration_creates_profile_and_faculty_workspace(self):
        response = self.client.post(
            reverse("register"),
            {
                "first_name": "Morgan",
                "last_name": "Lee",
                "email": "morgan.lee@odu.edu",
                "username": "morganlee",
                "role": User.Roles.FACULTY,
                "faculty_code": "",
                "password1": "N4!vR8#qT2@k",
                "password2": "N4!vR8#qT2@k",
            },
        )
        self.assertEqual(response.status_code, 302)
        user = User.objects.get(username="morganlee")
        self.assertEqual(user.role, User.Roles.FACULTY)
        self.assertTrue(FacultyProfile.objects.filter(user=user).exists())
        self.assertEqual(self.client.get(reverse("faculty_dashboard")).status_code, 200)
        self.assertTrue(Professor.objects.filter(faculty_user=user).exists())

    def test_seed_demo_generates_random_passwords(self):
        output = StringIO()
        call_command("seed_demo", stdout=output)
        for username, old_password in (
            ("admin", "AdminPass123!"),
            ("student", "StudentPass123!"),
            ("faculty", "FacultyPass123!"),
        ):
            user = User.objects.get(username=username)
            self.assertFalse(user.check_password(old_password))
        self.assertIn("credentials generated for this run", output.getvalue())

    @override_settings(FACULTY_SIGNUP_CODE="faculty-code-123")
    def test_faculty_registration_requires_configured_signup_code(self):
        payload = {
            "first_name": "Taylor",
            "last_name": "Nguyen",
            "email": "taylor.nguyen@odu.edu",
            "username": "taylornguyen",
            "role": User.Roles.FACULTY,
            "faculty_code": "wrong-code",
            "password1": "H6!pW3#sD9@m",
            "password2": "H6!pW3#sD9@m",
        }
        response = self.client.post(reverse("register"), payload)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.filter(username="taylornguyen").exists())
        self.assertIn("faculty_code", response.context["form"].errors)

        payload["faculty_code"] = "faculty-code-123"
        response = self.client.post(reverse("register"), payload)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            User.objects.get(username="taylornguyen").role, User.Roles.FACULTY
        )
