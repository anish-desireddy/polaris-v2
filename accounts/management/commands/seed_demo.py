"""Create demo accounts and one clearly labeled prototype opportunity.

Real scraped data is never fabricated by this command. The demo laboratory is
named as a prototype so it cannot be mistaken for a real ODU opening.
"""

import secrets

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from accounts.models import FacultyProfile, StudentProfile, User
from research.models import Department, Laboratory, Professor, ResearchOpportunity
from scraping.models import ScraperSchedule, ScraperSource


class Command(BaseCommand):
    help = "Create demo student/faculty/admin accounts and a prototype opportunity."

    def add_arguments(self, parser):
        parser.add_argument(
            "--reset-passwords",
            action="store_true",
            help="Reset the demo account passwords even if the accounts already exist.",
        )

    @transaction.atomic
    def handle(self, *args, **options):
        reset = options["reset_passwords"]
        generated_passwords: dict[str, tuple[str, str]] = {}

        def set_generated_password(label: str, user: User, created: bool) -> None:
            """Never ship a fixed demo password; generate one when needed."""
            if not (created or reset):
                return
            password = secrets.token_urlsafe(18)
            user.set_password(password)
            user.save(update_fields=["password"])
            generated_passwords[label] = (user.username, password)

        departments = {}
        for name, code in [
            ("Computer Science", "CS"),
            ("Electrical & Computer Engineering", "ECE"),
            ("Biological Sciences", "BIOL"),
            ("Psychology", "PSYC"),
            ("Physics", "PHYS"),
            ("Mathematics & Statistics", "MATH"),
            ("Ocean & Earth Sciences", "OEAS"),
        ]:
            department, _ = Department.objects.get_or_create(name=name, defaults={"code": code})
            departments[code] = department

        admin, admin_created = User.objects.get_or_create(
            username="admin",
            defaults={
                "email": "admin@odu.edu",
                "first_name": "Platform",
                "last_name": "Administrator",
                "role": User.Roles.ADMIN,
                "is_staff": True,
                "is_superuser": True,
            },
        )
        set_generated_password("Administrator", admin, admin_created)

        student, student_created = User.objects.get_or_create(
            username="student",
            defaults={
                "email": "student@odu.edu",
                "first_name": "Sam",
                "last_name": "Rivera",
                "role": User.Roles.STUDENT,
            },
        )
        set_generated_password("Student", student, student_created)

        student_profile, profile_created = StudentProfile.objects.get_or_create(
            user=student
        )
        if profile_created:
            student_profile.major = "Computer Science"
            student_profile.academic_year = StudentProfile.AcademicYear.JUNIOR
            student_profile.department = departments["CS"]
            student_profile.research_interests = (
                "machine learning, computer vision, data science, cybersecurity"
            )
            student_profile.skills = (
                "Python, PyTorch, SQL, data visualization, Linux"
            )
            student_profile.bio = (
                "Junior computer science student interested in applied machine learning "
                "and usable security research."
            )
            student_profile.portfolio_url = "https://example.com/student-portfolio"
            student_profile.github_url = "https://github.com/example-student"
            student_profile.save()

        faculty, faculty_created = User.objects.get_or_create(
            username="faculty",
            defaults={
                "email": "faculty@odu.edu",
                "first_name": "Jordan",
                "last_name": "Ellis",
                "role": User.Roles.FACULTY,
            },
        )
        set_generated_password("Faculty", faculty, faculty_created)

        faculty_profile, faculty_profile_created = FacultyProfile.objects.get_or_create(
            user=faculty
        )
        if faculty_profile_created:
            faculty_profile.title = "Assistant Professor"
            faculty_profile.department = departments["CS"]
            faculty_profile.office = "E&CS Building, Room 3100"
            faculty_profile.bio = (
                "Prototype faculty account used to demonstrate the application inbox. "
                "This is not a real ODU faculty member."
            )
            faculty_profile.save()

        professor, professor_created = Professor.objects.get_or_create(
            identity_key=f"user:{faculty.pk}",
            defaults={
                "name": faculty.display_name,
                "email": faculty.email,
                "title": "Assistant Professor",
                "rank": "Assistant Professor",
                "department": departments["CS"],
                "university": "Old Dominion University",
                "faculty_user": faculty,
                "research_interests": (
                    "applied machine learning, computer vision, trustworthy AI"
                ),
                "research_summary": (
                    "Prototype demonstration research group for testing the platform's "
                    "application workflow."
                ),
                "lab_name": "Applied Intelligence Lab",
                "first_seen": timezone.now(),
                "last_verified": timezone.now(),
            },
        )
        if professor_created:
            professor.faculty_user = faculty
            professor.save(update_fields=["faculty_user"])

        laboratory, _ = Laboratory.objects.get_or_create(
            identity_key=f"seed:applied-intelligence:{faculty.pk}",
            defaults={
                "name": "Applied Intelligence Lab (Prototype Demo)",
                "department": departments["CS"],
                "professor": professor,
                "description": (
                    "Demo laboratory used only to test the platform. Not a real ODU "
                    "laboratory posting."
                ),
                "last_verified": timezone.now(),
            },
        )

        demo_key = "manual:seed:applied-intelligence-demo"
        ResearchOpportunity.objects.get_or_create(
            external_key=demo_key,
            defaults={
                "professor": professor,
                "laboratory": laboratory,
                "department": departments["CS"],
                "origin": ResearchOpportunity.Origin.MANUAL,
                "title": "Undergraduate Research Assistant — Prototype Demo Position",
                "description": (
                    "This is seeded demonstration data for the prototype, not a real ODU "
                    "opening. It exists so the application review and faculty inbox flows "
                    "can be exercised end to end."
                ),
                "requirements": (
                    "Python, basic machine learning, and clear written communication. "
                    "These requirements are demo data."
                ),
                "application_instructions": (
                    "Submit through this platform with a PDF resume and a short message."
                ),
                "status": ResearchOpportunity.Status.ACTIVE,
                "availability_note": "Prototype demo posting created by seed_demo",
                "source_url": "",
                "last_verified": timezone.now(),
                "created_by": faculty,
            },
        )

        if not ScraperSource.objects.exists():
            ScraperSource.objects.create(
                name="ODU Computer Science",
                start_url=settings.SCRAPER_DEFAULT_SOURCE_URL,
                department=departments["CS"],
                enabled=True,
                notes="Default demonstration crawl source.",
                created_by=admin,
            )

        # Official ODU directory sources (idempotent).
        from django.core.management import call_command

        call_command("sync_scraper_sources", verbosity=0)

        schedule = ScraperSchedule.load()
        if not schedule.interval_days:
            schedule.interval_days = settings.SCRAPER_INTERVAL_DAYS
            schedule.save()

        self.stdout.write(self.style.SUCCESS("Demo data is ready."))
        self.stdout.write("")
        if generated_passwords:
            self.stdout.write("  Development-only credentials generated for this run:")
            for label, (username, password) in generated_passwords.items():
                self.stdout.write(f"  {label + ':':<16} {username} / {password}")
            self.stdout.write(
                "  Save these now; they are not stored in plaintext and will not be shown again."
            )
        else:
            self.stdout.write(
                "  Existing demo accounts were left unchanged. "
                "Run with --reset-passwords to generate new credentials."
            )
        self.stdout.write("")
        self.stdout.write(
            "  The demo laboratory and opportunity are fictional and labeled as a prototype."
        )
