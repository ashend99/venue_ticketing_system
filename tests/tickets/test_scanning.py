"""Scanner pairing, entry checks, the scan log and manual admission."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from rest_framework.test import APIClient

from tests.accounts.factories import make_user
from tests.booking.helpers import on_sale_occurrence, paid_order
from venue_ticketing.audit.models import AuditEntry
from venue_ticketing.booking import desk
from venue_ticketing.catalog.models import Occurrence
from venue_ticketing.core.models import TenantSettings
from venue_ticketing.tickets import scanning
from venue_ticketing.tickets.models import PairingCode, ScanLog, ScannerDevice, Ticket
from venue_ticketing.tickets.scanning import ScanError

pytestmark = pytest.mark.django_db

ADMIN = "/api/v1/admin"


def open_now(occurrence: Occurrence) -> None:
    """Move the showing so that entry is open right now."""
    now = datetime.now(UTC)
    Occurrence.objects.filter(pk=occurrence.pk).update(
        starts_at=now + timedelta(minutes=30),
        ends_at=now + timedelta(hours=2),
        busy_until=now + timedelta(hours=2),
    )


def paired_device(name: str = "Main door") -> tuple[ScannerDevice, str]:
    code = scanning.create_pairing_code(make_user("manager"), name)["code"]
    token = scanning.pair(code)["token"]
    return ScannerDevice.objects.get(name=name), token


def first_ticket(order: Any) -> Ticket:
    return Ticket.objects.filter(order_item__order=order).order_by("seat_key").first()  # type: ignore[return-value]


# ---- pairing ------------------------------------------------------------------------------------


def test_a_pairing_code_works_once_and_the_token_is_stored_only_as_a_hash() -> None:
    created = scanning.create_pairing_code(make_user("manager"), " Main door ")
    assert created["device_name"] == "Main door"
    code = created["code"]
    paired = scanning.pair(code.lower().replace("-", " "))
    device = ScannerDevice.objects.get()
    assert device.name == "Main door"
    assert paired["token"] not in device.token_hash
    with pytest.raises(ScanError) as error:
        scanning.pair(code)
    assert error.value.code == "code_invalid"
    assert AuditEntry.objects.filter(action="scanner.paired").exists()
    assert PairingCode.objects.get().used_at is not None


def test_an_expired_or_unknown_code_does_not_pair() -> None:
    created = scanning.create_pairing_code(make_user("manager"), "Gate")
    later = datetime.now(UTC) + timedelta(minutes=11)
    with pytest.raises(ScanError):
        scanning.pair(created["code"], later)
    with pytest.raises(ScanError):
        scanning.pair("AAAA-AAAA")
    assert not ScannerDevice.objects.exists()


def test_a_device_needs_a_name() -> None:
    with pytest.raises(ScanError) as error:
        scanning.create_pairing_code(make_user("manager"), "  ")
    assert error.value.code == "name_required"


def test_a_revoked_device_stops_at_once() -> None:
    device, token = paired_device()
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Device {token}")
    assert client.get("/api/v1/scan/occurrences").status_code == 200
    device.refresh_from_db()
    assert device.last_seen_at is not None
    manager = make_user("manager")
    scanning.revoke(manager, device.pk)
    scanning.revoke(manager, device.pk)  # a second revoke changes nothing
    assert client.get("/api/v1/scan/occurrences").status_code == 401
    assert AuditEntry.objects.filter(action="scanner.revoked").count() == 1
    with pytest.raises(ScanError) as error:
        scanning.revoke(manager, uuid.uuid4())
    assert error.value.status == 404


def test_scan_endpoints_refuse_requests_without_a_device() -> None:
    client = APIClient()
    assert client.get("/api/v1/scan/occurrences").status_code == 401
    client.credentials(HTTP_AUTHORIZATION="Device nonsense")
    assert client.get("/api/v1/scan/occurrences").status_code == 401
    # A signed-in staff session is not a device.
    staff = APIClient()
    staff.force_authenticate(make_user("owner"))
    assert staff.post("/api/v1/scan/redeem", {}, format="json").status_code in (401, 403)


# ---- entry checks ----------------------------------------------------------------------


def test_a_good_ticket_is_admitted_once_and_the_second_scan_gives_the_first_time() -> None:
    occurrence = on_sale_occurrence()
    open_now(occurrence)
    order, _ = paid_order(["A1"], occurrence=occurrence)
    ticket = first_ticket(order)
    device, _ = paired_device()
    first = scanning.redeem(device, occurrence.pk, ticket.token)
    assert (first["result"], first["seat_key"]) == ("accepted", "A1")
    ticket.refresh_from_db()
    assert ticket.status == Ticket.USED and ticket.used_device == device
    second = scanning.redeem(device, occurrence.pk, ticket.token)
    assert second["result"] == "refused" and second["reason"] == "already_used"
    assert second["used_at"] == ticket.used_at
    assert second["used_where"] == "Main door"
    logs = list(ScanLog.objects.order_by("created_at").values_list("result", "reason"))
    assert logs == [("accepted", ""), ("refused", "already_used")]


def test_a_ticket_for_another_showing_is_refused_with_its_correct_details() -> None:
    here = on_sale_occurrence()
    open_now(here)
    there = on_sale_occurrence()
    order, _ = paid_order(["A1"], occurrence=there)
    ticket = first_ticket(order)
    device, _ = paired_device()
    answer = scanning.redeem(device, here.pk, ticket.token)
    assert answer["reason"] == "wrong_showing"
    assert answer["event"] == there.event.name
    assert answer["starts_at"] == there.starts_at
    assert answer["seat_key"] == "A1"
    ticket.refresh_from_db()
    assert ticket.status == Ticket.VALID


def test_forged_and_unknown_codes_are_refused_and_logged() -> None:
    occurrence = on_sale_occurrence()
    device, _ = paired_device()
    assert scanning.redeem(device, occurrence.pk, "garbage")["reason"] == "unknown"
    order, _ = paid_order(["A1"], occurrence=occurrence)
    ticket = first_ticket(order)
    Ticket.objects.filter(pk=ticket.pk).update(token=ticket.token + "x")  # signed, but not stored
    assert scanning.redeem(device, occurrence.pk, ticket.token)["reason"] == "unknown"
    assert ScanLog.objects.filter(reason="unknown", ticket__isnull=True).count() == 2


def test_entry_opens_and_closes_by_the_tenant_window() -> None:
    occurrence = on_sale_occurrence()
    order, _ = paid_order(["A1"], occurrence=occurrence)
    ticket = first_ticket(order)
    device, _ = paired_device()
    early = scanning.redeem(device, occurrence.pk, ticket.token)
    assert early["reason"] == "entry_not_open"
    assert early["opens_at"] == occurrence.starts_at - timedelta(minutes=120)
    tenant = TenantSettings.load()
    tenant.entry_opens_minutes = 60
    tenant.save()
    assert scanning.entry_window(occurrence)[0] == occurrence.starts_at - timedelta(minutes=60)
    late = scanning.redeem(
        device, occurrence.pk, ticket.token, occurrence.ends_at + timedelta(minutes=1)
    )
    assert late["reason"] == "entry_closed"
    ok = scanning.redeem(device, occurrence.pk, ticket.token, occurrence.starts_at)
    assert ok["result"] == "accepted"


def test_cancelled_tickets_and_stopped_showings_are_refused() -> None:
    occurrence = on_sale_occurrence()
    open_now(occurrence)
    order, _ = paid_order(["A1", "A2"], occurrence=occurrence)
    voided, other = Ticket.objects.filter(order_item__order=order).order_by("seat_key")
    Ticket.objects.filter(pk=voided.pk).update(status=Ticket.VOID)
    device, _ = paired_device()
    assert scanning.redeem(device, occurrence.pk, voided.token)["reason"] == "void"
    Occurrence.objects.filter(pk=occurrence.pk).update(status=Occurrence.POSTPONED)
    assert scanning.redeem(device, occurrence.pk, other.token)["reason"] == "showing_stopped"
    Occurrence.objects.filter(pk=occurrence.pk).update(status=Occurrence.DRAFT)
    with pytest.raises(ScanError) as error:
        scanning.redeem(device, occurrence.pk, other.token)
    assert error.value.status == 404


def test_validate_looks_without_using_the_ticket() -> None:
    occurrence = on_sale_occurrence()
    open_now(occurrence)
    order, _ = paid_order(["A1"], occurrence=occurrence)
    ticket = first_ticket(order)
    assert scanning.validate(occurrence.pk, ticket.token) == {
        "result": "accepted",
        "seat_key": "A1",
    }
    assert scanning.validate(occurrence.pk, "nope")["reason"] == "unknown"
    ticket.refresh_from_db()
    assert ticket.status == Ticket.VALID
    assert not ScanLog.objects.exists()


def test_emailed_and_printed_tickets_both_scan() -> None:
    occurrence = on_sale_occurrence()
    open_now(occurrence)
    emailed, _ = paid_order(["A1"], occurrence=occurrence)
    user = make_user("box_office")
    sale = desk.complete_sale(
        user, desk.staff_hold(user, occurrence.pk, ["A2"]).pk, method=desk.CASH
    )
    printed = desk.print_tickets(user, sale.order.pk)
    device, _ = paired_device()
    assert (
        scanning.redeem(device, occurrence.pk, first_ticket(emailed).token)["result"] == "accepted"
    )
    token = Ticket.objects.get(pk=printed["tickets"][0]["id"]).token
    assert scanning.redeem(device, occurrence.pk, token)["result"] == "accepted"


def test_the_scanner_list_has_todays_showings_soonest_first() -> None:
    soon = on_sale_occurrence()
    open_now(soon)
    on_sale_occurrence()  # ten days away: not on today's list
    rows = scanning.showings_for_scanner()
    assert [r["id"] for r in rows] == [str(soon.pk)]
    assert rows[0]["event"] == soon.event.name


# ---- the scanner API --------------------------------------------------------------------------


def test_the_whole_scanner_flow_over_the_api() -> None:
    occurrence = on_sale_occurrence()
    open_now(occurrence)
    order, _ = paid_order(["B1"], occurrence=occurrence)
    token = first_ticket(order).token
    manager = APIClient()
    manager.force_authenticate(make_user("manager"))
    made = manager.post(f"{ADMIN}/scanners", {"name": "Side door"}, format="json")
    assert made.status_code == 201
    anon = APIClient()
    paired = anon.post("/api/v1/scanner/pair", {"code": made.json()["code"]}, format="json")
    assert paired.status_code == 201
    assert (
        anon.post("/api/v1/scanner/pair", {"code": made.json()["code"]}, format="json").status_code
        == 400
    )
    device = APIClient()
    device.credentials(HTTP_AUTHORIZATION=f"Device {paired.json()['token']}")
    shows = device.get("/api/v1/scan/occurrences").json()
    body = {"occurrence": shows[0]["id"], "token": token}
    assert device.post("/api/v1/scan/validate", body, format="json").json()["result"] == "accepted"
    assert device.post("/api/v1/scan/redeem", body, format="json").json()["result"] == "accepted"
    again = device.post("/api/v1/scan/redeem", body, format="json").json()
    assert again["reason"] == "already_used"
    missing = device.post(
        "/api/v1/scan/redeem", {**body, "occurrence": str(uuid.uuid4())}, format="json"
    )
    assert missing.status_code == 404 and missing.json()["code"] == "not_found"
    listed = manager.get(f"{ADMIN}/scanners").json()
    assert listed[0]["name"] == "Side door" and listed[0]["revoked_at"] is None
    revoked = manager.post(f"{ADMIN}/scanners/{listed[0]['id']}/revoke")
    assert revoked.json()["revoked_at"]
    assert device.post("/api/v1/scan/redeem", body, format="json").status_code == 401
    assert manager.post(f"{ADMIN}/scanners", {"name": " "}, format="json").status_code == 400


def test_only_roles_with_the_scanner_permission_manage_devices() -> None:
    client = APIClient()
    client.force_authenticate(make_user("box_office"))
    assert client.get(f"{ADMIN}/scanners").status_code == 403
    assert client.post(f"{ADMIN}/scanners", {"name": "x"}, format="json").status_code == 403


# ---- manual admission --------------------------------------------------------------------------


def test_box_office_admits_by_hand_with_a_reason() -> None:
    occurrence = on_sale_occurrence()
    order, _ = paid_order(["A1"], occurrence=occurrence)
    client = APIClient()
    user = make_user("box_office")
    client.force_authenticate(user)
    assert client.get(f"{ADMIN}/tickets?q=").json() == []
    found = client.get(f"{ADMIN}/tickets?q={order.reference}").json()
    assert [t["seat_key"] for t in found] == ["A1"]
    by_email = client.get(f"{ADMIN}/tickets?q=buyer@example").json()
    assert len(by_email) == 1
    url = f"{ADMIN}/tickets/{found[0]['id']}/admit"
    assert client.post(url, {"reason": " "}, format="json").status_code == 400
    done = client.post(url, {"reason": "Phone died"}, format="json")
    assert done.status_code == 200 and done.json()["seat_key"] == "A1"
    ticket = Ticket.objects.get(pk=found[0]["id"])
    assert ticket.status == Ticket.USED and ticket.used_manually_by == user
    log = ScanLog.objects.get()
    assert (log.manual_reason, log.staff) == ("Phone died", user)
    assert AuditEntry.objects.filter(action="ticket.admitted_manually").exists()
    assert client.post(url, {"reason": "again"}, format="json").json()["code"] == "already_used"
    # A hand-admitted ticket then shows up as used when scanned.
    open_now(occurrence)
    device, _ = paired_device()
    answer = scanning.redeem(device, occurrence.pk, ticket.token)
    assert (answer["reason"], answer["used_where"]) == ("already_used", "by hand")


def test_manual_admission_refuses_void_missing_and_stopped() -> None:
    occurrence = on_sale_occurrence()
    order, _ = paid_order(["A1", "A2"], occurrence=occurrence)
    first, second = Ticket.objects.filter(order_item__order=order).order_by("seat_key")
    user = make_user("box_office")
    Ticket.objects.filter(pk=first.pk).update(status=Ticket.VOID)
    with pytest.raises(ScanError) as error:
        scanning.admit_manually(user, first.pk, "x")
    assert error.value.code == "void"
    with pytest.raises(ScanError) as error:
        scanning.admit_manually(user, uuid.uuid4(), "x")
    assert error.value.status == 404
    Occurrence.objects.filter(pk=occurrence.pk).update(status=Occurrence.CANCELLED)
    with pytest.raises(ScanError) as error:
        scanning.admit_manually(user, second.pk, "x")
    assert error.value.code == "showing_stopped"


def test_manual_admission_needs_a_reason_and_devices_have_names() -> None:
    device, _ = paired_device("Back gate")
    assert str(device) == "Back gate"
    with pytest.raises(ScanError) as error:
        scanning.admit_manually(make_user("box_office"), uuid.uuid4(), " ")
    assert error.value.code == "reason_required"


def test_the_schema_describes_the_device_header() -> None:
    from venue_ticketing.tickets.schema import DeviceAuthenticationScheme
    from venue_ticketing.tickets.views import DeviceAuthentication

    scheme = DeviceAuthenticationScheme(DeviceAuthentication)
    assert scheme.get_security_definition(None)["name"] == "Authorization"
