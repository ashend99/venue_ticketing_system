"""Staff order endpoints, under /api/v1/admin/."""

from django.urls import path

from . import staff, staff_cancel

urlpatterns = [
    path("orders", staff.OrderListView.as_view()),
    path("orders/<uuid:order_id>", staff.OrderAdminView.as_view()),
    path("orders/<uuid:order_id>/resend", staff.ResendAdminView.as_view()),
    path("orders/<uuid:order_id>/contact", staff.ContactAdminView.as_view()),
    path("orders/<uuid:order_id>/seat-changes", staff.SeatChangeAdminView.as_view()),
    path("orders/<uuid:order_id>/cancel", staff_cancel.OrderCancelAdminView.as_view()),
    path("orders/<uuid:order_id>/refunds", staff_cancel.OrderRefundAdminView.as_view()),
    path("refunds", staff_cancel.RefundQueueView.as_view()),
    path("refunds/<uuid:refund_id>/retry", staff_cancel.RefundRetryView.as_view()),
    path("refunds/<uuid:refund_id>/mark-done", staff_cancel.RefundMarkDoneView.as_view()),
    path("events/<uuid:event_id>/cancel", staff_cancel.EventCancelAdminView.as_view()),
    path(
        "occurrences/<uuid:occurrence_id>/cancel", staff_cancel.OccurrenceCancelAdminView.as_view()
    ),
    path(
        "occurrences/<uuid:occurrence_id>/progress", staff_cancel.OccurrenceProgressView.as_view()
    ),
    path(
        "occurrences/<uuid:occurrence_id>/refunds", staff_cancel.OccurrenceRefundAdminView.as_view()
    ),
    path(
        "occurrences/<uuid:occurrence_id>/postpone",
        staff_cancel.OccurrencePostponeAdminView.as_view(),
    ),
    path(
        "occurrences/<uuid:occurrence_id>/new-date",
        staff_cancel.OccurrenceNewDateAdminView.as_view(),
    ),
    path(
        "occurrences/<uuid:occurrence_id>/postponement",
        staff_cancel.PostponementDetailView.as_view(),
    ),
    path("occurrences/<uuid:occurrence_id>/call-list", staff_cancel.CallListView.as_view()),
]
