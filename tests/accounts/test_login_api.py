"""Unit tests for the sign-in endpoints."""

from typing import Any

import pytest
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


def test_wrong_password_and_unknown_email_give_the_same_answer() -> None:
    user = make_user()

    wrong_password = _login(APIClient(), user.email, "nope")
    unknown_email = _login(APIClient(), "nobody@example.com")

    assert wrong_password.status_code == unknown_email.status_code == 401
    assert wrong_password.json() == unknown_email.json()


def test_account_locks_after_repeated_failures_even_for_the_right_password(
    settings: Any,
) -> None:
    settings.AUTH_MAX_FAILED_ATTEMPTS = 3
    user = make_user()
    client = APIClient()

    for _ in range(3):
        assert _login(client, user.email, "wrong").status_code == 401

    locked = _login(client, user.email)
    assert locked.status_code == 401
    assert client.get("/api/v1/auth/me").status_code in (401, 403)


def test_a_successful_login_resets_the_failure_count() -> None:
    user = make_user(failed_login_count=2)
    _login(APIClient(), user.email)
    user.refresh_from_db()
    assert user.failed_login_count == 0


def test_inactive_accounts_cannot_sign_in() -> None:
    user = make_user(is_active=False)
    assert _login(APIClient(), user.email).status_code == 401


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
