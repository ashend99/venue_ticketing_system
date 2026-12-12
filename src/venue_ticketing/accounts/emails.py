"""Emails sent to staff."""

from django.conf import settings
from django.core.mail import send_mail

from venue_ticketing.core.models import TenantSettings

from .models import Invitation


def send_invitation_email(invitation: Invitation, token: str) -> None:
    """Email an invitation link. The token is only ever sent here, never stored in the clear.

    Args:
        invitation: The invitation to send.
        token: The plain secret for the link; only sent here.
    """
    tenant = TenantSettings.load().tenant_name
    link = f"{settings.ADMIN_BASE_URL}/accept-invitation?token={token}"
    days = max(1, (invitation.expires_at - invitation.created_at).days)
    send_mail(
        subject=f"You are invited to {tenant}",
        message=(
            f"Hello{' ' + invitation.name if invitation.name else ''},\n\n"
            f"You have been invited to join {tenant} as {invitation.role.name}.\n"
            f"Choose your password here: {link}\n\n"
            f"The link works once and expires in {days} days."
        ),
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[invitation.email],
    )
