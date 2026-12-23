"""Public buyer endpoints."""

from django.urls import path

from . import views

urlpatterns = [
    path("occurrences/<uuid:occurrence_id>/availability", views.AvailabilityView.as_view()),
    path("occurrences/<uuid:occurrence_id>/quote", views.QuoteView.as_view()),
    path("occurrences/<uuid:occurrence_id>/prices", views.PricesView.as_view()),
    path("holds", views.HoldCreateView.as_view()),
    path("holds/current", views.HoldCurrentView.as_view()),
    path("holds/<uuid:hold_id>", views.HoldDetailView.as_view()),
    path("orders", views.OrderCreateView.as_view()),
    path("orders/<uuid:order_id>", views.OrderDetailView.as_view()),
    path("orders/<uuid:order_id>/checkout", views.OrderCheckoutView.as_view()),
    path("orders/<uuid:order_id>/resend", views.ResendView.as_view()),
    path("orders/<uuid:order_id>/tickets.pdf", views.TicketsPdfView.as_view()),
    path("orders/<uuid:order_id>/tickets/<uuid:ticket_id>/qr.svg", views.TicketQrView.as_view()),
    path("orders/<uuid:order_id>/cancel-code", views.CancelCodeView.as_view()),
    path("orders/<uuid:order_id>/cancel", views.CancelView.as_view()),
    path(
        "orders/<uuid:order_id>/postponement-refund-code",
        views.PostponementRefundCodeView.as_view(),
    ),
    path("orders/<uuid:order_id>/postponement-refund", views.PostponementRefundView.as_view()),
    path("my-tickets/email-link", views.MyTicketsEmailLinkView.as_view()),
    path("my-tickets", views.MyTicketsView.as_view()),
]
