"""Unit tests for department normalization and the repair command."""

from django.core.management import call_command
from django.test import SimpleTestCase, TestCase

from research.departments import (
    canonical_department,
    department_from_url,
    is_administrative_office,
    is_college_name,
    is_department_unit,
    looks_like_title,
)
from research.models import Department, Professor


class DepartmentNormalizationTests(SimpleTestCase):
    def test_ampersand_spelling_maps_to_official_name(self):
        self.assertEqual(
            canonical_department("Mathematics & Statistics"),
            ("Mathematics and Statistics", "College of Sciences", "MATH"),
        )
        self.assertEqual(
            canonical_department("Electrical & Computer Engineering")[0],
            "Electrical and Computer Engineering",
        )

    def test_department_prefix_is_tolerated(self):
        self.assertEqual(canonical_department("Department of Physics")[0], "Physics")

    def test_titles_are_not_departments(self):
        self.assertTrue(looks_like_title("Assistant Professor"))
        self.assertTrue(looks_like_title("Department Chair"))
        self.assertFalse(is_department_unit("Assistant Professor"))
        self.assertFalse(is_department_unit("Associate Professor"))

    def test_administrative_offices_are_not_departments(self):
        self.assertTrue(is_administrative_office("Academic Affairs"))
        self.assertFalse(is_department_unit("Academic Affairs"))
        self.assertFalse(is_department_unit("Graduate School"))

    def test_colleges_are_not_departments(self):
        self.assertTrue(is_college_name("College of Sciences"))
        self.assertFalse(is_department_unit("College of Sciences"))

    def test_real_units_are_departments(self):
        self.assertTrue(is_department_unit("Biological Sciences"))
        self.assertTrue(is_department_unit("School of Data Science"))
        self.assertTrue(is_department_unit("Center for Bioelectronics"))

    def test_directory_url_resolves_department(self):
        self.assertEqual(
            department_from_url("https://www.cs.odu.edu/")[0], "Computer Science"
        )
        self.assertEqual(
            department_from_url("https://www.odu.edu/math/directory/")[0],
            "Mathematics and Statistics",
        )
        self.assertIsNone(department_from_url("https://example.com/"))


class RepairDepartmentsTests(TestCase):
    def test_repair_merges_duplicates_and_removes_offices(self):
        canonical = Department.objects.create(name="Mathematics and Statistics")
        duplicate = Department.objects.create(name="Mathematics & Statistics")
        office = Department.objects.create(name="Academic Affairs")
        professor = Professor.objects.create(
            identity_key="repair:one",
            name="Ada Lovelace",
            title="Associate Professor",
            rank="Associate Professor",
            department=duplicate,
        )
        staff = Professor.objects.create(
            identity_key="repair:two",
            name="Office Person",
            title="Lecturer",
            department=office,
        )

        call_command("repair_departments", verbosity=0)

        professor.refresh_from_db()
        staff.refresh_from_db()
        self.assertEqual(professor.department_id, canonical.pk)
        self.assertIsNone(staff.department_id)
        self.assertFalse(Department.objects.filter(name="Mathematics & Statistics").exists())
        self.assertFalse(Department.objects.filter(name="Academic Affairs").exists())
