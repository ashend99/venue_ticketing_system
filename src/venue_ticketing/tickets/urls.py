"""Scanner endpoints, and the staff endpoints for scanners and manual entry."""

from django.urls import path

from . import views

# Called by paired scanner devices (device token).
scanner_urlpatterns = [
    path("scanner/pair", views.PairView.as_view()),
    path("scan/occurrences", views.ScanShowingsView.as_view()),
    path("scan/validate", views.ScanValidateView.as_view()),
    path("scan/redeem", views.ScanRedeemView.as_view()),
]

# Under /admin/, for signed-in staff.
staff_urlpatterns = [
    path("scanners", views.ScannerListView.as_view()),
    path("scanners/<uuid:device_id>/revoke", views.ScannerRevokeView.as_view()),
    path("tickets", views.TicketSearchView.as_view()),
    path("tickets/<uuid:ticket_id>/admit", views.TicketAdmitView.as_view()),
]
