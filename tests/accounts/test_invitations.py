"""Unit tests for inviting staff and accepting invitations."""

from datetime import UTC, datetime, timedelta

import pytest
from django.core.exceptions import ValidationError
from rest_framework.test import APIClient

from tests.accounts.factories import make_user
from venue_ticketing.access.models import Role
from venue_ticketing.accounts import invitations
from venue_ticketing.accounts.models import Invitation, User

pytestmark = pytest.mark.django_db


def BOX() -> Role:  # noqa: N802
    return Role.objects.get(key="box_office")


def MANAGER() -> Role:  # noqa: N802
    return Role.objects.get(key="manager")


NOW = datetime(2026, 1, 24, 12, 0, tzinfo=UTC)
GOOD_PASSWORD = "a-long-and-unusual-passphrase"


def test_creating_an_invitation_stores_only_a_hash_of_the_token() -> None:
    invitation, token = invitations.create_invitation("New.Person@Example.com", BOX(), now=NOW)

    assert invitation.email == "new.person@example.com"
    assert token not in invitation.token_hash
    assert invitation.expires_at == NOW + timedelta(days=7)
    assert invitation.accepted_at is None
    assert "Invitation for" in str(invitation)


def test_inviting_an_existing_staff_member_is_refused() -> None:
    make_user(email="ana@example.com")
    with pytest.raises(invitations.AlreadyStaffError):
        invitations.create_invitation("ANA@example.com", BOX())


def test_a_new_invitation_withdraws_the_older_unused_one() -> None:
    _, old_token = invitations.create_invitation("new@example.com", BOX(), now=NOW)
    _, new_token = invitations.create_invitation("new@example.com", BOX(), now=NOW)

    assert Invitation.objects.filter(email="new@example.com").count() == 1
    with pytest.raises(invitations.InvalidInvitationError):
        invitations.accept_invitation(old_token, GOOD_PASSWORD, now=NOW)
    assert (
        invitations.accept_invitation(new_token, GOOD_PASSWORD, now=NOW).email == "new@example.com"
    )


def test_accepting_creates_the_user_with_the_chosen_password() -> None:
    _, token = invitations.create_invitation("new@example.com", MANAGER(), name="Nimal", now=NOW)

    user = invitations.accept_invitation(token, GOOD_PASSWORD, now=NOW)

    assert user.check_password(GOOD_PASSWORD)
    assert user.name == "Nimal"
    assert user.second_step_required is True
    assert Invitation.objects.get().accepted_at == NOW


def test_the_person_can_choose_their_own_name() -> None:
    _, token = invitations.create_invitation("new@example.com", BOX(), name="Nimal", now=NOW)
    assert invitations.accept_invitation(token, GOOD_PASSWORD, "Nimal Perera", now=NOW).name == (
        "Nimal Perera"
    )


def test_an_invitation_works_only_once() -> None:
    _, token = invitations.create_invitation("new@example.com", BOX(), now=NOW)
    invitations.accept_invitation(token, GOOD_PASSWORD, now=NOW)

    with pytest.raises(invitations.InvalidInvitationError):
        invitations.accept_invitation(token, GOOD_PASSWORD, now=NOW)
    assert User.objects.count() == 1


def test_an_expired_invitation_is_refused() -> None:
    _, token = invitations.create_invitation("new@example.com", BOX(), now=NOW)
    with pytest.raises(invitations.InvalidInvitationError):
        invitations.accept_invitation(token, GOOD_PASSWORD, now=NOW + timedelta(days=8))


def test_an_unknown_token_is_refused() -> None:
    with pytest.raises(invitations.InvalidInvitationError):
        invitations.accept_invitation("not-a-real-token", GOOD_PASSWORD, now=NOW)


def test_a_weak_password_is_refused_and_the_invitation_stays_usable() -> None:
    _, token = invitations.create_invitation("new@example.com", BOX(), now=NOW)

    with pytest.raises(ValidationError):
        invitations.accept_invitation(token, "12345678", now=NOW)

    assert User.objects.count() == 0
    assert invitations.accept_invitation(token, GOOD_PASSWORD, now=NOW)


def test_an_invitation_for_an_email_that_became_a_user_is_refused() -> None:
    _, token = invitations.create_invitation("new@example.com", BOX(), now=NOW)
    make_user(email="new@example.com")
    with pytest.raises(invitations.InvalidInvitationError):
        invitations.accept_invitation(token, GOOD_PASSWORD, now=NOW)


def test_accepting_through_the_api_creates_the_account() -> None:
    from django.utils import timezone

    _, token = invitations.create_invitation("new@example.com", BOX(), now=timezone.now())

    response = APIClient().post(
        "/api/v1/auth/invitations/accept",
        {"token": token, "password": GOOD_PASSWORD, "name": "Nimal"},
        format="json",
    )

    assert response.status_code == 201
    assert User.objects.get(email="new@example.com").name == "Nimal"


def test_the_api_gives_one_answer_for_any_bad_link() -> None:
    response = APIClient().post(
        "/api/v1/auth/invitations/accept",
        {"token": "nope", "password": GOOD_PASSWORD},
        format="json",
    )
    assert response.status_code == 400
    assert "not valid" in response.json()["detail"]


def test_the_api_explains_a_weak_password() -> None:
    from django.utils import timezone

    _, token = invitations.create_invitation("new@example.com", BOX(), now=timezone.now())
    response = APIClient().post(
        "/api/v1/auth/invitations/accept", {"token": token, "password": "12345678"}, format="json"
    )
    assert response.status_code == 400
    assert response.json()["password"]


def test_the_invitation_endpoint_is_rate_limited() -> None:
    statuses = [
        APIClient()
        .post("/api/v1/auth/invitations/accept", {"token": "x", "password": "y"}, format="json")
        .status_code
        for _ in range(12)
    ]
    assert 429 in statuses
