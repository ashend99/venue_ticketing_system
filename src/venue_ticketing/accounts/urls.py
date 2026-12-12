"""URLs for sign-in, mounted under ``/api/v1/auth/``."""

from django.urls import path

from . import views

urlpatterns = [
    path("csrf", views.CsrfView.as_view(), name="auth-csrf"),
    path("login", views.LoginView.as_view(), name="auth-login"),
    path("second-step", views.SecondStepView.as_view(), name="auth-second-step"),
    path("totp/setup", views.TotpSetupView.as_view(), name="auth-totp-setup"),
    path("totp/confirm", views.TotpConfirmView.as_view(), name="auth-totp-confirm"),
    path("invitations/accept", views.AcceptInvitationView.as_view(), name="auth-invite-accept"),
    path("logout", views.LogoutView.as_view(), name="auth-logout"),
    path("me", views.MeView.as_view(), name="auth-me"),
]
