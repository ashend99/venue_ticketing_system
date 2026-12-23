"""Reports: days in tenant time, the nightly summary, the daily email and exports."""

import uuid
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from unittest import mock

import pytest
from django.core import mail
from rest_framework.test import APIClient

from tests.accounts.factories import make_user
from tests.booking.helpers import on_sale_occurrence, paid_online, paid_order
from venue_ticketing.approvals import services as approvals
from venue_ticketing.booking import desk
from venue_ticketing.booking.models import Order, OrderItem
from venue_ticketing.catalog.models import Occurrence
from venue_ticketing.core.models import TenantSettings
from venue_ticketing.payments.models import Refund
from venue_ticketing.reports import emails, exports, services, tasks
from venue_ticketing.reports.models import DailyReportSent, DailySummary, ExportJob, SummaryDay
from venue_ticketing.tickets.models import ScanLog, Ticket

pytestmark = pytest.mark.django_db

ADMIN = "/api/v1/admin/reports"
# Colombo is UTC+5:30, so 18:29 UTC is 23:59 local and 18:31 UTC is 00:01 the next day.
BEFORE_MIDNIGHT = datetime(2030, 3, 1, 18, 29, tzinfo=UTC)
AFTER_MIDNIGHT = datetime(2030, 3, 1, 18, 31, tzinfo=UTC)
MAR1, MAR2 = date(2030, 3, 1), date(2030, 3, 2)


def paid_at(order: Order, when: datetime) -> Order:
    Order.objects.filter(pk=order.pk).update(paid_at=when)
    order.refresh_from_db()
    return order


def zone() -> str:
    return TenantSettings.load().time_zone


def total_for(day: date) -> dict[str, int]:
    return services.totals(services.sales(day, day, "day"))


# ---- days and the summary ------------------------------------------------------------------


def test_a_sale_just_before_and_after_local_midnight_lands_on_the_right_days() -> None:
    occurrence = on_sale_occurrence()
    paid_at(paid_order(["A1"], occurrence=occurrence)[0], BEFORE_MIDNIGHT)
    paid_at(paid_order(["A2"], who=2, occurrence=occurrence)[0], AFTER_MIDNIGHT)
    assert total_for(MAR1)["tickets_sold"] == 1
    assert total_for(MAR2)["tickets_sold"] == 1
    assert total_for(date(2030, 3, 3))["tickets_sold"] == 0


def test_the_summary_matches_a_direct_count_and_rebuilding_gives_the_same() -> None:
    occurrence = on_sale_occurrence()
    paid_at(paid_order(["A1", "B1"], occurrence=occurrence)[0], BEFORE_MIDNIGHT)
    paid_at(paid_order(["A2"], who=2, occurrence=occurrence)[0], AFTER_MIDNIGHT)
    direct = OrderItem.objects.filter(order__paid_at__isnull=False)
    live = services.totals(services.sales(MAR1, MAR2, "day"))
    assert live["tickets_sold"] == direct.count() == 3
    assert live["income_minor"] == sum(i.price_minor for i in direct) == 5000 + 3000 + 5000
    now = datetime(2030, 3, 5, 6, 0, tzinfo=UTC)
    assert services.build_missing(now) == 4  # 1 to 4 March
    summed = services.totals(services.sales(MAR1, MAR2, "day"))
    assert summed == live
    first = sorted(
        DailySummary.objects.values_list("day", "channel", "tickets_sold", "income_minor")
    )
    DailySummary.objects.all().delete()
    SummaryDay.objects.all().delete()
    services.build_missing(now)
    again = sorted(
        DailySummary.objects.values_list("day", "channel", "tickets_sold", "income_minor")
    )
    assert again == first


def test_a_summarised_day_is_never_rewritten() -> None:
    occurrence = on_sale_occurrence()
    paid_at(paid_order(["A1"], occurrence=occurrence)[0], BEFORE_MIDNIGHT)
    services.build_missing(datetime(2030, 3, 2, 6, 0, tzinfo=UTC))
    # A late change to March 1 does not alter the summarised figures.
    paid_at(paid_order(["A2"], who=2, occurrence=occurrence)[0], BEFORE_MIDNIGHT)
    assert total_for(MAR1)["tickets_sold"] == 1
    assert services.build_missing(datetime(2030, 3, 2, 7, 0, tzinfo=UTC)) == 0
    assert DailySummary.objects.get().tickets_sold == 1


def test_missed_days_are_filled_in_on_the_next_run() -> None:
    occurrence = on_sale_occurrence()
    paid_at(paid_order(["A1"], occurrence=occurrence)[0], BEFORE_MIDNIGHT)
    assert services.build_missing(datetime(2030, 3, 2, 6, 0, tzinfo=UTC)) == 1
    # The job did not run for three days; the next run fills them all.
    assert services.build_missing(datetime(2030, 3, 6, 6, 0, tzinfo=UTC)) == 4
    assert sorted(SummaryDay.objects.values_list("day", flat=True))[-1] == date(2030, 3, 5)
    assert services.build_missing(datetime(2030, 3, 6, 9, 0, tzinfo=UTC)) == 0


def test_nothing_is_built_when_nothing_was_ever_paid() -> None:
    assert services.build_missing() == 0


def test_a_refund_and_a_cancellation_count_on_the_day_they_happen() -> None:
    occurrence = on_sale_occurrence()
    order, payment = paid_online(["A1", "A2"], occurrence=occurrence)
    paid_at(order, BEFORE_MIDNIGHT)
    services.build_missing(datetime(2030, 3, 2, 6, 0, tzinfo=UTC))
    item = order.items.first()
    assert item is not None
    OrderItem.objects.filter(pk=item.pk).update(cancelled_at=AFTER_MIDNIGHT)
    refund = Refund.objects.create(
        order=order, payment=payment, amount_minor=5000, route=Refund.STAFF, status=Refund.SUCCEEDED
    )
    Refund.objects.filter(pk=refund.pk).update(updated_at=AFTER_MIDNIGHT)
    mar1, mar2 = total_for(MAR1), total_for(MAR2)
    assert (mar1["tickets_sold"], mar1["tickets_cancelled"], mar1["refunds_minor"]) == (2, 0, 0)
    assert (mar2["tickets_sold"], mar2["tickets_cancelled"], mar2["refunds_minor"]) == (0, 1, 5000)
    assert mar2["tickets_net"] == -1 and mar2["net_minor"] == -5000
    both = services.totals(services.sales(MAR1, MAR2, "day"))
    assert both["tickets_net"] == 1 and both["income_minor"] == 10000 and both["net_minor"] == 5000


def test_failed_and_pending_refunds_are_not_money_returned() -> None:
    order, payment = paid_online(["A1"])
    now = datetime.now(UTC)
    Refund.objects.create(
        order=order, payment=payment, amount_minor=100, route=Refund.STAFF, status=Refund.FAILED
    )
    day = services.compute_day(now.date() + timedelta(days=0), "UTC")
    assert all(row["refunds_minor"] == 0 for row in day.values())
    assert services.attention()["refunds"] == 1


def test_sales_by_occurrence_channel_and_tier() -> None:
    first = on_sale_occurrence()
    paid_order(["A1", "B1"], occurrence=first)
    user = make_user("box_office")
    desk.complete_sale(user, desk.staff_hold(user, first.pk, ["A2"]).pk, method=desk.CASH)
    today = datetime.now(UTC).date()
    span = (today - timedelta(days=1), today + timedelta(days=1))
    by_occurrence = services.sales(*span, "occurrence")
    assert [r["tickets_sold"] for r in by_occurrence] == [3]
    assert first.event.name in by_occurrence[0]["label"]
    by_channel = {r["key"]: r["tickets_sold"] for r in services.sales(*span, "channel")}
    assert by_channel == {"website": 2, "desk": 1}
    by_tier = {
        r["key"]: (r["tickets_sold"], r["income_minor"]) for r in services.sales(*span, "tier")
    }
    assert by_tier == {"Front price": (2, 10000), "Back price": (1, 3000)}
    item = OrderItem.objects.filter(tier_name="Back price").first()
    assert item is not None
    OrderItem.objects.filter(pk=item.pk).update(cancelled_at=datetime.now(UTC))
    tier = {r["key"]: r["tickets_cancelled"] for r in services.sales(*span, "tier")}
    assert tier["Back price"] == 1


# ---- the other reports ----------------------------------------------------------------------


def test_seats_filled_counts_each_state() -> None:
    occurrence = on_sale_occurrence()
    paid_order(["A1"], occurrence=occurrence)
    from tests.booking.helpers import hold_seats

    hold_seats(occurrence, ["A2"], who=2)
    row = services.seats_filled()[0]
    assert (row["total"], row["sold"], row["held"], row["free"]) == (6, 1, 1, 4)
    assert row["percent_sold"] == 17


def test_desk_takings_by_staff_and_method() -> None:
    occurrence = on_sale_occurrence()
    anna, ben = make_user("box_office"), make_user("box_office")
    desk.complete_sale(anna, desk.staff_hold(anna, occurrence.pk, ["A1"]).pk, method=desk.CASH)
    desk.complete_sale(
        ben,
        desk.staff_hold(ben, occurrence.pk, ["A2"]).pk,
        method=desk.CARD_MACHINE,
        reference="s1",
    )
    today = datetime.now(UTC).date()
    rows = services.desk_takings(today - timedelta(days=1), today + timedelta(days=1))
    assert {(r["staff"], r["method"], r["amount_minor"]) for r in rows} == {
        (anna.email, "cash", 5000),
        (ben.email, "card_machine", 5000),
    }


def test_entry_by_fifteen_minute_slot() -> None:
    occurrence = on_sale_occurrence()
    order, _ = paid_order(["A1", "A2", "B1"], occurrence=occurrence)
    tickets = list(Ticket.objects.filter(order_item__order=order))
    for ticket, minute in zip(tickets[:2], (3, 20), strict=True):
        log = ScanLog.objects.create(ticket=ticket, occurrence=occurrence, result=ScanLog.ACCEPTED)
        ScanLog.objects.filter(pk=log.pk).update(
            created_at=datetime(2030, 3, 1, 12, minute, tzinfo=UTC)
        )
    ScanLog.objects.create(ticket=tickets[2], occurrence=occurrence, result=ScanLog.REFUSED)
    report = services.entry(occurrence.pk)
    assert (report["sold"], report["admitted"]) == (3, 2)
    assert [s["slot"] for s in report["slots"]] == ["2030-03-01 17:30", "2030-03-01 17:45"]


def test_the_overview_counts_today_live() -> None:
    paid_order(["A1"])
    data = services.overview()
    assert data["today"]["tickets_sold"] == 1 and data["today"]["income_minor"] == 5000
    assert data["seats"][0]["sold"] == 1
    assert data["attention"] == {"refunds": 0, "approvals": 0}


# ---- the API and permissions ---------------------------------------------------------------


def client_for(role: str) -> tuple[APIClient, Any]:
    user = make_user(role)
    client = APIClient()
    client.force_authenticate(user)
    return client, user


def test_box_office_sees_seats_but_no_income() -> None:
    paid_order(["A1"])
    client, _ = client_for("box_office")
    overview = client.get(f"{ADMIN}/overview").json()
    assert overview["today"]["tickets_sold"] == 1
    assert "income_minor" not in overview["today"] and "net_minor" not in overview["today"]
    assert client.get(f"{ADMIN}/seats").json()[0]["sold"] == 1
    occurrence = Occurrence.objects.get()
    assert client.get(f"{ADMIN}/entry/{occurrence.pk}").status_code == 200
    for path in ("sales", "desk-takings"):
        assert client.get(f"{ADMIN}/{path}").status_code == 403


def test_a_manager_sees_money_and_can_choose_a_range_and_grouping() -> None:
    paid_order(["A1"])
    client, _ = client_for("manager")
    assert client.get(f"{ADMIN}/overview").json()["today"]["income_minor"] == 5000
    today = datetime.now(UTC).date()
    span = f"date_from={today - timedelta(days=2)}&date_to={today + timedelta(days=1)}"
    body = client.get(f"{ADMIN}/sales?group=channel&{span}").json()
    assert body["totals"]["tickets_sold"] == 1 and body["rows"][0]["key"] == "website"
    default = client.get(f"{ADMIN}/sales").json()
    assert default["totals"]["tickets_sold"] == 1
    takings = client.get(f"{ADMIN}/desk-takings").json()
    assert takings["takings"] == [] and takings["channels"][0]["key"] == "website"
    bad = client.get(f"{ADMIN}/sales?date_from=2030-03-05&date_to=2030-03-01")
    assert bad.status_code == 400
    assert client.get(f"{ADMIN}/sales?group=bogus").status_code == 400


def test_signed_out_users_see_nothing() -> None:
    assert APIClient().get(f"{ADMIN}/overview").status_code in (401, 403)


# ---- the daily email ----------------------------------------------------------------------


def enable_email(hour: int = 8, to: str = "boss@example.com, bad address,Boss@example.com") -> None:
    tenant = TenantSettings.load()
    tenant.daily_report_enabled = True
    tenant.daily_report_time = time(hour, 0)
    tenant.daily_report_recipients = to
    tenant.save()


def test_the_daily_email_is_sent_once_for_yesterday_after_the_chosen_hour() -> None:
    occurrence = on_sale_occurrence()
    paid_at(paid_order(["A1"], occurrence=occurrence)[0], BEFORE_MIDNIGHT)
    enable_email()
    mail.outbox.clear()
    early = datetime(2030, 3, 2, 1, 0, tzinfo=UTC)  # 06:30 in Colombo, before 08:00
    assert emails.send_daily(early) is False
    on_time = datetime(2030, 3, 2, 3, 0, tzinfo=UTC)  # 08:30 in Colombo
    assert emails.send_daily(on_time) is True
    assert emails.send_daily(on_time + timedelta(minutes=15)) is False  # the job ran twice
    assert len(mail.outbox) == 1
    message = mail.outbox[0]
    assert message.to == ["boss@example.com"]
    assert "Tickets sold: 1" in message.body and "Report for Friday 01 March 2030" in message.body
    assert DailyReportSent.objects.get().day == MAR1
    assert SummaryDay.objects.filter(day=MAR1).exists()


def test_the_daily_email_is_off_by_default_and_needs_recipients() -> None:
    assert emails.send_daily() is False
    enable_email(to="not an address")
    assert emails.send_daily(datetime(2030, 3, 2, 12, 0, tzinfo=UTC)) is False
    assert not mail.outbox


def test_a_failed_send_leaves_no_record_so_it_is_tried_again() -> None:
    enable_email()
    now = datetime(2030, 3, 2, 12, 0, tzinfo=UTC)
    failing = mock.patch("venue_ticketing.reports.emails.send_mail", side_effect=OSError("down"))
    with failing, pytest.raises(OSError):
        emails.send_daily(now)
    assert not DailyReportSent.objects.exists()
    assert emails.send_daily(now) is True


def test_the_daily_report_mentions_the_next_showings_and_what_needs_attention() -> None:
    paid_order(["A1"])
    approvals.request_approval(make_user("box_office"), "order.cancel", "x")
    body = emails.build_message(datetime.now(UTC).date(), datetime.now(UTC))
    assert "Busiest showings" in body and "1 approvals waiting" in body and "% sold" in body
    empty = emails.build_message(date(2030, 1, 1), datetime(2030, 1, 2, tzinfo=UTC))
    assert "none" in empty


# ---- exports -------------------------------------------------------------------------------


def export_body(kind: str = "sales") -> dict[str, Any]:
    today = datetime.now(UTC).date()
    return {
        "kind": kind,
        "date_from": str(today - timedelta(days=1)),
        "date_to": str(today + timedelta(days=1)),
    }


def test_a_manager_exports_sales_and_downloads_the_csv() -> None:
    paid_order(["A1"])
    client, _ = client_for("manager")
    made = client.post(f"{ADMIN}/exports", export_body(), format="json")
    assert made.status_code == 201
    assert made.json()["status"] == "ready"  # the background job ran straight away in tests
    download = client.get(f"{ADMIN}/exports/{made.json()['id']}/download")
    assert download.status_code == 200 and download["Content-Type"].startswith("text/csv")
    assert "Showing,Tickets sold" in download.content.decode()
    assert "5000" in download.content.decode()
    assert client.get(f"{ADMIN}/exports").json()[0]["id"] == made.json()["id"]


def test_desk_takings_export_and_formula_cells_are_neutralised() -> None:
    occurrence = on_sale_occurrence()
    user = make_user("box_office", name="=cmd()")
    desk.complete_sale(user, desk.staff_hold(user, occurrence.pk, ["A1"]).pk, method=desk.CASH)
    client, _ = client_for("owner")
    job = client.post(f"{ADMIN}/exports", export_body("desk_takings"), format="json").json()
    text = client.get(f"{ADMIN}/exports/{job['id']}/download").content.decode()
    assert "cash" in text
    assert (
        exports._cell("=1+1") == "'=1+1" and exports._cell(5) == 5 and exports._cell("ok") == "ok"
    )


def test_exports_respect_permissions() -> None:
    paid_order(["A1"])
    box, _ = client_for("box_office")
    assert box.get(f"{ADMIN}/exports").status_code == 403
    assert box.post(f"{ADMIN}/exports", export_body(), format="json").status_code == 403
    manager, mgr = client_for("manager")
    # Buyers' contact details need approval for a manager.
    refused = manager.post(f"{ADMIN}/exports", export_body("contacts"), format="json")
    assert refused.status_code == 403
    assert not ExportJob.objects.exists()
    request = approvals.request_approval(mgr, "report.export_contacts", "mailing")
    approved = approvals.approve(request, make_user("owner"))
    allowed = manager.post(
        f"{ADMIN}/exports",
        {**export_body("contacts"), "approval_id": str(approved.pk)},
        format="json",
    )
    assert allowed.status_code == 201
    text = manager.get(f"{ADMIN}/exports/{allowed.json()['id']}/download").content.decode()
    assert "buyer@example.com" in text and "no" in text
    # Only people allowed that kind can download it, even with the link.
    assert box.get(f"{ADMIN}/exports/{allowed.json()['id']}/download").status_code == 403
    assert manager.get(f"{ADMIN}/exports/{uuid.uuid4()}/download").status_code == 403
    owner, _ = client_for("owner")
    assert owner.post(f"{ADMIN}/exports", export_body("contacts"), format="json").status_code == 201


def test_bad_export_requests_and_expiry() -> None:
    client, user = client_for("manager")
    body = export_body()
    assert (
        client.post(f"{ADMIN}/exports", {**body, "kind": "nope"}, format="json").status_code == 400
    )
    backwards = {**body, "date_from": "2030-03-05", "date_to": "2030-03-01"}
    assert client.post(f"{ADMIN}/exports", backwards, format="json").status_code == 400
    with pytest.raises(exports.ExportError):
        exports.request_export(user, "bogus", MAR1, MAR2)
    job = client.post(f"{ADMIN}/exports", body, format="json").json()
    ExportJob.objects.filter(pk=job["id"]).update(expires_at=datetime.now(UTC) - timedelta(hours=1))
    assert client.get(f"{ADMIN}/exports/{job['id']}/download").status_code == 410
    assert exports.delete_expired() == 1
    queued = exports.request_export(user, "sales", MAR1, MAR2)
    assert client.get(f"{ADMIN}/exports/{queued.pk}/download").status_code == 410
    built = exports.build(queued.pk)
    assert built.status == ExportJob.READY
    assert exports.build(queued.pk).pk == built.pk  # a second run changes nothing


def test_the_export_is_still_queued_when_the_queue_is_down() -> None:
    from kombu.exceptions import OperationalError

    client, _ = client_for("manager")
    with mock.patch.object(tasks.build_export, "delay", side_effect=OperationalError("down")):
        made = client.post(f"{ADMIN}/exports", export_body(), format="json")
    assert made.status_code == 201 and made.json()["status"] == "queued"


# ---- jobs -----------------------------------------------------------------------------------


def test_the_background_jobs_run() -> None:
    paid_order(["A1"])
    assert tasks.build_summaries() == {"days": 0, "exports_removed": 0}
    assert tasks.send_daily_email() is False
    user = make_user("manager")
    job = exports.request_export(user, "sales", MAR1, MAR2)
    assert tasks.build_export(str(job.pk)) == {"id": str(job.pk), "status": "ready"}


def test_the_send_time_must_be_a_real_time_of_day() -> None:
    from venue_ticketing.tenant_setup import services as setup
    from venue_ticketing.tenant_setup.services import SetupError

    owner = make_user("owner")
    setup.update_settings(owner, {"daily_report_time": "07:30"})
    assert TenantSettings.load().daily_report_time == time(7, 30)
    for bad in ("25:00", "7", "soon", ""):
        with pytest.raises(SetupError, match="enter a time"):
            setup.update_settings(owner, {"daily_report_time": bad})


def test_the_daily_email_waits_for_the_minute_not_just_the_hour() -> None:
    enable_email()
    tenant = TenantSettings.load()
    tenant.daily_report_time = time(8, 45)
    tenant.save()
    mail.outbox.clear()
    # 08:30 in Colombo is before 08:45, so nothing goes yet.
    assert emails.send_daily(datetime(2030, 3, 2, 3, 0, tzinfo=UTC)) is False
    assert emails.send_daily(datetime(2030, 3, 2, 3, 30, tzinfo=UTC)) is True
