"""URLs for staff management, mounted under ``/api/v1/admin/``."""

from django.urls import path

from . import staff

urlpatterns = [
    path("staff", staff.StaffListView.as_view(), name="staff"),
    path("staff/invitations", staff.InviteView.as_view(), name="staff-invite"),
    path("staff/<uuid:user_id>", staff.StaffDetailView.as_view(), name="staff-detail"),
]
