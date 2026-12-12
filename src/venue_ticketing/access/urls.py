"""URLs for roles, mounted under ``/api/v1/admin/``."""

from django.urls import path

from . import views

urlpatterns = [
    path("roles", views.RoleListView.as_view(), name="roles"),
    path("roles/<uuid:role_id>", views.RoleDetailView.as_view(), name="role-detail"),
    path("roles/<uuid:role_id>/reset", views.RoleResetView.as_view(), name="role-reset"),
]
