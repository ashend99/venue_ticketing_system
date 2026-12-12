"""The second sign-in step: one-time codes from an authenticator app, plus recovery codes."""

import hashlib
import secrets
from dataclasses import dataclass
from datetime import datetime

import pyotp
from cryptography.fernet import Fernet
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from venue_ticketing.core.models import TenantSettings

from .models import RecoveryCode, TotpDevice, User

TOTP_INTERVAL = 30  # seconds a code is valid for, as authenticator apps expect


class SecondStepError(Exception):
    """The code was wrong, already used, or the enrolment is in the wrong state."""


@dataclass(frozen=True)
class Enrolment:
    """What the user needs in order to add the account to an authenticator app."""

    secret: str
    otpauth_uri: str


def _fernet() -> Fernet:
    """Build the cipher from the configured encryption key.

    Returns:
        The cipher that protects authenticator secrets.
    """
    return Fernet(settings.TOTP_ENCRYPTION_KEY.encode())


def _secret_of(device: TotpDevice) -> str:
    """Decrypt a device's stored secret.

    Args:
        device: The authenticator device.

    Returns:
        The plain authenticator secret.
    """
    return _fernet().decrypt(device.secret_encrypted.encode()).decode()


def _hash_code(code: str) -> str:
    """Hash a recovery code. They are long random values, so a plain SHA-256 is enough.

    Args:
        code: The plain recovery code.

    Returns:
        The SHA-256 hash that is stored.
    """
    return hashlib.sha256(code.strip().lower().replace("-", "").encode()).hexdigest()


def has_confirmed_device(user: User) -> bool:
    """Return True when the user has finished setting up an authenticator app.

    Args:
        user: The staff user concerned.

    Returns:
        True when a confirmed device exists.
    """
    device = TotpDevice.objects.filter(user=user).first()
    return device is not None and device.is_confirmed


def begin_enrolment(user: User) -> Enrolment:
    """Start (or restart) setting up an authenticator app and return the secret to show.

    A confirmed device is never replaced here: changing it needs a separate, signed-in step.

    Args:
        user: The staff user concerned.

    Returns:
        The new secret and the link for the authenticator app.
    """
    existing = TotpDevice.objects.filter(user=user).first()
    if existing is not None and existing.is_confirmed:
        raise SecondStepError("An authenticator app is already set up.")

    secret = pyotp.random_base32()
    encrypted = _fernet().encrypt(secret.encode()).decode()
    TotpDevice.objects.update_or_create(user=user, defaults={"secret_encrypted": encrypted})
    issuer = TenantSettings.load().tenant_name
    uri = pyotp.TOTP(secret, interval=TOTP_INTERVAL).provisioning_uri(
        name=user.email, issuer_name=issuer
    )
    return Enrolment(secret=secret, otpauth_uri=uri)


def _check_totp(device: TotpDevice, code: str, now: datetime) -> bool:
    """Check a code against the device and refuse a code from a step already used.

    Args:
        device: The authenticator device to check against.
        code: The code the user typed.
        now: The current time; passed in by tests, otherwise read from the clock.

    Returns:
        True when the code is right and not a repeat.
    """
    totp = pyotp.TOTP(_secret_of(device), interval=TOTP_INTERVAL)
    code = code.strip().replace(" ", "")
    # Accept the current step and one either side, to allow for slightly wrong clocks.
    current_step = int(now.timestamp()) // TOTP_INTERVAL
    for step in (current_step, current_step - 1, current_step + 1):
        if device.last_used_step is not None and step <= device.last_used_step:
            continue
        if secrets.compare_digest(totp.at(step * TOTP_INTERVAL), code):
            device.last_used_step = step
            device.save(update_fields=["last_used_step", "updated_at"])
            return True
    return False


def _new_recovery_codes(user: User) -> list[str]:
    """Replace the user's recovery codes with fresh ones and return them (shown once).

    Args:
        user: The staff user concerned.

    Returns:
        The plain codes, to show once.
    """
    RecoveryCode.objects.filter(user=user).delete()
    codes = []
    for _ in range(settings.RECOVERY_CODE_COUNT):
        raw = secrets.token_hex(5)  # 10 characters
        codes.append(f"{raw[:5]}-{raw[5:]}")
    RecoveryCode.objects.bulk_create(
        [RecoveryCode(user=user, code_hash=_hash_code(code)) for code in codes]
    )
    return codes


@transaction.atomic
def confirm_enrolment(user: User, code: str, now: datetime | None = None) -> list[str]:
    """Finish setting up the app with a first valid code. Returns the recovery codes, once.

    Args:
        user: The staff user concerned.
        code: The code the user typed.
        now: The current time; passed in by tests, otherwise read from the clock.

    Returns:
        The plain recovery codes, shown once.
    """
    moment = now or timezone.now()
    device = TotpDevice.objects.select_for_update().filter(user=user).first()
    if device is None or device.is_confirmed:
        raise SecondStepError("There is no pending authenticator setup.")
    if not _check_totp(device, code, moment):
        raise SecondStepError("That code is not correct.")
    device.confirmed_at = moment
    device.save(update_fields=["confirmed_at", "updated_at"])
    return _new_recovery_codes(user)


@transaction.atomic
def verify_second_step(user: User, code: str, now: datetime | None = None) -> None:
    """Accept a one-time code or an unused recovery code, or raise ``SecondStepError``.

    Args:
        user: The staff user concerned.
        code: The code the user typed.
        now: The current time; passed in by tests, otherwise read from the clock.
    """
    moment = now or timezone.now()
    device = TotpDevice.objects.select_for_update().filter(user=user).first()
    if device is None or not device.is_confirmed:
        raise SecondStepError("No authenticator app is set up.")
    if _check_totp(device, code, moment):
        return
    recovery = RecoveryCode.objects.select_for_update().filter(
        user=user, code_hash=_hash_code(code), used_at__isnull=True
    )
    used = recovery.first()
    if used is None:
        raise SecondStepError("That code is not correct.")
    used.used_at = moment
    used.save(update_fields=["used_at", "updated_at"])
