"""Endpoints for approval requests."""

from typing import Any, cast

from django.db.models import Q, QuerySet
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from venue_ticketing.access.catalog import ACTIONS_BY_KEY, ALLOWED
from venue_ticketing.access.models import RolePermission
from venue_ticketing.accounts.models import User

from . import services
from .models import ApprovalRequest, ApprovalStatus


class ApprovalSerializer(serializers.ModelSerializer[ApprovalRequest]):
    """An approval request as shown in lists."""

    requester_email = serializers.CharField(source="requester.email", read_only=True)
    decided_by_email = serializers.SerializerMethodField()
    action_label = serializers.SerializerMethodField()

    class Meta:
        model = ApprovalRequest
        fields = [
            "id",
            "action",
            "action_label",
            "summary",
            "payload",
            "status",
            "requester_email",
            "created_at",
            "expires_at",
            "valid_until",
            "decided_by_email",
            "decided_at",
            "decision_note",
            "used_at",
        ]
        read_only_fields = fields

    def get_decided_by_email(self, approval: ApprovalRequest) -> str | None:
        """Who decided, if anyone has.

        Args:
            approval: The approval request being serialised.

        Returns:
            The decider's email, or None.
        """
        return approval.decided_by.email if approval.decided_by else None

    def get_action_label(self, approval: ApprovalRequest) -> str:
        """The action's readable name.

        Args:
            approval: The approval request being serialised.

        Returns:
            The action's readable name.
        """
        spec = ACTIONS_BY_KEY.get(approval.action)
        return spec.label if spec else approval.action


class ApprovalCreateSerializer(serializers.Serializer[Any]):
    """What a staff member sends to ask for approval."""

    action = serializers.ChoiceField(choices=list(ACTIONS_BY_KEY))
    summary = serializers.CharField(max_length=300)
    payload = serializers.DictField(required=False)


class DecisionSerializer(serializers.Serializer[Any]):
    """An optional note with a decision."""

    note = serializers.CharField(max_length=300, required=False, allow_blank=True)


def _approvable_actions(user: User) -> list[str]:
    """Actions this user may approve (their own mode is 'allowed').

    Args:
        user: The signed-in staff user.

    Returns:
        Action keys the user may approve.
    """
    return list(
        RolePermission.objects.filter(role_id=user.role_id, mode=ALLOWED).values_list(
            "action", flat=True
        )
    )


def _find(approval_id: str) -> ApprovalRequest | None:
    """Look up an approval request.

    Args:
        approval_id: Primary key of the approval request.

    Returns:
        The request with its people loaded, or None.
    """
    return (
        ApprovalRequest.objects.select_related("requester", "decided_by")
        .filter(pk=approval_id)
        .first()
    )


class ApprovalListView(APIView):
    """List approval requests and create new ones."""

    permission_classes = [IsAuthenticated]

    @extend_schema(responses=ApprovalSerializer(many=True))
    def get(self, request: Request) -> Response:
        """Return ``mine`` (default) or ``to_decide`` requests, optionally by status.

        Args:
            request: The incoming DRF request.

        Returns:
            A list of approval requests.
        """
        user = cast(User, request.user)
        services.expire_stale()
        requests: QuerySet[ApprovalRequest] = ApprovalRequest.objects.select_related(
            "requester", "decided_by"
        )
        if request.query_params.get("scope") == "to_decide":
            requests = requests.filter(
                status=ApprovalStatus.PENDING, action__in=_approvable_actions(user)
            ).exclude(requester=user)
        else:
            requests = requests.filter(Q(requester=user))
        if wanted := request.query_params.get("status"):
            requests = requests.filter(status=wanted)
        return Response(ApprovalSerializer(requests[:200], many=True).data)

    @extend_schema(request=ApprovalCreateSerializer, responses={201: ApprovalSerializer})
    def post(self, request: Request) -> Response:
        """Ask for approval to do something.

        Args:
            request: The incoming DRF request.

        Returns:
            201 with the new request.
        """
        serializer = ApprovalCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data: dict[str, Any] = serializer.validated_data
        try:
            approval = services.request_approval(
                cast(User, request.user), data["action"], data["summary"], data.get("payload")
            )
        except services.ApprovalError as error:
            return Response({"detail": str(error)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(ApprovalSerializer(approval).data, status=status.HTTP_201_CREATED)


class _DecisionView(APIView):
    """Shared handling for approve, reject and cancel."""

    permission_classes = [IsAuthenticated]

    def perform(self, approval: ApprovalRequest, user: User, note: str) -> ApprovalRequest:
        """Carry out the decision. Overridden by each view.

        Args:
            approval: The approval request concerned.
            user: The staff user deciding.
            note: Optional note from the person deciding.

        Returns:
            The request after the decision.
        """
        raise NotImplementedError  # pragma: no cover - each view supplies its own

    def post(self, request: Request, approval_id: str) -> Response:
        """Find the request and apply the decision.

        Args:
            request: The incoming DRF request.
            approval_id: Primary key of the approval request, from the URL.

        Returns:
            The request after the decision.
        """
        approval = _find(approval_id)
        if approval is None:
            return Response(status=status.HTTP_404_NOT_FOUND)
        serializer = DecisionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            approval = self.perform(
                approval, cast(User, request.user), serializer.validated_data.get("note", "")
            )
        except services.ApprovalError as error:
            return Response({"detail": str(error)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(ApprovalSerializer(approval).data)


class ApproveView(_DecisionView):
    """Approve a pending request."""

    @extend_schema(request=DecisionSerializer, responses=ApprovalSerializer)
    def post(self, request: Request, approval_id: str) -> Response:
        """Approve the request.

        Args:
            request: The incoming DRF request.
            approval_id: Primary key of the approval request, from the URL.

        Returns:
            The approved request.
        """
        return super().post(request, approval_id)

    def perform(self, approval: ApprovalRequest, user: User, note: str) -> ApprovalRequest:
        """Approve it.

        Args:
            approval: The approval request concerned.
            user: The staff user approving.
            note: Optional note from the person deciding.

        Returns:
            The approved request.
        """
        return services.approve(approval, user, note)


class RejectView(_DecisionView):
    """Reject a pending request."""

    @extend_schema(request=DecisionSerializer, responses=ApprovalSerializer)
    def post(self, request: Request, approval_id: str) -> Response:
        """Reject the request.

        Args:
            request: The incoming DRF request.
            approval_id: Primary key of the approval request, from the URL.

        Returns:
            The rejected request.
        """
        return super().post(request, approval_id)

    def perform(self, approval: ApprovalRequest, user: User, note: str) -> ApprovalRequest:
        """Reject it.

        Args:
            approval: The approval request concerned.
            user: The staff user rejecting.
            note: Optional note from the person deciding.

        Returns:
            The rejected request.
        """
        return services.reject(approval, user, note)


class CancelView(_DecisionView):
    """Withdraw your own pending request."""

    @extend_schema(request=None, responses=ApprovalSerializer)
    def post(self, request: Request, approval_id: str) -> Response:
        """Withdraw the request.

        Args:
            request: The incoming DRF request.
            approval_id: Primary key of the approval request, from the URL.

        Returns:
            The withdrawn request.
        """
        return super().post(request, approval_id)

    def perform(self, approval: ApprovalRequest, user: User, note: str) -> ApprovalRequest:
        """Withdraw it.

        Args:
            approval: The approval request concerned.
            user: The requester withdrawing it.
            note: Optional note from the person deciding.

        Returns:
            The withdrawn request.
        """
        return services.cancel(approval, user)
