"""Scanner devices and entry checks.

A device is paired once with a one-time code from the admin panel and gets its own revocable
token, which can only call the scan endpoints. A ticket is admitted by one conditional update, so
two scanners reading the same ticket at the same moment cannot both admit it. Every redeem
attempt, accepted or refused, is written to the scan log.
"""

import hashlib
import secrets
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from django.db import transaction
from django.db.models import Q

from venue_ticketing.accounts.models import User
from venue_ticketing.audit.services import record
from venue_ticketing.catalog.models import Occurrence
from venue_ticketing.catalog.services import db_now
from venue_ticketing.core.models import TenantSettings
from venue_ticketing.events.services import emit

from .models import PairingCode, ScanLog, ScannerDevice, Ticket
from .signing import verify_token

PAIRING_MINUTES = 10
# No look-alike characters (0/O, 1/I/L), so a code read aloud or off a screen is not mistyped.
_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
CODE_LENGTH = 8

UNKNOWN = "unknown"
WRONG_SHOWING = "wrong_showing"
SHOWING_STOPPED = "showing_stopped"
ENTRY_NOT_OPEN = "entry_not_open"
ENTRY_CLOSED = "entry_closed"
VOID = "void"
ALREADY_USED = "already_used"

MESSAGES = {
    UNKNOWN: "Not a valid ticket.",
    WRONG_SHOWING: "This ticket is for a different showing.",
    SHOWING_STOPPED: "This showing is cancelled or postponed.",
    ENTRY_NOT_OPEN: "Entry is not open yet.",
    ENTRY_CLOSED: "Entry has closed.",
    VOID: "This ticket was cancelled or replaced.",
    ALREADY_USED: "This ticket was already used.",
}


class ScanError(Exception):
    """A scanner or manual-entry request the rules refuse."""

    def __init__(self, code: str, detail: str, status: int = 400) -> None:
        """Keep the machine code, the message for the screen and the HTTP status.

        Args:
            code: Short machine-readable reason.
            detail: Plain sentence the screen can show.
            status: HTTP status to answer with.
        """
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.status = status


def _hash(value: str) -> str:
    """Hash a code or token; only hashes are stored.

    Args:
        value: The plain code or token.

    Returns:
        Its hex SHA-256 digest.
    """
    return hashlib.sha256(value.encode()).hexdigest()


def _normal(code: str) -> str:
    """Make a typed pairing code comparable: upper case, without spaces or dashes.

    Args:
        code: What was typed.

    Returns:
        The cleaned code.
    """
    return "".join(ch for ch in code.upper() if ch.isalnum())


# ---- pairing ------------------------------------------------------------------------------------


@transaction.atomic
def create_pairing_code(
    user: User, device_name: str, now: datetime | None = None
) -> dict[str, Any]:
    """Make a one-time code for pairing a scanner. It works once and runs out in 10 minutes.

    Args:
        user: The staff user creating it (recorded in the audit log).
        device_name: What staff call the device, such as "Main door".
        now: Current time; passed in by tests, otherwise read from the database clock.

    Returns:
        The plain code (shown once, never stored) and when it runs out.
    """
    now = now or db_now()
    name = device_name.strip()
    if not name:
        raise ScanError("name_required", "Give the scanner a name.")
    code = "".join(secrets.choice(_ALPHABET) for _ in range(CODE_LENGTH))
    expires = now + timedelta(minutes=PAIRING_MINUTES)
    pairing = PairingCode.objects.create(
        code_hash=_hash(code), device_name=name, expires_at=expires, created_by=user
    )
    record(user, "scanner.pairing_code", f"Made a pairing code for {name}", pairing)
    return {"code": f"{code[:4]}-{code[4:]}", "device_name": name, "expires_at": expires}


@transaction.atomic
def pair(code: str, now: datetime | None = None) -> dict[str, str]:
    """Swap a pairing code for a device token. The code is used up by one conditional update.

    Args:
        code: The code typed or scanned on the device.
        now: Current time; passed in by tests, otherwise read from the database clock.

    Returns:
        The device's name and its token. The token is shown once and only its hash is kept.
    """
    now = now or db_now()
    pairing = PairingCode.objects.filter(code_hash=_hash(_normal(code))).first()
    if pairing is None or pairing.used_at is not None or pairing.expires_at <= now:
        raise ScanError("code_invalid", "That code is not valid. Ask for a new one.", 400)
    # Two devices entering the same code at once: only one update changes a row.
    won = PairingCode.objects.filter(pk=pairing.pk, used_at__isnull=True).update(used_at=now)
    if won != 1:  # pragma: no cover - needs two requests at the same instant
        raise ScanError("code_invalid", "That code is not valid. Ask for a new one.", 400)
    token = secrets.token_urlsafe(32)
    device = ScannerDevice.objects.create(
        name=pairing.device_name, token_hash=_hash(token), paired_at=now
    )
    record(None, "scanner.paired", f"Scanner {device.name} was paired", device)
    return {"name": device.name, "token": token}


def device_for_token(token: str, now: datetime | None = None) -> ScannerDevice | None:
    """The device a token belongs to, or None when it is unknown or revoked. Checked per request.

    Args:
        token: The device token from the request header.
        now: Current time; passed in by tests, otherwise read from the database clock.

    Returns:
        The active device, or None.
    """
    device = ScannerDevice.objects.filter(token_hash=_hash(token), revoked_at__isnull=True).first()
    if device is not None:
        ScannerDevice.objects.filter(pk=device.pk).update(last_seen_at=now or db_now())
    return device


@transaction.atomic
def revoke(user: User, device_id: UUID, now: datetime | None = None) -> ScannerDevice:
    """Stop a device from scanning, at once.

    Args:
        user: The staff user revoking (recorded in the audit log).
        device_id: Primary key of the device.
        now: Current time; passed in by tests, otherwise read from the database clock.

    Returns:
        The revoked device.
    """
    device = ScannerDevice.objects.select_for_update().filter(pk=device_id).first()
    if device is None:
        raise ScanError("not_found", "We could not find that scanner.", 404)
    if device.revoked_at is None:
        device.revoked_at = now or db_now()
        device.revoked_by = user
        device.save(update_fields=["revoked_at", "revoked_by", "updated_at"])
        record(user, "scanner.revoked", f"Revoked scanner {device.name}", device)
    return device


def device_data(device: ScannerDevice) -> dict[str, Any]:
    """A device for the Scanners screen.

    Args:
        device: The scanner device.

    Returns:
        A dict with its name, pairing and last-seen times and whether it is revoked.
    """
    return {
        "id": str(device.pk),
        "name": device.name,
        "paired_at": device.paired_at,
        "last_seen_at": device.last_seen_at,
        "revoked_at": device.revoked_at,
    }


# ---- scanning -----------------------------------------------------------------------------------


def entry_window(occurrence: Occurrence) -> tuple[datetime, datetime]:
    """When people may be let in: a while before the start (a tenant setting) until the end.

    Args:
        occurrence: The showing.

    Returns:
        When entry opens and closes.
    """
    opens = occurrence.starts_at - timedelta(minutes=TenantSettings.load().entry_opens_minutes)
    return opens, occurrence.ends_at


def showings_for_scanner(now: datetime | None = None) -> list[dict[str, Any]]:
    """The list on the scanner: showings whose entry is open, or opens within the day.

    Args:
        now: Current time; passed in by tests, otherwise read from the database clock.

    Returns:
        Showings soonest first, so the next one can be chosen without searching.
    """
    now = now or db_now()
    rows = (
        Occurrence.objects.filter(
            status__in=[Occurrence.PUBLISHED, Occurrence.PAUSED],
            ends_at__gte=now,
            starts_at__lte=now + timedelta(hours=24),
        )
        .select_related("event", "room__location")
        .order_by("starts_at")
    )
    return [
        {
            "id": str(o.pk),
            "event": o.event.name,
            "room": o.room.name,
            "location": o.room.location.name,
            "starts_at": o.starts_at,
            "ends_at": o.ends_at,
        }
        for o in rows
    ]


def _refuse(
    reason: str, ticket: Ticket | None = None, extra: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Build a refused answer.

    Args:
        reason: One of the reason codes.
        ticket: The ticket concerned, when the token was genuine.
        extra: Further details for the screen, such as when it was used.

    Returns:
        The answer for the scanner.
    """
    answer: dict[str, Any] = {
        "result": ScanLog.REFUSED,
        "reason": reason,
        "message": MESSAGES[reason],
    }
    if ticket is not None:
        answer["seat_key"] = ticket.seat_key
        answer["event"] = ticket.occurrence.event.name
        answer["starts_at"] = ticket.occurrence.starts_at
    answer.update(extra or {})
    return answer


def _check(
    occurrence: Occurrence, token: str, now: datetime
) -> tuple[Ticket | None, dict[str, Any] | None]:
    """Run the entry checks in order, without changing anything.

    Args:
        occurrence: The showing the scanner is set to.
        token: The code read from the ticket.
        now: Current time.

    Returns:
        The ticket (None when the code is not genuine) and a refusal, or None when it can enter.
    """
    verified = verify_token(token)
    if verified is None:
        return None, _refuse(UNKNOWN)
    ticket = (
        Ticket.objects.select_related("occurrence__event", "used_device")
        .filter(pk=verified.ticket_id, token=token)
        .first()
    )
    if ticket is None:
        return None, _refuse(UNKNOWN)
    if ticket.occurrence_id != occurrence.pk:
        return ticket, _refuse(WRONG_SHOWING, ticket, {"room": ticket.occurrence.room.name})
    if occurrence.status not in (Occurrence.PUBLISHED, Occurrence.PAUSED):
        return ticket, _refuse(SHOWING_STOPPED, ticket)
    opens, closes = entry_window(occurrence)
    if now < opens:
        return ticket, _refuse(ENTRY_NOT_OPEN, ticket, {"opens_at": opens})
    if now > closes:
        return ticket, _refuse(ENTRY_CLOSED, ticket, {"closed_at": closes})
    if ticket.status == Ticket.VOID:
        return ticket, _refuse(VOID, ticket)
    if ticket.status == Ticket.USED:
        return ticket, _refuse(ALREADY_USED, ticket, _used_details(ticket))
    return ticket, None


def _used_details(ticket: Ticket) -> dict[str, Any]:
    """When and where a used ticket was first scanned.

    Args:
        ticket: The used ticket.

    Returns:
        The first use time and the device name or "by hand".
    """
    where = ticket.used_device.name if ticket.used_device else "by hand"
    return {"used_at": ticket.used_at, "used_where": where}


def _occurrence(occurrence_id: UUID) -> Occurrence:
    """Load the showing the scanner is set to.

    Args:
        occurrence_id: Primary key of the showing.

    Returns:
        The showing, with its room and event.
    """
    occurrence = (
        Occurrence.objects.select_related("event", "room")
        .filter(pk=occurrence_id)
        .exclude(status=Occurrence.DRAFT)
        .first()
    )
    if occurrence is None:
        raise ScanError("not_found", "We could not find that showing.", 404)
    return occurrence


def validate(occurrence_id: UUID, token: str, now: datetime | None = None) -> dict[str, Any]:
    """Check a code without using it. Nothing is changed or logged.

    Args:
        occurrence_id: The showing the scanner is set to.
        token: The code read from the ticket.
        now: Current time; passed in by tests, otherwise read from the database clock.

    Returns:
        "accepted" with the seat if it could enter now, otherwise "refused" with the reason.
    """
    now = now or db_now()
    ticket, refusal = _check(_occurrence(occurrence_id), token, now)
    if refusal is not None or ticket is None:
        return refusal or _refuse(UNKNOWN)
    return {"result": ScanLog.ACCEPTED, "seat_key": ticket.seat_key}


@transaction.atomic
def redeem(
    device: ScannerDevice, occurrence_id: UUID, token: str, now: datetime | None = None
) -> dict[str, Any]:
    """Admit a ticket once, and log the attempt either way.

    Args:
        device: The paired scanner making the request.
        occurrence_id: The showing the scanner is set to.
        token: The code read from the ticket.
        now: Current time; passed in by tests, otherwise read from the database clock.

    Returns:
        "accepted" with the seat, or "refused" with the reason and its details.
    """
    now = now or db_now()
    occurrence = _occurrence(occurrence_id)
    ticket, answer = _check(occurrence, token, now)
    if answer is None and ticket is not None:
        # The single conditional update decides who is admitted. If another scanner got there
        # first this changes no row, and the ticket is reported as used by that scan.
        changed = Ticket.objects.filter(pk=ticket.pk, status=Ticket.VALID).update(
            status=Ticket.USED, used_at=now, used_device=device
        )
        if changed == 1:
            emit(
                "ticket.scanned", {"ticket_id": str(ticket.pk), "occurrence_id": str(occurrence.pk)}
            )
            answer = {
                "result": ScanLog.ACCEPTED,
                "seat_key": ticket.seat_key,
                "event": occurrence.event.name,
                "starts_at": occurrence.starts_at,
            }
        else:  # pragma: no cover - needs two scanners at the same instant
            ticket.refresh_from_db()
            answer = _refuse(ALREADY_USED, ticket, _used_details(ticket))
    answer = answer or _refuse(UNKNOWN)
    ScanLog.objects.create(
        device=device,
        ticket=ticket,
        occurrence=occurrence,
        result=answer["result"],
        reason=answer.get("reason", ""),
    )
    return answer


# ---- admitting by hand --------------------------------------------------------------------------


def find_tickets(query: str) -> list[dict[str, Any]]:
    """Look up tickets by order reference, email or name, for manual admission.

    Args:
        query: What staff typed: part of an email or name, or an order reference.

    Returns:
        Up to 30 matching tickets that are valid or already used.
    """
    text = query.strip()
    if not text:
        return []
    rows = (
        Ticket.objects.filter(status__in=[Ticket.VALID, Ticket.USED])
        .filter(
            Q(order_item__order__reference__iexact=text)
            | Q(order_item__order__contact__email__icontains=text)
            | Q(order_item__order__contact__name__icontains=text)
            | Q(order_item__order__holder_name__icontains=text)
        )
        .select_related("occurrence__event", "order_item__order", "used_device")
        .order_by("occurrence__starts_at", "seat_key")[:30]
    )
    return [
        {
            "id": str(t.pk),
            "seat_key": t.seat_key,
            "status": t.status,
            "event": t.occurrence.event.name,
            "starts_at": t.occurrence.starts_at,
            "order_reference": t.order_item.order.reference,
            "used_at": t.used_at,
        }
        for t in rows
    ]


@transaction.atomic
def admit_manually(
    user: User, ticket_id: UUID, reason: str, now: datetime | None = None
) -> dict[str, Any]:
    """Let someone in by hand, with a reason. It uses the ticket up like a scan does.

    Args:
        user: The staff user admitting (recorded in the audit log and the scan log).
        ticket_id: Primary key of the ticket.
        reason: Why it was done by hand; required.
        now: Current time; passed in by tests, otherwise read from the database clock.

    Returns:
        The admitted ticket's seat and showing.
    """
    now = now or db_now()
    if not reason.strip():
        raise ScanError("reason_required", "Say why you are admitting by hand.")
    ticket = (
        Ticket.objects.select_for_update(of=("self",))
        .select_related("occurrence__event", "used_device")
        .filter(pk=ticket_id)
        .first()
    )
    if ticket is None:
        raise ScanError("not_found", "We could not find that ticket.", 404)
    if ticket.status == Ticket.VOID:
        raise ScanError(VOID, MESSAGES[VOID], 409)
    if ticket.status == Ticket.USED:
        raise ScanError(ALREADY_USED, MESSAGES[ALREADY_USED], 409)
    if ticket.occurrence.status not in (Occurrence.PUBLISHED, Occurrence.PAUSED):
        raise ScanError(SHOWING_STOPPED, MESSAGES[SHOWING_STOPPED], 409)
    ticket.status = Ticket.USED
    ticket.used_at = now
    ticket.used_manually_by = user
    ticket.save(update_fields=["status", "used_at", "used_manually_by", "updated_at"])
    ScanLog.objects.create(
        staff=user,
        ticket=ticket,
        occurrence=ticket.occurrence,
        result=ScanLog.ACCEPTED,
        manual_reason=reason.strip(),
    )
    emit(
        "ticket.scanned",
        {"ticket_id": str(ticket.pk), "occurrence_id": str(ticket.occurrence_id), "manual": True},
    )
    record(
        user,
        "ticket.admitted_manually",
        f"Admitted seat {ticket.seat_key} by hand: {reason.strip()}",
        ticket,
    )
    return {
        "seat_key": ticket.seat_key,
        "event": ticket.occurrence.event.name,
        "starts_at": ticket.occurrence.starts_at,
    }
