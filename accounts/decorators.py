"""Role checks used by views. Authentication alone is never enough."""

from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied

from .models import User


def role_required(*roles: str):
    def decorator(view_func):
        @login_required
        @wraps(view_func)
        def wrapped(request, *args, **kwargs):
            if request.user.role not in roles:
                raise PermissionDenied(
                    "Your account role does not have access to this page."
                )
            return view_func(request, *args, **kwargs)

        return wrapped

    return decorator


student_required = role_required(User.Roles.STUDENT)
faculty_required = role_required(User.Roles.FACULTY)
admin_required = role_required(User.Roles.ADMIN)
