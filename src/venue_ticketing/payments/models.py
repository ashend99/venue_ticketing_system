"""Payments and the log of provider notifications."""

from django.db import models
from django.db.models import Q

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
    # How the money arrived. Only provider payments can be refunded through the provider and are
    # part of its reconciliation; desk payments are cash or a card machine run by staff.
    PROVIDER = "provider"
    CASH = "cash"
    CARD_MACHINE = "card_machine"
    METHODS = [(PROVIDER, "Payment provider"), (CASH, "Cash"), (CARD_MACHINE, "Card machine")]
    method = models.CharField(max_length=12, choices=METHODS, default=PROVIDER, db_index=True)
    reference = models.CharField(max_length=120, blank=True)  # card machine slip or cash note
    staff = models.ForeignKey(
        "accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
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


class Refund(BaseModel):
    """Money going back to a buyer. Saved before the provider is called, and never without a route.

    The refund's own ID is the idempotency key sent to the provider, so a retry can never pay
    twice. One refund draws on exactly one payment.
    """

    # Why a refund is allowed. A refund with none of these is refused.
    PURCHASE_ERROR = "purchase_error"  # the buyer got nothing for the payment; automatic
    STAFF = "staff"  # staff action, within the tenant's permissions
    POSTPONEMENT_OFFER = "postponement_offer"  # the tenant offered refunds when postponing
    SITE_POLICY = "site_policy"  # the buyer cancelled on the site under the tenant's rules
    ROUTES = [
        (PURCHASE_ERROR, "Purchase error"),
        (STAFF, "Staff action"),
        (POSTPONEMENT_OFFER, "Postponement offer"),
        (SITE_POLICY, "Site cancellation policy"),
    ]

    PENDING = "pending"  # saved, provider not called yet
    SUCCEEDED = "succeeded"
    FAILED = "failed"  # the provider refused or was down; will be retried
    NEEDS_STAFF = "needs_staff"  # retries ran out: in the staff queue
    MANUAL = "manual"  # staff paid it another way and marked it done by hand
    STATUSES = [
        (PENDING, "Pending"),
        (SUCCEEDED, "Refunded"),
        (FAILED, "Failed, will retry"),
        (NEEDS_STAFF, "Needs staff"),
        (MANUAL, "Done by hand"),
    ]

    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name="refunds")
    payment = models.ForeignKey(Payment, on_delete=models.PROTECT, related_name="refunds")
    route = models.CharField(max_length=20, choices=ROUTES)
    status = models.CharField(max_length=12, choices=STATUSES, default=PENDING, db_index=True)
    amount_minor = models.PositiveIntegerField()
    currency_code = models.CharField(max_length=3)
    reason = models.CharField(max_length=300, blank=True)
    seat_keys = models.JSONField(default=list, blank=True)
    attempts = models.PositiveIntegerField(default=0)
    last_error = models.CharField(max_length=300, blank=True)
    provider_reference = models.CharField(max_length=120, blank=True)
    manual_reference = models.CharField(max_length=120, blank=True)
    # Who asked, and the approval that covered it when the role needed one.
    requested_by = models.ForeignKey(
        "accounts.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    approval_id = models.UUIDField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(condition=Q(amount_minor__gt=0), name="refund_amount_positive"),
            models.CheckConstraint(
                condition=Q(
                    route__in=["purchase_error", "staff", "postponement_offer", "site_policy"]
                ),
                name="refund_needs_a_route",
            ),
        ]
