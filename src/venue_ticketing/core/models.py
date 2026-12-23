"""Base models and the tenant's settings."""

import datetime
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
    """Reject currency codes that are not in the supported table.

    Args:
        value: The currency code to check.
    """
    if not is_supported_currency(value):
        raise ValidationError(f"{value!r} is not a supported currency code.")


def validate_time_zone(value: str) -> None:
    """Reject names that are not IANA time zones.

    Args:
        value: The time zone name to check.
    """
    if not is_valid_time_zone(value):
        raise ValidationError(f"{value!r} is not a valid time zone name.")


def clean_cancellation_rules(rules: object) -> list[dict[str, int]]:
    """Check site cancellation windows and return them, longest notice first.

    Each window is ``{"hours_before": n, "percent": 0-100}`` with whole numbers. Raises
    ``ValueError`` with a plain message when something is wrong.

    Args:
        rules: The rules as sent: a list of windows.

    Returns:
        The rules as {"hours_before", "percent"} dicts, longest notice first.
    """
    if not isinstance(rules, list):
        raise ValueError("The cancellation windows must be a list.")
    cleaned: list[dict[str, int]] = []
    for rule in rules:
        if not isinstance(rule, dict):
            raise ValueError("Each cancellation window needs hours and a percentage.")
        hours, percent = rule.get("hours_before"), rule.get("percent")
        if (
            isinstance(hours, bool)
            or isinstance(percent, bool)
            or not isinstance(hours, int)
            or not isinstance(percent, int)
            or hours < 0
            or not 0 <= percent <= 100
        ):
            raise ValueError("Hours must be 0 or more and the percentage between 0 and 100.")
        cleaned.append({"hours_before": hours, "percent": percent})
    if len({r["hours_before"] for r in cleaned}) != len(cleaned):
        raise ValueError("Two windows start at the same number of hours.")
    return sorted(cleaned, key=lambda r: -r["hours_before"])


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
    # Desk and phone sales: a staff hold belongs to the staff member, and has its own limits.
    staff_hold_minutes = models.PositiveIntegerField(default=15)
    staff_hold_max_seats = models.PositiveIntegerField(default=50)
    # Entry opens this long before a showing starts, and closes when it ends.
    entry_opens_minutes = models.PositiveIntegerField(default=120)
    # The daily report email: off until the tenant chooses recipients. Sent after this time of
    # day (tenant time) and covers the previous day.
    daily_report_enabled = models.BooleanField(default=False)
    daily_report_time = models.TimeField(default=datetime.time(8, 0))
    daily_report_recipients = models.TextField(blank=True)
    # Features the central admin switched on for this tenant. None means everything is on, which
    # is also the state before the first heartbeat reply arrives.
    enabled_features = models.JSONField(null=True, blank=True)
    # The paper size for printed tickets.
    PAPER_SIZES = [("a4", "A4"), ("a5", "A5"), ("roll", "Narrow roll")]
    ticket_paper_size = models.CharField(max_length=4, choices=PAPER_SIZES, default="a4")
    # Buyers may cancel on the site only when this is on (off by default). The windows are
    # copied onto each order when it is made. Example:
    # [{"hours_before": 72, "percent": 100}, {"hours_before": 24, "percent": 50}]
    # means: full refund until 72 hours before, half until 24 hours before, then no cancelling.
    site_cancellation_enabled = models.BooleanField(default=False)
    site_cancellation_rules = models.JSONField(default=list, blank=True)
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
        """Show the settings row with its tenant name.

        Returns:
            A label with the organisation's name.
        """
        return f"Settings for {self.tenant_name}"

    def clean(self) -> None:
        """Check rules that involve more than one field."""
        super().clean()
        if self.thousands_separator == self.decimal_separator:
            raise ValidationError("The thousands and decimal separators must differ.")
        try:
            clean_cancellation_rules(self.site_cancellation_rules)
        except ValueError as error:
            raise ValidationError({"site_cancellation_rules": str(error)}) from error
        if self.daily_report_enabled and not self.daily_report_recipients.strip():
            raise ValidationError(
                {"daily_report_recipients": "Add at least one address before turning it on."}
            )
        if self.site_cancellation_enabled and not self.site_cancellation_rules:
            raise ValidationError(
                {"site_cancellation_rules": "Add at least one window before turning this on."}
            )

    @classmethod
    def load(cls) -> Self:
        """Return the settings row, creating it with defaults the first time.

        Returns:
            The one settings row.
        """
        settings, _ = cls.objects.get_or_create(singleton=True)
        return settings

    @property
    def currency_format(self) -> CurrencyFormat:
        """The display format built from the saved settings.

        Returns:
            The format (symbol, separators, decimals) for this tenant.
        """
        return CurrencyFormat(
            code=self.currency_code,
            symbol=self.currency_symbol,
            symbol_position=self.symbol_position,
            symbol_space=self.symbol_space,
            thousands_separator=self.thousands_separator,
            decimal_separator=self.decimal_separator,
        )

    def format_amount(self, amount_minor: int) -> str:
        """Return an amount in this tenant's currency, ready to show.

        Args:
            amount_minor: Amount in minor units.

        Returns:
            The amount as display text.
        """
        return format_amount(amount_minor, self.currency_format)


class TermsVersion(BaseModel):
    """One saved version of the terms and refund conditions.

    A new row is added every time the terms change and none is ever edited or removed, so the exact
    words a buyer accepted can always be read back from the version stored on their order.
    """

    version = models.CharField(max_length=20, unique=True)
    text = models.TextField(blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        """Name the version.

        Returns:
            For example "Terms version 3".
        """
        return f"Terms version {self.version}"
