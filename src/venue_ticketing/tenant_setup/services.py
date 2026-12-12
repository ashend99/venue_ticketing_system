"""The tenant setup checklist and going live."""

from dataclasses import dataclass
from typing import Any

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from venue_ticketing.accounts.models import User
from venue_ticketing.audit.services import record
from venue_ticketing.catalog.models import PriceTier
from venue_ticketing.core.models import TenantSettings
from venue_ticketing.venues.models import Layout

DEFAULT_NAME = "My organisation"
# Fields the Organisation step lets the owner edit.
EDITABLE_FIELDS = (
    "tenant_name",
    "support_email",
    "terms_text",
    "time_zone",
    "currency_code",
    "currency_symbol",
    "symbol_position",
    "symbol_space",
    "thousands_separator",
    "decimal_separator",
    "price_difference_mode",
    "seat_change_hold_minutes",
    "staff_hold_minutes",
    "staff_hold_max_seats",
    "ticket_paper_size",
    "daily_report_enabled",
    "daily_report_hour",
    "daily_report_recipients",
    "entry_opens_minutes",
    "site_cancellation_enabled",
    "site_cancellation_rules",
)


class SetupError(Exception):
    """A setup change that the rules do not allow."""


@dataclass(frozen=True)
class Item:
    """One part of the checklist."""

    key: str
    label: str
    required: bool
    done: bool
    # False for steps whose screens arrive in a later phase; they do not block going live yet.
    available: bool = True
    hint: str = ""


def checklist() -> list[Item]:
    """The setup steps and whether each is done. They can be done in any order.

    Returns:
        The setup steps with their state.
    """
    settings = TenantSettings.load()
    organisation = bool(
        settings.tenant_name.strip()
        and settings.tenant_name != DEFAULT_NAME
        and settings.support_email
        and settings.terms_text.strip()
    )
    return [
        Item(
            "organisation",
            "Organisation",
            True,
            organisation,
            hint="Name, support email, time zone, currency and terms.",
        ),
        Item(
            "money_and_mail",
            "Payments and email",
            True,
            False,
            available=False,
            hint="Payment provider and sender email. Set up with the booking features.",
        ),
        Item(
            "layout",
            "Rooms and layouts",
            True,
            Layout.objects.filter(accepted_at__isnull=False).exists(),
            hint="Name your rooms and accept at least one prepared layout.",
        ),
        Item(
            "price_templates",
            "Price templates",
            True,
            PriceTier.objects.filter(event__isnull=True).exists(),
            hint="The prices that new events start from.",
        ),
        Item(
            "operations",
            "Staff and entry",
            False,
            User.objects.count() > 1,
            hint="Invite staff and set up scanners.",
        ),
    ]


def is_live() -> bool:
    """True once the tenant has gone live.

    Returns:
        True when go-live has happened.
    """
    return TenantSettings.load().went_live_at is not None


def open_required() -> list[Item]:
    """Required, available steps that are still open.

    Returns:
        The required steps still open.
    """
    return [item for item in checklist() if item.required and item.available and not item.done]


@transaction.atomic
def go_live(user: User) -> TenantSettings:
    """Go live. Refused while a required step is open.

    Args:
        user: The staff user going live.

    Returns:
        The settings, now marked live.
    """
    settings = TenantSettings.load()
    if settings.went_live_at is not None:
        return settings
    open_items = open_required()
    if open_items:
        raise SetupError("Still to do: " + ", ".join(item.label for item in open_items) + ".")
    settings.went_live_at = timezone.now()
    settings.save(update_fields=["went_live_at", "updated_at"])
    record(user, "tenant.went_live", "The tenant went live", settings)
    return settings


@transaction.atomic
def update_settings(user: User, values: dict[str, Any]) -> TenantSettings:
    """Change the organisation's settings. Validated like the admin would.

    Args:
        user: The staff user making the change.
        values: Map of setting name to new value; only editable settings are accepted.

    Returns:
        The settings after the change.
    """
    settings = TenantSettings.load()
    unknown = set(values) - set(EDITABLE_FIELDS)
    if unknown:
        raise SetupError(f"Cannot change: {', '.join(sorted(unknown))}.")
    changed = {}
    for field, value in values.items():
        if getattr(settings, field) != value:
            changed[field] = value
            setattr(settings, field, value)
    if changed:
        try:
            settings.full_clean()
        except ValidationError as error:
            messages = [m for group in error.message_dict.values() for m in group]
            raise SetupError("; ".join(messages)) from error
        settings.save()
        record(
            user,
            "settings.updated",
            "Changed organisation settings",
            settings,
            {"fields": sorted(changed)},
        )
    return settings
