"""Base models and the tenant's settings."""

import uuid
from typing import Self

from django.core.exceptions import ValidationError
from django.db import models

from .currency import is_supported_currency
from .money import SYMBOL_AFTER, SYMBOL_BEFORE, CurrencyFormat, format_amount
from .timeutils import is_valid_time_zone


class BaseModel(models.Model):
    """Abstract base: a random UUID key and creation / change times.

    UUID keys are safe to show in links and never reveal how many records exist.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


def validate_currency_code(value: str) -> None:
    """Reject currency codes that are not in the supported table."""
    if not is_supported_currency(value):
        raise ValidationError(f"{value!r} is not a supported currency code.")


def validate_time_zone(value: str) -> None:
    """Reject names that are not IANA time zones."""
    if not is_valid_time_zone(value):
        raise ValidationError(f"{value!r} is not a valid time zone name.")


class TenantSettings(BaseModel):
    """The one row of settings for this tenant's deployment.

    Each tenant runs its own deployment, so there is exactly one row. The currency and its
    display format are set once here and used everywhere an amount is shown.
    """

    SYMBOL_POSITIONS = [(SYMBOL_BEFORE, "Before the number"), (SYMBOL_AFTER, "After the number")]

    # Always True. Together with the unique constraint it allows only one row.
    singleton = models.BooleanField(default=True, unique=True, editable=False)

    tenant_name = models.CharField(max_length=200, default="My organisation")
    currency_code = models.CharField(
        max_length=3, default="LKR", validators=[validate_currency_code]
    )
    currency_symbol = models.CharField(max_length=8, default="Rs.")
    symbol_position = models.CharField(
        max_length=6, choices=SYMBOL_POSITIONS, default=SYMBOL_BEFORE
    )
    symbol_space = models.BooleanField(default=True)
    thousands_separator = models.CharField(max_length=1, default=",")
    decimal_separator = models.CharField(max_length=1, default=".")
    time_zone = models.CharField(
        max_length=64, default="Asia/Colombo", validators=[validate_time_zone]
    )

    # Booking rules, adjustable per tenant.
    hold_minutes = models.PositiveIntegerField(default=10)
    max_seats_per_hold = models.PositiveIntegerField(default=8)
    payment_window_minutes = models.PositiveIntegerField(default=15)
    find_my_tickets_enabled = models.BooleanField(default=True)
    # How a higher price is collected when staff change a buyer's seat.
    PRICE_DIFFERENCE_CHOICES = [
        ("desk", "At the desk"),
        ("link", "Payment link"),
        ("both", "Both: staff choose each time"),
    ]
    price_difference_mode = models.CharField(
        max_length=5, choices=PRICE_DIFFERENCE_CHOICES, default="desk"
    )
    # How long a payment link keeps the new seat for the buyer.
    seat_change_hold_minutes = models.PositiveIntegerField(default=30)
    terms_version = models.CharField(max_length=20, default="1")
    support_email = models.EmailField(blank=True)
    terms_text = models.TextField(blank=True)
    # Until go-live the site shows "coming soon" and payments stay in test mode.
    went_live_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name_plural = "tenant settings"
        constraints = [
            models.CheckConstraint(
                condition=models.Q(singleton=True), name="tenant_settings_single"
            ),
        ]

    def __str__(self) -> str:
        return f"Settings for {self.tenant_name}"

    def clean(self) -> None:
        """Check rules that involve more than one field."""
        super().clean()
        if self.thousands_separator == self.decimal_separator:
            raise ValidationError("The thousands and decimal separators must differ.")

    @classmethod
    def load(cls) -> Self:
        """Return the settings row, creating it with defaults the first time."""
        settings, _ = cls.objects.get_or_create(singleton=True)
        return settings

    @property
    def currency_format(self) -> CurrencyFormat:
        """The display format built from the saved settings."""
        return CurrencyFormat(
            code=self.currency_code,
            symbol=self.currency_symbol,
            symbol_position=self.symbol_position,
            symbol_space=self.symbol_space,
            thousands_separator=self.thousands_separator,
            decimal_separator=self.decimal_separator,
        )

    def format_amount(self, amount_minor: int) -> str:
        """Return an amount in this tenant's currency, ready to show."""
        return format_amount(amount_minor, self.currency_format)
