"""The tenant setup checklist and going live."""

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import models, transaction
from django.utils import timezone

from venue_ticketing.accounts.models import User
from venue_ticketing.audit.services import record
from venue_ticketing.catalog.models import PriceTier
from venue_ticketing.core.models import TenantSettings, TermsVersion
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
    "daily_report_time",
    "daily_report_recipients",
    "entry_opens_minutes",
    "site_cancellation_enabled",
    "site_cancellation_rules",
)


# What each setting is called on screen, so a refusal names the field the person sees.
LABELS = {
    "tenant_name": "Name",
    "support_email": "Support email",
    "terms_text": "Terms and refund conditions",
    "time_zone": "Time zone",
    "currency_code": "Currency",
    "currency_symbol": "Currency symbol",
    "symbol_position": "Symbol position",
    "symbol_space": "Space after the symbol",
    "thousands_separator": "Thousands separator",
    "decimal_separator": "Decimal separator",
    "price_difference_mode": "Price difference",
    "seat_change_hold_minutes": "Minutes a seat change is held",
    "staff_hold_minutes": "Minutes staff can hold seats",
    "staff_hold_max_seats": "Most seats a staff hold can have",
    "ticket_paper_size": "Printed ticket size",
    "daily_report_enabled": "Daily report email",
    "daily_report_time": "Daily report time",
    "daily_report_recipients": "Daily report recipients",
    "entry_opens_minutes": "Minutes before the start that entry opens",
    "site_cancellation_enabled": "Online cancelling",
    "site_cancellation_rules": "Cancellation windows",
}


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
            hint="Add your rooms and confirm at least one layout.",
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


def _coerce(name: str, value: Any) -> Any:
    """Turn a value as sent (often text) into the type the setting needs.

    Args:
        name: The setting name.
        value: The value as sent.

    Returns:
        The value as a bool or int where the setting needs one, otherwise unchanged.
    """
    field = TenantSettings._meta.get_field(name)
    label = LABELS[name]
    if isinstance(field, models.BooleanField):
        if isinstance(value, str) and value.strip().lower() in ("true", "false"):
            return value.strip().lower() == "true"
        if not isinstance(value, bool):
            raise SetupError(f"{label}: choose on or off.")
    elif isinstance(field, models.TimeField):
        # A time of day such as 08:00 or 17:30 (24-hour clock).
        try:
            return datetime.strptime(str(value).strip()[:5], "%H:%M").time()  # noqa: DTZ007 - a time of day has no zone
        except ValueError:
            raise SetupError(f"{label}: enter a time such as 08:00 or 17:30.") from None
    elif isinstance(field, models.IntegerField) and not isinstance(value, int):
        try:
            return int(str(value).strip())
        except ValueError:
            raise SetupError(f"{label}: enter a whole number.") from None
    return value


def _clean_recipients(text: str) -> str:
    """Check a list of email addresses and tidy it to one lower-case address per line.

    Args:
        text: Addresses separated by commas, spaces or new lines.

    Returns:
        The addresses, one per line, without repeats.
    """
    found: list[str] = []
    for part in text.replace(",", " ").split():
        try:
            validate_email(part)
        except ValidationError:
            raise SetupError(
                f"{LABELS['daily_report_recipients']}: {part} is not a valid email address."
            ) from None
        if part.lower() not in found:
            found.append(part.lower())
    return "\n".join(found)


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
    for field, raw in values.items():
        value = _coerce(field, raw)
        if field == "daily_report_recipients":
            value = _clean_recipients(str(value))
        if getattr(settings, field) != value:
            changed[field] = value
            setattr(settings, field, value)
    if "terms_text" in changed:
        # A new version number lets each order show which terms the buyer accepted. Every version
        # is kept, so those words can be read back later.
        current = settings.terms_version
        TermsVersion.objects.get_or_create(
            version=current, defaults={"text": TenantSettings.load().terms_text}
        )
        settings.terms_version = str(int(current) + 1) if current.isdigit() else "1"
        TermsVersion.objects.update_or_create(
            version=settings.terms_version, defaults={"text": changed["terms_text"]}
        )
    if changed:
        try:
            settings.full_clean()
        except ValidationError as error:
            messages = [
                (f"{LABELS.get(key, key)}: {m}" if key in LABELS else m)
                for key, group in error.message_dict.items()
                for m in group
            ]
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
