"""Payment endpoints."""

from django.urls import path

from . import views

urlpatterns = [
    path("payments/webhook", views.WebhookView.as_view()),
    path("payments/fake/<str:session_id>/pay", views.FakePayView.as_view()),
]
