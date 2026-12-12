"""Signed QR tokens.

A token holds the scheme, a key ID and the ticket's identity, plus a signature. Names and other
details stay on the server. Today there is one scheme, HMAC; others (such as Ed25519 for
offline scanning) are added as further entries without changing tickets already issued.
"""

import base64
import hashlib
import hmac
from dataclasses import dataclass
from uuid import UUID

from django.conf import settings

HMAC = "hmac"
PREFIX = "T1"
SIGNATURE_BYTES = 16


@dataclass(frozen=True)
class VerifiedToken:
    """The result of checking a token."""

    scheme: str
    key_id: str
    ticket_id: UUID


def _b64(data: bytes) -> str:
    """Encode bytes as URL-safe base64 without padding.

    Args:
        data: The bytes to encode.

    Returns:
        URL-safe base64 text without padding.
    """
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _sign(key: str, message: str) -> str:
    """Sign a message with HMAC-SHA256 and shorten the result.

    Args:
        key: The secret signing key.
        message: The text to sign.

    Returns:
        A shortened signature as text.
    """
    digest = hmac.new(key.encode(), message.encode(), hashlib.sha256).digest()
    return _b64(digest[:SIGNATURE_BYTES])


def current_key_id() -> str:
    """The key used to sign new tickets: the first one configured.

    Returns:
        The ID of the first configured key.
    """
    return next(iter(settings.TICKET_SIGNING_KEYS))


def sign_ticket(ticket_id: UUID, key_id: str | None = None) -> tuple[str, str, str]:
    """Return ``(token, scheme, key_id)`` for a ticket.

    Args:
        ticket_id: Primary key of the ticket.
        key_id: Key to sign with; defaults to the current key.

    Returns:
        The token, the signing scheme and the key ID.
    """
    key_id = key_id or current_key_id()
    body = f"{PREFIX}.{HMAC}.{key_id}.{ticket_id.hex}"
    return f"{body}.{_sign(settings.TICKET_SIGNING_KEYS[key_id], body)}", HMAC, key_id


def verify_token(token: str) -> VerifiedToken | None:
    """Check a token's signature. Returns None for anything forged, altered or malformed.

    Args:
        token: The token read from a QR code.

    Returns:
        The verified ticket details, or None.
    """
    parts = token.split(".")
    if len(parts) != 5 or parts[0] != PREFIX or parts[1] != HMAC:
        return None
    key = settings.TICKET_SIGNING_KEYS.get(parts[2])
    if key is None:
        return None
    body = ".".join(parts[:4])
    if not hmac.compare_digest(_sign(key, body), parts[4]):
        return None
    try:
        return VerifiedToken(HMAC, parts[2], UUID(hex=parts[3]))
    except ValueError:
        return None
