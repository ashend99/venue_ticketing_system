"""Unit tests for the second-step endpoints."""

import time
from datetime import timedelta
from typing import Any

import pyotp
import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from tests.accounts.factories import DEFAULT_PASSWORD, make_user
from venue_ticketing.accounts import second_step
from venue_ticketing.accounts.models import User
from venue_ticketing.accounts.views import PENDING_TIME_KEY

pytestmark = pytest.mark.django_db

BASE = "/api/v1/auth"


def _password_login(client: APIClient, user: User) -> Any:
    return client.post(
        f"{BASE}/login", {"email": user.email, "password": DEFAULT_PASSWORD}, format="json"
    )


def _enrolled_manager() -> tuple[User, str]:
    """A user who must use the second step and has set up the app."""
    user = make_user("manager")
    enrolment = second_step.begin_enrolment(user)
    second_step.confirm_enrolment(user, pyotp.TOTP(enrolment.secret).now())
    return user, enrolment.secret


def _signed_out(client: APIClient) -> bool:
    return client.get(f"{BASE}/me").status_code in (401, 403)


def test_password_alone_does_not_sign_in_when_a_second_step_is_required() -> None:
    user, _ = _enrolled_manager()
    client = APIClient()

    response = _password_login(client, user)

    assert response.json() == {"status": "second_step_required"}
    assert _signed_out(client)


def test_the_right_code_completes_sign_in() -> None:
    user, secret = _enrolled_manager()
    client = APIClient()
    _password_login(client, user)
    # The code used while enrolling belongs to this step already, so use the next one.
    code = pyotp.TOTP(secret).at(time.time() + 30)

    response = client.post(f"{BASE}/second-step", {"code": code}, format="json")

    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert client.get(f"{BASE}/me").json()["email"] == user.email


def test_a_wrong_code_is_rejected_and_counts_as_a_failure() -> None:
    user, _ = _enrolled_manager()
    client = APIClient()
    _password_login(client, user)

    response = client.post(f"{BASE}/second-step", {"code": "000000"}, format="json")

    assert response.status_code == 401
    assert _signed_out(client)
    user.refresh_from_db()
    assert user.failed_login_count == 1


def test_repeated_wrong_codes_lock_the_account(settings: Any) -> None:
    settings.AUTH_MAX_FAILED_ATTEMPTS = 3
    user, _ = _enrolled_manager()
    client = APIClient()
    _password_login(client, user)

    for _ in range(3):
        client.post(f"{BASE}/second-step", {"code": "000000"}, format="json")

    user.refresh_from_db()
    assert user.is_locked()
    assert _password_login(APIClient(), user).status_code == 401


def test_the_second_step_needs_a_password_check_first() -> None:
    response = APIClient().post(f"{BASE}/second-step", {"code": "123456"}, format="json")
    assert response.status_code == 401


def test_the_pending_password_check_expires() -> None:
    user, secret = _enrolled_manager()
    client = APIClient()
    _password_login(client, user)
    session = client.session
    session[PENDING_TIME_KEY] = session[PENDING_TIME_KEY] - 3600
    session.save()

    response = client.post(f"{BASE}/second-step", {"code": pyotp.TOTP(secret).now()}, format="json")

    assert response.status_code == 401
    assert _signed_out(client)


def test_a_recovery_code_signs_in_once() -> None:
    user = make_user("manager")
    enrolment = second_step.begin_enrolment(user)
    codes = second_step.confirm_enrolment(user, pyotp.TOTP(enrolment.secret).now())

    first = APIClient()
    _password_login(first, user)
    assert first.post(f"{BASE}/second-step", {"code": codes[0]}, format="json").status_code == 200

    second = APIClient()
    _password_login(second, user)
    assert second.post(f"{BASE}/second-step", {"code": codes[0]}, format="json").status_code == 401


def test_a_user_who_must_enrol_is_told_so_and_can_set_up_and_sign_in() -> None:
    user = make_user("manager")
    client = APIClient()

    login = _password_login(client, user)
    assert login.json() == {"status": "enrolment_required"}
    assert _signed_out(client)

    setup = client.post(f"{BASE}/totp/setup")
    assert setup.status_code == 200
    secret = setup.json()["secret"]
    assert setup.json()["otpauth_uri"].startswith("otpauth://")

    confirm = client.post(f"{BASE}/totp/confirm", {"code": pyotp.TOTP(secret).now()}, format="json")
    assert confirm.status_code == 200
    assert len(confirm.json()["recovery_codes"]) == 8
    assert confirm.json()["user"]["email"] == user.email
    assert client.get(f"{BASE}/me").status_code == 200


def test_setup_and_confirm_need_a_password_check_or_a_session() -> None:
    client = APIClient()
    assert client.post(f"{BASE}/totp/setup").status_code == 401
    assert client.post(f"{BASE}/totp/confirm", {"code": "123456"}, format="json").status_code == 401


def test_confirming_with_a_wrong_code_fails_and_signs_nobody_in() -> None:
    user = make_user("manager")
    client = APIClient()
    _password_login(client, user)
    client.post(f"{BASE}/totp/setup")

    response = client.post(f"{BASE}/totp/confirm", {"code": "000000"}, format="json")

    assert response.status_code == 400
    assert _signed_out(client)


def test_a_signed_in_user_can_add_the_second_step_voluntarily() -> None:
    user = make_user()  # second step optional, e.g. box office
    client = APIClient()
    _password_login(client, user)

    secret = client.post(f"{BASE}/totp/setup").json()["secret"]
    confirm = client.post(f"{BASE}/totp/confirm", {"code": pyotp.TOTP(secret).now()}, format="json")

    assert confirm.status_code == 200
    assert "user" not in confirm.json()  # already signed in
    assert client.post(f"{BASE}/totp/setup").status_code == 409  # cannot be replaced this way


def test_the_second_step_is_rate_limited() -> None:
    codes = [
        APIClient().post(f"{BASE}/second-step", {"code": "1"}, format="json").status_code
        for _ in range(12)
    ]
    assert 429 in codes


def test_a_locked_account_cannot_finish_the_second_step() -> None:
    user, secret = _enrolled_manager()
    client = APIClient()
    _password_login(client, user)
    user.locked_until = timezone.now() + timedelta(hours=1)
    user.save()

    response = client.post(
        f"{BASE}/second-step", {"code": pyotp.TOTP(secret).at(time.time() + 30)}, format="json"
    )

    assert response.status_code == 401
    assert response.json()["code"] == "locked"
    assert "locked for" in response.json()["detail"]
    assert _signed_out(client)


def test_a_user_who_set_up_the_app_voluntarily_must_then_use_it() -> None:
    user = make_user("box_office")  # the role does not demand a second step
    enrolment = second_step.begin_enrolment(user)
    second_step.confirm_enrolment(user, pyotp.TOTP(enrolment.secret).now())

    response = _password_login(APIClient(), user)

    assert response.json() == {"status": "second_step_required"}
