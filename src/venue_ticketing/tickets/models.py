"""Tickets."""

from django.db import models

from venue_ticketing.accounts.models import User
from venue_ticketing.booking.models import OrderItem
from venue_ticketing.catalog.models import Occurrence
from venue_ticketing.core.models import BaseModel


class Ticket(BaseModel):
    """One ticket for one seat, with its signed QR token.

    Names and other details stay on the server; the token carries only the ticket's identity.
    """

    VALID = "valid"
    USED = "used"
    VOID = "void"
    STATUSES = [(VALID, "Valid"), (USED, "Used"), (VOID, "Void")]

    # An item can have several tickets over time: a correction voids one and issues another.
    order_item = models.ForeignKey(OrderItem, on_delete=models.PROTECT, related_name="tickets")
    occurrence = models.ForeignKey(Occurrence, on_delete=models.PROTECT, related_name="tickets")
    seat_key = models.CharField(max_length=64)
    status = models.CharField(max_length=6, choices=STATUSES, default=VALID, db_index=True)
    # Which signing scheme made the token, so older tickets keep working if the scheme changes.
    scheme = models.CharField(max_length=20)
    key_id = models.CharField(max_length=20)
    token = models.CharField(max_length=200, unique=True)
    # Paper copies: how many times this ticket was printed, so a reprint is visible.
    print_count = models.PositiveIntegerField(default=0)
    last_printed_at = models.DateTimeField(null=True, blank=True)
    # When and how it was used at the door. Set by the single conditional update that admits it.
    used_at = models.DateTimeField(null=True, blank=True)
    used_device = models.ForeignKey(
        "tickets.ScannerDevice", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    used_manually_by = models.ForeignKey(
        User, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    def __str__(self) -> str:
        """Show the ticket as seat key and status.

        Returns:
            Seat key and status.
        """
        return f"{self.seat_key} ({self.status})"


class PairingCode(BaseModel):
    """A one-time code that pairs a scanner device. Only its hash is stored."""

    code_hash = models.CharField(max_length=64, unique=True)
    device_name = models.CharField(max_length=100)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(User, null=True, on_delete=models.SET_NULL, related_name="+")


class ScannerDevice(BaseModel):
    """A paired scanner. Its token can only call the scan endpoints, and can be revoked."""

    name = models.CharField(max_length=100)
    token_hash = models.CharField(max_length=64, unique=True)
    paired_at = models.DateTimeField()
    last_seen_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    revoked_by = models.ForeignKey(User, null=True, on_delete=models.SET_NULL, related_name="+")

    def __str__(self) -> str:
        """Show the device by name.

        Returns:
            The device's name.
        """
        return self.name


class ScanLog(BaseModel):
    """Every redeem attempt, accepted or refused, and every manual admission."""

    ACCEPTED = "accepted"
    REFUSED = "refused"
    RESULTS = [(ACCEPTED, "Accepted"), (REFUSED, "Refused")]

    device = models.ForeignKey(
        ScannerDevice, null=True, on_delete=models.SET_NULL, related_name="scans"
    )
    staff = models.ForeignKey(User, null=True, on_delete=models.SET_NULL, related_name="+")
    ticket = models.ForeignKey(Ticket, null=True, on_delete=models.SET_NULL, related_name="scans")
    # The showing the scanner was set to check; the ticket may belong to another one.
    occurrence = models.ForeignKey(
        Occurrence, null=True, on_delete=models.SET_NULL, related_name="scans"
    )
    result = models.CharField(max_length=8, choices=RESULTS)
    reason = models.CharField(max_length=30, blank=True)
    manual_reason = models.CharField(max_length=300, blank=True)

    class Meta:
        indexes = [models.Index(fields=["occurrence", "created_at"])]
