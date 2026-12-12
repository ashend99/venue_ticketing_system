"""Report endpoints, under /api/v1/admin/."""

from django.urls import path

from . import views

urlpatterns = [
    path("reports/overview", views.OverviewView.as_view()),
    path("reports/sales", views.SalesView.as_view()),
    path("reports/seats", views.SeatsView.as_view()),
    path("reports/desk-takings", views.DeskTakingsView.as_view()),
    path("reports/entry/<uuid:occurrence_id>", views.EntryView.as_view()),
    path("reports/exports", views.ExportListView.as_view()),
    path("reports/exports/<uuid:job_id>/download", views.ExportDownloadView.as_view()),
]
