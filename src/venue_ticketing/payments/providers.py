"""The payment provider interface and the fake provider.

Hosted checkout only: card details never touch our servers. A real provider is one more class
with the same four methods, chosen with ``PAYMENT_PROVIDER``.
"""

import hashlib
import hmac
import json
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from django.conf import settings

SUCCEEDED = "payment.succeeded"
FAILED = "payment.failed"


class ProviderError(Exception):
    """The provider could not be reached or refused the request."""


class InvalidSignatureError(Exception):
    """A notification did not carry a genuine signature."""


@dataclass(frozen=True)
class CheckoutSession:
    """A hosted payment page created at the provider."""

    session_id: str
    url: str


@dataclass(frozen=True)
class ProviderEvent:
    """A verified notification from the provider."""

    event_id: str
    kind: str
    session_id: str
    amount_minor: int
    currency_code: str


class PaymentProvider(Protocol):
    """What every payment provider must do."""

    name: str

    def create_checkout(
        self,
        reference: str,
        amount_minor: int,
        currency_code: str,
        return_url: str,
        expires_at: datetime,
    ) -> CheckoutSession:
        """Create a hosted payment page that stops working at ``expires_at``."""

    def verify_webhook(self, headers: dict[str, str], body: bytes) -> ProviderEvent:
        """Check the signature and return the event, or raise InvalidSignatureError."""

    def refund(self, session_id: str, amount_minor: int) -> str:
        """Return money for a payment. Returns the provider's refund reference."""


class FakeProvider:
    """A provider that runs the whole flow with no outside service. Used in dev and tests."""

    name = "fake"
    SIGNATURE_HEADER = "X-Fake-Signature"

    # Test switches: make the next call fail, as a provider outage would.
    fail_checkout = False
    fail_refund = False

    def _sign(self, body: bytes) -> str:
        return hmac.new(settings.FAKE_PROVIDER_SECRET.encode(), body, hashlib.sha256).hexdigest()

    def create_checkout(
        self,
        reference: str,
        amount_minor: int,
        currency_code: str,
        return_url: str,
        expires_at: datetime,
    ) -> CheckoutSession:
        """Make a session whose page lives in this site's own frontend."""
        if self.fail_checkout:
            raise ProviderError("The payment provider is not answering.")
        session_id = f"fake_{uuid.uuid4().hex}"
        return CheckoutSession(session_id, f"{settings.PUBLIC_BASE_URL}/pay/fake/{session_id}")

    def make_webhook(
        self,
        session_id: str,
        amount_minor: int,
        currency_code: str,
        kind: str = SUCCEEDED,
        event_id: str | None = None,
    ) -> tuple[dict[str, str], bytes]:
        """Build a signed notification, as the provider would send it."""
        body = json.dumps(
            {
                "event_id": event_id or f"evt_{uuid.uuid4().hex}",
                "kind": kind,
                "session_id": session_id,
                "amount_minor": amount_minor,
                "currency_code": currency_code,
            }
        ).encode()
        return {self.SIGNATURE_HEADER: self._sign(body)}, body

    def verify_webhook(self, headers: dict[str, str], body: bytes) -> ProviderEvent:
        """Check the signature, then read the event."""
        given = headers.get(self.SIGNATURE_HEADER, "")
        if not hmac.compare_digest(given, self._sign(body)):
            raise InvalidSignatureError("Bad signature.")
        data = json.loads(body)
        return ProviderEvent(
            data["event_id"],
            data["kind"],
            data["session_id"],
            data["amount_minor"],
            data["currency_code"],
        )

    def refund(self, session_id: str, amount_minor: int) -> str:
        """Pretend to return the money."""
        if self.fail_refund:
            raise ProviderError("Refund failed.")
        return f"refund_{uuid.uuid4().hex}"


_providers: dict[str, PaymentProvider] = {"fake": FakeProvider()}


def get_provider() -> PaymentProvider:
    """The configured provider."""
    return _providers[settings.PAYMENT_PROVIDER]
