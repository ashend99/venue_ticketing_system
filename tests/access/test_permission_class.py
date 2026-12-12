"""Unit tests for the permission check endpoints use."""

import pytest
from rest_framework.response import Response
from rest_framework.test import APIRequestFactory, force_authenticate
from rest_framework.views import APIView

from tests.accounts.factories import make_user
from venue_ticketing.access.permissions import APPROVAL_REQUIRED, has_action

pytestmark = pytest.mark.django_db


class _CancelView(APIView):
    permission_classes = [has_action("order.cancel")]

    def post(self, request):  # type: ignore[no-untyped-def]
        return Response({"done": True})


def _call(user):  # type: ignore[no-untyped-def]
    request = APIRequestFactory().post("/x")
    if user is not None:
        force_authenticate(request, user=user)
    return _CancelView.as_view()(request)


def test_an_allowed_user_goes_ahead() -> None:
    assert _call(make_user("manager")).status_code == 200


def test_a_user_who_needs_approval_gets_a_distinct_refusal() -> None:
    response = _call(make_user("box_office"))
    assert response.status_code == 403
    assert response.data["detail"].code == APPROVAL_REQUIRED


def test_a_user_who_is_not_allowed_is_refused() -> None:
    from venue_ticketing.access.services import set_permissions

    user = make_user("box_office")
    set_permissions(user.role, {"order.cancel": "not_allowed"})
    response = _call(user)
    assert response.status_code == 403
    assert response.data["detail"].code != APPROVAL_REQUIRED


def test_a_signed_out_request_is_refused() -> None:
    assert _call(None).status_code in (401, 403)


def test_the_permission_class_has_a_readable_name() -> None:
    assert "order.cancel" in has_action("order.cancel").__name__
