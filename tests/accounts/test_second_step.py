"""Unit tests for the second sign-in step (authenticator codes and recovery codes)."""

from datetime import UTC, datetime, timedelta

import pyotp
import pytest

from tests.accounts.factories import make_user
from venue_ticketing.accounts import second_step
from venue_ticketing.accounts.models import RecoveryCode, TotpDevice

pytestmark = pytest.mark.django_db

NOW = datetime(2026, 1, 24, 12, 0, 0, tzinfo=UTC)


def _code(secret: str, at: datetime) -> str:
    return pyotp.TOTP(secret).at(at)


def _enrolled(now: datetime = NOW) -> tuple[object, str]:
    """A user with a confirmed authenticator app. Returns the user and the secret."""
    user = make_user()
    enrolment = second_step.begin_enrolment(user)
    second_step.confirm_enrolment(user, _code(enrolment.secret, now), now)
    return user, enrolment.secret


def test_enrolment_gives_a_secret_and_a_link_with_the_tenant_name() -> None:
    user = make_user(email="ana@example.com")

    enrolment = second_step.begin_enrolment(user)

    assert enrolment.otpauth_uri.startswith("otpauth://totp/")
    assert "ana%40example.com" in enrolment.otpauth_uri
    assert "issuer=My%20organisation" in enrolment.otpauth_uri


def test_the_secret_is_stored_encrypted() -> None:
    user = make_user()
    enrolment = second_step.begin_enrolment(user)

    stored = TotpDevice.objects.get(user=user).secret_encrypted

    assert enrolment.secret not in stored


def test_starting_again_before_confirming_replaces_the_secret() -> None:
    user = make_user()
    first = second_step.begin_enrolment(user)
    second = second_step.begin_enrolment(user)

    assert first.secret != second.secret
    assert TotpDevice.objects.filter(user=user).count() == 1


def test_a_confirmed_device_cannot_be_replaced_by_starting_again() -> None:
    user, _ = _enrolled()
    with pytest.raises(second_step.SecondStepError):
        second_step.begin_enrolment(user)  # type: ignore[arg-type]


def test_confirming_with_a_wrong_code_fails() -> None:
    user = make_user()
    second_step.begin_enrolment(user)
    with pytest.raises(second_step.SecondStepError):
        second_step.confirm_enrolment(user, "000000", NOW)
    assert not second_step.has_confirmed_device(user)


def test_confirming_without_starting_fails() -> None:
    with pytest.raises(second_step.SecondStepError):
        second_step.confirm_enrolment(make_user(), "123456", NOW)


def test_confirming_gives_recovery_codes_stored_only_as_hashes() -> None:
    user = make_user()
    enrolment = second_step.begin_enrolment(user)

    codes = second_step.confirm_enrolment(user, _code(enrolment.secret, NOW), NOW)

    assert len(codes) == 8
    assert len(set(codes)) == 8
    stored = list(RecoveryCode.objects.filter(user=user).values_list("code_hash", flat=True))
    assert len(stored) == 8
    assert not set(codes) & set(stored)
    assert second_step.has_confirmed_device(user)


def test_a_current_code_is_accepted() -> None:
    user, secret = _enrolled()
    later = NOW + timedelta(seconds=90)
    second_step.verify_second_step(user, _code(secret, later), later)  # type: ignore[arg-type]


def test_a_wrong_code_is_rejected() -> None:
    user, _ = _enrolled()
    with pytest.raises(second_step.SecondStepError):
        second_step.verify_second_step(user, "000000", NOW + timedelta(seconds=90))  # type: ignore[arg-type]


def test_a_code_cannot_be_used_twice() -> None:
    user, secret = _enrolled()
    later = NOW + timedelta(seconds=90)
    code = _code(secret, later)
    second_step.verify_second_step(user, code, later)  # type: ignore[arg-type]

    with pytest.raises(second_step.SecondStepError):
        second_step.verify_second_step(user, code, later)  # type: ignore[arg-type]


def test_a_code_from_one_step_earlier_is_accepted_but_two_steps_is_not() -> None:
    user, secret = _enrolled()
    now = NOW + timedelta(seconds=300)

    second_step.verify_second_step(user, _code(secret, now - timedelta(seconds=30)), now)  # type: ignore[arg-type]

    old_user, old_secret = _enrolled()
    with pytest.raises(second_step.SecondStepError):
        second_step.verify_second_step(
            old_user,  # type: ignore[arg-type]
            _code(old_secret, now - timedelta(seconds=90)),
            now,
        )


def test_verifying_without_a_confirmed_device_fails() -> None:
    user = make_user()
    with pytest.raises(second_step.SecondStepError):
        second_step.verify_second_step(user, "123456", NOW)
    second_step.begin_enrolment(user)
    with pytest.raises(second_step.SecondStepError):
        second_step.verify_second_step(user, "123456", NOW)


def test_a_recovery_code_works_once() -> None:
    user = make_user()
    enrolment = second_step.begin_enrolment(user)
    codes = second_step.confirm_enrolment(user, _code(enrolment.secret, NOW), NOW)

    second_step.verify_second_step(user, codes[0].upper(), NOW + timedelta(seconds=300))
    with pytest.raises(second_step.SecondStepError):
        second_step.verify_second_step(user, codes[0], NOW + timedelta(seconds=300))
    second_step.verify_second_step(user, codes[1], NOW + timedelta(seconds=300))


def test_recovery_codes_are_replaced_not_added_to() -> None:
    user, _ = _enrolled()
    assert RecoveryCode.objects.filter(user=user).count() == 8


def test_devices_and_recovery_codes_have_readable_names() -> None:
    user, _ = _enrolled()
    assert "Authenticator for" in str(TotpDevice.objects.get(user=user))
    assert "Recovery code for" in str(RecoveryCode.objects.filter(user=user).first())
