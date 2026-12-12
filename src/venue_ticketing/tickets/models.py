"""Tickets."""

from django.db import models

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

    def __str__(self) -> str:
        """Show the ticket as seat key and status.

        Returns:
            Seat key and status.
        """
        return f"{self.seat_key} ({self.status})"
