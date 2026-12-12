"""Staff order endpoints, under /api/v1/admin/."""

from django.urls import path

from . import staff

urlpatterns = [
    path("orders", staff.OrderListView.as_view()),
    path("orders/<uuid:order_id>", staff.OrderAdminView.as_view()),
    path("orders/<uuid:order_id>/resend", staff.ResendAdminView.as_view()),
    path("orders/<uuid:order_id>/contact", staff.ContactAdminView.as_view()),
    path("orders/<uuid:order_id>/seat-changes", staff.SeatChangeAdminView.as_view()),
]
