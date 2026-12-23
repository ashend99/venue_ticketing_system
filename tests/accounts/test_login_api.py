"""Unit tests for the sign-in endpoints."""

from datetime import timedelta
from typing import Any

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from tests.accounts.factories import DEFAULT_PASSWORD, make_user
from venue_ticketing.accounts.models import User

pytestmark = pytest.mark.django_db

LOGIN = "/api/v1/auth/login"


def _login(client: APIClient, email: str, password: str = DEFAULT_PASSWORD) -> Any:
    return client.post(LOGIN, {"email": email, "password": password}, format="json")


def test_login_with_the_right_password_signs_in() -> None:
    user = make_user()
    client = APIClient()

    response = _login(client, user.email)

    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert client.get("/api/v1/auth/me").json()["email"] == user.email


def test_email_is_matched_ignoring_case_and_spaces() -> None:
    user = make_user(email="ana@example.com")
    response = _login(APIClient(), "  ANA@example.com ")
    assert response.status_code == 200
    assert user.pk


def test_the_answer_says_whether_the_email_or_the_password_was_wrong() -> None:
    user = make_user()

    wrong_password = _login(APIClient(), user.email, "nope")
    unknown_email = _login(APIClient(), "nobody@example.com")

    assert wrong_password.status_code == unknown_email.status_code == 401
    assert unknown_email.json()["code"] == "unknown_email"
    assert wrong_password.json()["code"] == "wrong_password"
    assert wrong_password.json()["attempts_left"] == 4
    assert "4 tries left" in wrong_password.json()["detail"]


def test_the_last_try_says_one_try_is_left(settings: Any) -> None:
    settings.AUTH_MAX_FAILED_ATTEMPTS = 2
    user = make_user()

    answer = _login(APIClient(), user.email, "nope").json()

    assert answer["attempts_left"] == 1
    assert "1 try left" in answer["detail"]


def test_a_locked_account_says_how_long_is_left(settings: Any) -> None:
    settings.AUTH_MAX_FAILED_ATTEMPTS = 3
    settings.AUTH_LOCKOUT_MINUTES = 15
    user = make_user()
    client = APIClient()

    answers = [_login(client, user.email, "wrong").json() for _ in range(3)]
    # The attempt that uses the last try already tells the person the account is locked.
    assert answers[-1]["code"] == "locked"
    assert answers[-1]["retry_after_seconds"] == 15 * 60
    assert "15 minutes" in answers[-1]["detail"]

    # Even the right password is refused, with the time that is left.
    later = _login(client, user.email).json()
    assert later["code"] == "locked"
    assert 0 < later["retry_after_seconds"] <= 15 * 60
    user.refresh_from_db()
    user.locked_until = timezone.now() + timedelta(seconds=30)
    user.save()
    assert "1 minute." in _login(client, user.email).json()["detail"]


def test_a_successful_login_resets_the_failure_count() -> None:
    user = make_user(failed_login_count=2)
    _login(APIClient(), user.email)
    user.refresh_from_db()
    assert user.failed_login_count == 0


def test_inactive_accounts_cannot_sign_in() -> None:
    user = make_user(is_active=False)
    answer = _login(APIClient(), user.email)
    assert answer.status_code == 401
    assert answer.json()["code"] == "inactive"


def test_accounts_needing_a_second_step_are_not_signed_in_by_the_password_alone() -> None:
    # No authenticator app yet, so the user is told to set one up. Either way: not signed in.
    user = make_user("manager")
    client = APIClient()

    response = _login(client, user.email)

    assert response.json() == {"status": "enrolment_required"}
    assert client.get("/api/v1/auth/me").status_code in (401, 403)


def test_login_is_rate_limited() -> None:
    client = APIClient()
    codes = [_login(client, "nobody@example.com", "x").status_code for _ in range(12)]
    assert 429 in codes


def test_login_rejects_malformed_requests() -> None:
    assert APIClient().post(LOGIN, {"email": "not-an-email"}, format="json").status_code == 400


def test_me_and_logout_need_a_signed_in_user() -> None:
    client = APIClient()
    assert client.get("/api/v1/auth/me").status_code in (401, 403)
    assert client.post("/api/v1/auth/logout").status_code in (401, 403)


def test_logout_ends_the_session() -> None:
    user = make_user()
    client = APIClient()
    _login(client, user.email)

    assert client.post("/api/v1/auth/logout").status_code == 204
    assert client.get("/api/v1/auth/me").status_code in (401, 403)


def test_csrf_endpoint_sets_the_cookie() -> None:
    response = APIClient().get("/api/v1/auth/csrf")
    assert response.status_code == 204
    assert "csrftoken" in response.cookies


def test_session_cookie_is_not_readable_by_scripts() -> None:
    user = make_user()
    response = _login(APIClient(), user.email)
    assert response.cookies["sessionid"]["httponly"]
    assert User.objects.count() == 1


def test_the_second_step_can_be_switched_off_for_local_development(settings: Any) -> None:
    settings.SECOND_STEP_ENABLED = False
    user = make_user("manager")
    client = APIClient()

    response = _login(client, user.email)

    assert response.json()["status"] == "ok"
    assert client.get("/api/v1/auth/me").status_code == 200


def test_every_request_renews_the_session_so_active_staff_stay_signed_in(settings: Any) -> None:
    user = make_user()
    client = APIClient()
    _login(client, user.email)

    first = client.get("/api/v1/auth/me")

    # The session cookie is sent again with a fresh 8 hour life on each request.
    assert settings.SESSION_SAVE_EVERY_REQUEST is True
    assert first.cookies["sessionid"]["max-age"] == settings.SESSION_COOKIE_AGE
