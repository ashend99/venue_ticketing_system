"""Payments and the log of provider notifications."""

from django.db import models

from venue_ticketing.booking.models import Order, SeatChange
from venue_ticketing.core.models import BaseModel


class Payment(BaseModel):
    """One payment attempt for an order, with one hosted checkout session at the provider."""

    CREATED = "created"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    REFUNDED = "refunded"
    STATUSES = [
        (CREATED, "Created"),
        (SUCCEEDED, "Succeeded"),
        (FAILED, "Failed"),
        (REFUNDED, "Refunded"),
    ]

    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name="payments")
    # Set when this payment collects the price difference of a seat change.
    seat_change = models.ForeignKey(
        SeatChange, null=True, blank=True, on_delete=models.PROTECT, related_name="payments"
    )
    provider = models.CharField(max_length=30)
    session_id = models.CharField(max_length=120, unique=True)
    amount_minor = models.PositiveIntegerField()
    currency_code = models.CharField(max_length=3)
    status = models.CharField(max_length=10, choices=STATUSES, default=CREATED, db_index=True)
    refund_reference = models.CharField(max_length=120, blank=True)


class PaymentEvent(BaseModel):
    """A notification from the provider. The unique key makes a repeat harmless."""

    provider = models.CharField(max_length=30)
    event_id = models.CharField(max_length=120)
    kind = models.CharField(max_length=60)
    outcome = models.CharField(max_length=60, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["provider", "event_id"], name="one_row_per_provider_event"
            )
        ]
