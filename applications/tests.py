import shutil
import tempfile

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from applications.documents import save_resume
from applications.models import Application, EmailDelivery, UploadedDocument
from research.models import (
    Department,
    Professor,
    ResearchOpportunity,
)

TEST_MEDIA_ROOT = tempfile.mkdtemp(prefix="odu-resume-tests-")


def sample_pdf(name="resume.pdf"):
    return SimpleUploadedFile(
        name,
        b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
        b"2 0 obj\n<< /Type /Pages /Kids [] /Count 0 >>\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%EOF\n",
        content_type="application/pdf",
    )


@override_settings(MEDIA_ROOT=TEST_MEDIA_ROOT)
class ApplicationWorkflowTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TEST_MEDIA_ROOT, ignore_errors=True)

    def setUp(self):
        self.department = Department.objects.create(name="Computer Science")
        self.student = User.objects.create_user(
            username="student1",
            email="student1@odu.edu",
            password="TestPass!234",
            role=User.Roles.STUDENT,
            first_name="Sam",
            last_name="Rivera",
        )
        self.other_student = User.objects.create_user(
            username="student2",
            email="student2@odu.edu",
            password="TestPass!234",
            role=User.Roles.STUDENT,
        )
        self.faculty = User.objects.create_user(
            username="faculty1",
            email="faculty1@odu.edu",
            password="TestPass!234",
            role=User.Roles.FACULTY,
        )
        self.other_faculty = User.objects.create_user(
            username="faculty2",
            email="faculty2@odu.edu",
            password="TestPass!234",
            role=User.Roles.FACULTY,
        )
        self.professor = Professor.objects.create(
            identity_key="test:faculty-prof",
            name="Jordan Ellis",
            email="jellis@odu.edu",
            department=self.department,
            faculty_user=self.faculty,
        )
        self.opportunity = ResearchOpportunity.objects.create(
            external_key="test:active-opp",
            professor=self.professor,
            department=self.department,
            origin=ResearchOpportunity.Origin.MANUAL,
            title="Undergraduate Machine Learning Assistant",
            description="Assist with applied machine learning experiments.",
            status=ResearchOpportunity.Status.ACTIVE,
            last_verified=timezone.now(),
            created_by=self.faculty,
        )
        self.document = save_resume(self.student, sample_pdf())
        profile = self.student.student_profile
        profile.major = "Computer Science"
        profile.resume = self.document
        profile.save()

    def test_resume_rejects_non_pdf_and_fake_pdf(self):
        with self.assertRaises(ValidationError):
            save_resume(
                self.student,
                SimpleUploadedFile("cv.txt", b"hello", content_type="text/plain"),
            )
        with self.assertRaises(ValidationError):
            save_resume(
                self.student,
                SimpleUploadedFile("cv.pdf", b"not really a pdf", content_type="application/pdf"),
            )

    def test_valid_resume_is_stored_privately(self):
        self.assertTrue(self.document.file.name.endswith(".pdf"))
        self.assertNotIn(str(TEST_MEDIA_ROOT), self.document.file.url if hasattr(self.document.file, "url") else "")
        self.assertEqual(self.student.documents.count(), 1)

    def test_full_application_flow_and_email_honesty(self):
        self.client.force_login(self.student)
        response = self.client.get(reverse("apply", args=[self.opportunity.pk]))
        self.assertEqual(response.status_code, 200)

        response = self.client.post(
            reverse("apply", args=[self.opportunity.pk]),
            {
                "resume": self.document.pk,
                "portfolio_url": "https://example.com/portfolio",
                "message": "I would like to contribute to your vision research.",
            },
        )
        self.assertRedirects(response, reverse("application_review"))

        # Review requires explicit confirmation.
        response = self.client.post(reverse("application_review"), {})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Application.objects.count(), 0)

        response = self.client.post(reverse("application_review"), {"confirm": "on"})
        self.assertEqual(Application.objects.count(), 1)
        application = Application.objects.get()
        self.assertEqual(application.student, self.student)
        self.assertEqual(application.opportunity, self.opportunity)
        self.assertEqual(application.professor, self.professor)
        self.assertEqual(application.resume, self.document)
        self.assertRedirects(
            response, reverse("application_detail", args=[application.pk])
        )

        delivery = EmailDelivery.objects.get(application=application)
        self.assertEqual(delivery.provider, EmailDelivery.Provider.INTERNAL)
        self.assertEqual(delivery.status, EmailDelivery.Status.NOT_CONFIGURED)
        self.assertIn("No email was sent", delivery.detail)

        # Duplicate submission is blocked.
        response = self.client.get(reverse("apply", args=[self.opportunity.pk]))
        self.assertRedirects(
            response, reverse("opportunity_detail", args=[self.opportunity.pk])
        )
        self.assertEqual(Application.objects.count(), 1)

    def test_faculty_only_sees_applications_for_own_records(self):
        application = Application.objects.create(
            student=self.student,
            opportunity=self.opportunity,
            professor=self.professor,
            resume=self.document,
        )
        self.client.force_login(self.faculty)
        response = self.client.get(
            reverse("faculty_application_detail", args=[application.pk])
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Sam Rivera")

        self.client.force_login(self.other_faculty)
        response = self.client.get(
            reverse("faculty_application_detail", args=[application.pk])
        )
        self.assertEqual(response.status_code, 404)

        self.client.force_login(self.student)
        response = self.client.get(
            reverse("faculty_application_detail", args=[application.pk])
        )
        self.assertEqual(response.status_code, 403)

    def test_resume_download_permissions(self):
        application = Application.objects.create(
            student=self.student,
            opportunity=self.opportunity,
            professor=self.professor,
            resume=self.document,
        )
        url = reverse("download_resume", args=[self.document.pk])

        self.client.force_login(self.student)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")

        self.client.force_login(self.other_student)
        self.assertEqual(self.client.get(url).status_code, 403)

        self.client.force_login(self.faculty)
        self.assertEqual(self.client.get(url).status_code, 200)

        self.client.logout()
        response = self.client.get(url)
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response.url)
        self.assertTrue(application.pk)

    def test_faculty_status_update(self):
        application = Application.objects.create(
            student=self.student,
            opportunity=self.opportunity,
            professor=self.professor,
            resume=self.document,
        )
        self.client.force_login(self.faculty)
        response = self.client.post(
            reverse("faculty_application_status", args=[application.pk]),
            {"status": Application.Status.UNDER_REVIEW, "faculty_note": "Reviewing."},
        )
        self.assertRedirects(
            response,
            reverse("faculty_application_detail", args=[application.pk]),
        )
        application.refresh_from_db()
        self.assertEqual(application.status, Application.Status.UNDER_REVIEW)
        self.assertEqual(application.faculty_note, "Reviewing.")

    def test_application_pages_require_student_role(self):
        self.client.force_login(self.faculty)
        response = self.client.get(reverse("application_list"))
        self.assertEqual(response.status_code, 403)
        self.assertEqual(UploadedDocument.objects.count(), 1)
