"""URLs for approvals, mounted under ``/api/v1/admin/``."""

from django.urls import path

from . import views

urlpatterns = [
    path("approvals", views.ApprovalListView.as_view(), name="approvals"),
    path("approvals/<uuid:approval_id>/approve", views.ApproveView.as_view(), name="approve"),
    path("approvals/<uuid:approval_id>/reject", views.RejectView.as_view(), name="reject"),
    path("approvals/<uuid:approval_id>/cancel", views.CancelView.as_view(), name="cancel"),
]
