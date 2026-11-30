from django.conf import settings
from django.db.models.signals import post_save
from django.dispatch import receiver

from .models import FacultyProfile, StudentProfile, User


@receiver(post_save, sender=User)
def create_role_profile(sender, instance: User, created: bool, raw: bool = False, **kwargs):
    """Every student/faculty account gets exactly one profile.

    The profile views also use get_or_create so manually created accounts and
    role changes still work.
    """
    if raw or not created:
        return
    if instance.role == User.Roles.STUDENT:
        StudentProfile.objects.get_or_create(user=instance)
    elif instance.role == User.Roles.FACULTY:
        FacultyProfile.objects.get_or_create(user=instance)
