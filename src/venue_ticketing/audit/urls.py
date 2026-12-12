"""URLs for the audit log, mounted under ``/api/v1/admin/``."""

from django.urls import path

from . import views

urlpatterns = [path("audit", views.AuditListView.as_view(), name="audit")]
