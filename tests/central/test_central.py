"""Central admin: receiving events, health, features, packages and releases."""

import json
import urllib.error
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest import mock

import pytest
from django.test import override_settings
from rest_framework.test import APIClient

from tests.accounts.factories import make_user
from tests.booking.helpers import on_sale_occurrence, paid_order
from venue_ticketing.central import services, tasks
from venue_ticketing.central.models import AlertLog, Package, Release, Rollout, Tenant, TenantEvent
from venue_ticketing.central.services import CentralError
from venue_ticketing.core.features import ALL_FEATURES, is_enabled
from venue_ticketing.core.models import TenantSettings
from venue_ticketing.events import central_link
from venue_ticketing.events.models import OutboxEvent
from venue_ticketing.events.services import emit

pytestmark = pytest.mark.django_db

ADMIN = "/api/v1/admin/central"
NOW = datetime(2030, 3, 1, 12, 0, tzinfo=UTC)


def make_tenant(slug: str = "alpha", **kwargs: Any) -> tuple[Tenant, str]:
    """Register a tenant and return it with its secret."""
    return services.create_tenant(slug.title(), slug, "alpha.example", "eu", **kwargs)


def signed(tenant: Tenant, secret: str, payload: dict[str, Any], when: datetime = NOW) -> dict:
    """Headers and body for a request the tenant would send."""
    body = json.dumps(payload, separators=(",", ":")).encode()
    stamp = str(int(when.timestamp()))
    return {
        "data": body,
        "content_type": "application/json",
        "HTTP_X_TENANT_ID": tenant.slug,
        "HTTP_X_TIMESTAMP": stamp,
        "HTTP_X_SIGNATURE": central_link.sign(secret, stamp, body),
    }


def post_signed(path: str, tenant: Tenant, secret: str, payload: dict[str, Any]) -> Any:
    """Send a signed request to a central ingest endpoint, as of now."""
    return APIClient().generic("POST", path, **signed(tenant, secret, payload, services.db_now()))


def event(n: int, kind: str = "order.paid", at: str | None = None, **payload: Any) -> dict:
    """A tenant event as it appears in a batch."""
    stamp = at or f"2030-03-01T10:{n:02d}:00+00:00"
    return {
        "id": f"00000000-0000-0000-0000-{n:012d}",
        "type": kind,
        "payload": payload,
        "occurred_at": stamp,
    }


def client_for(role: str) -> APIClient:
    client = APIClient()
    client.force_authenticate(make_user(role))
    return client


# ---- tenants and secrets --------------------------------------------------------------------


def test_a_tenant_is_registered_with_a_secret_kept_only_encrypted() -> None:
    tenant, secret = make_tenant()
    assert tenant.secret_encrypted != secret and secret not in tenant.secret_encrypted
    assert services.tenant_secret(tenant) == secret
    with pytest.raises(CentralError):
        make_tenant()  # the same ID twice
    second, _ = make_tenant("beta")
    assert second.rollout_position == tenant.rollout_position + 1


# ---- signatures -----------------------------------------------------------------------------


def test_only_a_correctly_signed_fresh_request_from_an_active_tenant_is_accepted() -> None:
    tenant, secret = make_tenant()
    body = b"{}"
    stamp = str(int(NOW.timestamp()))
    good = central_link.sign(secret, stamp, body)
    assert services.verify_request("alpha", stamp, good, body, NOW) == tenant
    for slug, when, sig, text in [
        ("alpha", stamp, "0" * 64, body),  # wrong signature
        ("alpha", stamp, good, b'{"x":1}'),  # body changed
        ("alpha", str(int(NOW.timestamp()) - 3600), good, body),  # too old
        ("alpha", "soon", good, body),  # not a time
        ("nobody", stamp, good, body),  # unknown tenant
    ]:
        with pytest.raises(CentralError):
            services.verify_request(slug, when, sig, text, NOW)
    Tenant.objects.filter(pk=tenant.pk).update(status=Tenant.SUSPENDED)
    with pytest.raises(CentralError):
        services.verify_request("alpha", stamp, good, body, NOW)


def test_the_ingest_endpoints_refuse_unsigned_and_badly_signed_requests() -> None:
    tenant, _ = make_tenant()
    client = APIClient()
    assert client.post("/api/v1/central/ingest/events", {}, format="json").status_code == 400
    bad = post_signed("/api/v1/central/ingest/heartbeat", tenant, "wrong-secret", {})
    assert bad.status_code == 400
    # A body that is not JSON is refused too, even when it is signed.
    secret = services.tenant_secret(tenant)
    when = services.db_now()
    headers = signed(tenant, secret, {}, when)
    headers["data"] = b"not json"
    headers["HTTP_X_SIGNATURE"] = central_link.sign(
        secret, headers["HTTP_X_TIMESTAMP"], b"not json"
    )
    assert client.generic("POST", "/api/v1/central/ingest/events", **headers).status_code == 400


@override_settings(CENTRAL_ADMIN_ENABLED=False)
def test_a_normal_tenant_deployment_does_not_serve_the_central_endpoints() -> None:
    tenant, secret = make_tenant()
    assert post_signed("/api/v1/central/ingest/events", tenant, secret, {}).status_code == 404
    assert client_for("owner").get(f"{ADMIN}/tenants").status_code == 404
    assert APIClient().get("/central/metrics").status_code == 404


# ---- events: applied once and in order ------------------------------------------------------


def test_a_batch_sent_twice_changes_the_figures_only_once() -> None:
    tenant, secret = make_tenant()
    batch = {"events": [event(1, total_minor=5000), event(2, total_minor=3000)]}
    first = post_signed("/api/v1/central/ingest/events", tenant, secret, batch)
    again = post_signed("/api/v1/central/ingest/events", tenant, secret, batch)
    assert first.json() == {"applied": 2} and again.json() == {"applied": 0}
    tenant.refresh_from_db()
    assert tenant.orders_paid == 2 and tenant.revenue_minor == 8000
    assert TenantEvent.objects.count() == 2 and tenant.last_event_at is not None


def test_events_in_a_batch_are_applied_oldest_first_and_every_type_counts() -> None:
    tenant, _ = make_tenant()
    later = event(2, "order.cancelled", at="2030-03-01T10:05:00+00:00")
    earlier = event(1, "order.paid", at="2030-03-01T10:01:00+00:00", total_minor=100)
    others = [
        event(3, "order.refunded"),
        event(4, "ticket.scanned"),
        event(5, "occurrence.published"),
        event(6, "occurrence.postponed"),  # stored, but no figure changes
    ]
    assert services.ingest_events(tenant, [later, earlier, *others]) == 6
    # Saved oldest first, whatever order the batch came in.
    saved = list(TenantEvent.objects.order_by("created_at"))
    assert [e.occurred_at for e in saved] == sorted(e.occurred_at for e in saved)
    assert saved[0].type == "order.paid"
    tenant.refresh_from_db()
    assert (
        tenant.orders_paid,
        tenant.orders_cancelled,
        tenant.orders_refunded,
        tenant.tickets_scanned,
        tenant.occurrences_published,
    ) == (1, 1, 1, 1, 1)


def test_a_malformed_event_is_refused() -> None:
    tenant, secret = make_tenant()
    broken = {"events": [{"id": "not-an-id", "type": "order.paid", "occurred_at": "x"}]}
    assert post_signed("/api/v1/central/ingest/events", tenant, secret, broken).status_code == 400


# ---- heartbeats and alert states ------------------------------------------------------------


def test_a_tenant_waits_then_is_healthy_then_late_then_silent() -> None:
    tenant, _ = make_tenant()
    assert services.health_state(tenant, NOW) == services.WAITING
    services.ingest_heartbeat(tenant, {"version": "1.0.0", "queue_size": 2}, NOW)
    assert tenant.alert_state == services.HEALTHY
    assert services.health_state(tenant, NOW + timedelta(minutes=4)) == services.LATE
    assert services.health_state(tenant, NOW + timedelta(minutes=11)) == services.SILENT


def test_a_heard_but_unwell_tenant_is_degraded() -> None:
    tenant, _ = make_tenant()
    services.ingest_heartbeat(tenant, {"version": "1", "db_ok": False}, NOW)
    assert tenant.alert_state == services.DEGRADED
    services.ingest_heartbeat(tenant, {"version": "1", "cache_ok": False}, NOW)
    assert tenant.alert_state == services.DEGRADED
    services.ingest_heartbeat(tenant, {"version": "1", "queue_size": 5000}, NOW)
    assert tenant.alert_state == services.DEGRADED
    services.ingest_heartbeat(tenant, {"version": "1"}, NOW)
    assert tenant.alert_state == services.HEALTHY


def test_a_tenant_that_stops_sending_is_marked_by_the_check_and_every_change_is_logged() -> None:
    tenant, _ = make_tenant()
    services.ingest_heartbeat(tenant, {"version": "1"}, NOW)
    suspended, _ = make_tenant("beta")
    Tenant.objects.filter(pk=suspended.pk).update(status=Tenant.SUSPENDED)
    assert services.check_tenants(NOW + timedelta(minutes=1)) == 0
    assert services.check_tenants(NOW + timedelta(minutes=5)) == 1
    assert services.check_tenants(NOW + timedelta(minutes=5)) == 0  # no change, nothing logged
    assert services.check_tenants(NOW + timedelta(minutes=20)) == 1
    tenant.refresh_from_db()
    assert tenant.alert_state == services.SILENT
    states = list(AlertLog.objects.filter(tenant=tenant).order_by("created_at"))
    assert [a.state for a in states] == [services.HEALTHY, services.LATE, services.SILENT]
    assert states[1].previous_state == services.HEALTHY


def test_the_check_runs_as_a_background_job() -> None:
    make_tenant()
    assert tasks.check_tenants_task() == 0


# ---- feature switches -----------------------------------------------------------------------


def test_a_tenant_without_a_package_has_every_feature_and_overrides_change_it() -> None:
    tenant, _ = make_tenant()
    assert services.effective_features(tenant) == list(ALL_FEATURES)
    services.set_feature(tenant, "scanning", False)
    assert "scanning" not in services.effective_features(tenant)
    package = Package.objects.create(name="Basic", features=["reports"])
    tenant.package = package
    tenant.feature_overrides = {"desk_sales": True, "scanning": False}
    assert services.effective_features(tenant) == ["desk_sales", "reports"]
    with pytest.raises(CentralError):
        services.set_feature(tenant, "teleport", True)


def test_a_feature_switch_changes_what_the_tenant_can_use() -> None:
    tenant, secret = make_tenant()
    owner = client_for("owner")
    assert owner.get("/api/v1/admin/scanners").status_code == 200
    assert is_enabled("scanning")

    services.set_feature(tenant, "scanning", False)
    answer = post_signed("/api/v1/central/ingest/heartbeat", tenant, secret, {"version": "1"})
    central_link.apply_features(answer.json()["features"])

    assert not is_enabled("scanning")
    refused = owner.get("/api/v1/admin/scanners")
    assert refused.status_code == 403 and "plan" in refused.json()["detail"]
    assert owner.get("/api/v1/admin/reports/seats").status_code == 200  # others stay on

    services.set_feature(tenant, "scanning", True)
    answer = post_signed("/api/v1/central/ingest/heartbeat", tenant, secret, {"version": "1"})
    central_link.apply_features(answer.json()["features"])
    assert owner.get("/api/v1/admin/scanners").status_code == 200


# ---- the tenant side: sending events and heartbeats ----------------------------------------


@pytest.fixture
def linked(settings: Any) -> tuple[Tenant, str]:
    """A tenant deployment wired to a central admin in the same database, over a test transport."""
    tenant, secret = make_tenant()
    settings.TENANT_ID = tenant.slug
    settings.CENTRAL_ADMIN_URL = "https://central.example"
    settings.CENTRAL_ADMIN_SECRET = secret

    def transport(path: str, payload: dict[str, Any], now: datetime) -> dict[str, Any]:
        reply = post_signed(path, tenant, secret, payload)
        if reply.status_code != 200:
            raise central_link.CentralError("refused")
        return dict(reply.json())

    with mock.patch.object(central_link, "transport", transport):
        yield tenant, secret


def test_nothing_is_sent_when_the_deployment_is_not_linked() -> None:
    emit("order.paid", {"total_minor": 1})
    assert not central_link.configured()
    assert central_link.send_pending() == 0
    assert central_link.send_heartbeat() is False


def test_waiting_events_reach_the_central_admin_and_are_then_marked_sent(
    linked: tuple[Tenant, str],
) -> None:
    tenant, _ = linked
    emit("order.paid", {"total_minor": 700})
    emit("ticket.scanned", {})
    assert central_link.send_pending() == 2
    assert central_link.send_pending() == 0  # nothing left
    assert not OutboxEvent.objects.filter(sent_to_central_at__isnull=True).exists()
    tenant.refresh_from_db()
    assert tenant.orders_paid == 1 and tenant.tickets_scanned == 1 and tenant.revenue_minor == 700


def test_events_wait_when_the_central_admin_is_down_and_go_later(
    linked: tuple[Tenant, str],
) -> None:
    tenant, _ = linked
    emit("order.paid", {"total_minor": 1})
    with mock.patch.object(
        central_link, "transport", side_effect=central_link.CentralError("down")
    ):
        assert central_link.send_pending() == 0
        assert central_link.send_heartbeat() is False
    assert OutboxEvent.objects.filter(sent_to_central_at__isnull=True).count() == 1
    assert central_link.send_pending() == 1
    tenant.refresh_from_db()
    assert tenant.orders_paid == 1


def test_a_heartbeat_reports_the_state_and_brings_the_features_back(
    linked: tuple[Tenant, str],
) -> None:
    tenant, _ = linked
    emit("order.paid", {})
    services.set_feature(tenant, "reports", False)
    assert central_link.send_heartbeat() is True
    tenant.refresh_from_db()
    assert tenant.version == "1.0.0" and tenant.queue_size == 1 and tenant.db_ok and tenant.cache_ok
    assert not is_enabled("reports")
    assert "reports" not in (TenantSettings.load().enabled_features or [])


def test_applying_the_same_features_twice_writes_nothing_new() -> None:
    central_link.apply_features(["reports"])
    stamp = TenantSettings.load().updated_at
    central_link.apply_features(["reports"])
    assert TenantSettings.load().updated_at == stamp
    central_link.apply_features(None)
    assert is_enabled("scanning")


def test_the_background_jobs_for_the_central_link_run(linked: tuple[Tenant, str]) -> None:
    from venue_ticketing.events import tasks as event_tasks

    emit("order.paid", {})
    assert event_tasks.send_to_central() == 1
    assert event_tasks.send_heartbeat() is True


def test_the_real_transport_signs_the_request_and_turns_failures_into_central_errors(
    settings: Any,
) -> None:
    settings.TENANT_ID = "alpha"
    settings.CENTRAL_ADMIN_URL = "https://central.example/"
    settings.CENTRAL_ADMIN_SECRET = "s3cret"
    response = mock.MagicMock()
    response.__enter__.return_value.read.return_value = b'{"ok": true}'
    with mock.patch("urllib.request.urlopen", return_value=response) as opened:
        assert central_link._post("/x", {"a": 1}, NOW) == {"ok": True}
    sent = opened.call_args.args[0]
    assert sent.full_url == "https://central.example/x"
    stamp = str(int(NOW.timestamp()))
    assert sent.get_header("X-signature") == central_link.sign("s3cret", stamp, sent.data)
    response.__enter__.return_value.read.return_value = b""
    with mock.patch("urllib.request.urlopen", return_value=response):
        assert central_link._post("/x", {}, NOW) == {}
    for failure in (urllib.error.URLError("down"), TimeoutError(), ValueError("bad")):
        with (
            mock.patch("urllib.request.urlopen", side_effect=failure),
            pytest.raises(central_link.CentralError),
        ):
            central_link._post("/x", {}, NOW)


def test_real_business_changes_write_the_events_the_central_admin_counts() -> None:
    from venue_ticketing.tickets import scanning

    occurrence = on_sale_occurrence()
    order, _ = paid_order(["A1"], occurrence=occurrence)
    kinds = list(OutboxEvent.objects.values_list("type", flat=True))
    assert "occurrence.published" in kinds and "order.paid" in kinds
    paid = OutboxEvent.objects.get(type="order.paid").payload
    assert paid["total_minor"] == order.total_minor and paid["channel"] == order.channel
    assert scanning  # the scan events are covered in the scanning tests


# ---- staff screens' API ---------------------------------------------------------------------


def test_only_central_owners_can_see_or_change_tenants() -> None:
    assert client_for("manager").get(f"{ADMIN}/tenants").status_code == 403
    assert client_for("box_office").get(f"{ADMIN}/tenants").status_code == 403
    assert APIClient().get(f"{ADMIN}/tenants").status_code in (401, 403)
    owner = client_for("owner")
    assert owner.get(f"{ADMIN}/tenants").json() == []


def test_a_tenant_is_created_from_the_central_admin_and_appears_with_live_health(
    settings: Any,
) -> None:
    owner = client_for("owner")
    package = owner.post(
        f"{ADMIN}/packages",
        {"name": "Standard", "features": ["desk_sales", "reports"]},
        format="json",
    ).json()
    made = owner.post(
        f"{ADMIN}/tenants",
        {"name": "Hall One", "slug": "hall-one", "package_id": package["id"], "region": "eu"},
        format="json",
    )
    assert made.status_code == 201
    secret = made.json()["secret"]
    assert made.json()["state"] == "waiting" and made.json()["features"] == [
        "desk_sales",
        "reports",
    ]
    assert "secret" not in owner.get(f"{ADMIN}/tenants").json()[0]

    # The new deployment is given its ID and secret, and its first heartbeat arrives.
    tenant = Tenant.objects.get(slug="hall-one")
    reply = post_signed("/api/v1/central/ingest/heartbeat", tenant, secret, {"version": "1.0.0"})
    assert reply.json() == {"features": ["desk_sales", "reports"]}
    listed = owner.get(f"{ADMIN}/tenants").json()[0]
    assert listed["state"] == "healthy" and listed["version"] == "1.0.0"
    assert listed["package"] == "Standard"

    duplicate = owner.post(f"{ADMIN}/tenants", {"name": "Again", "slug": "hall-one"}, format="json")
    assert duplicate.status_code == 400


def test_a_manager_in_the_central_admin_cannot_register_tenants_even_with_view_rights() -> None:
    # Viewing alone is not enough to create: the manage action is checked inside the view.
    view_only = make_user("manager")
    from venue_ticketing.access.models import RolePermission

    RolePermission.objects.update_or_create(
        role=view_only.role, action="central.view", defaults={"mode": "allowed"}
    )
    client = APIClient()
    client.force_authenticate(view_only)
    assert client.get(f"{ADMIN}/tenants").status_code == 200
    for path, body in [
        ("tenants", {"name": "X", "slug": "x"}),
        ("packages", {"name": "P", "features": []}),
        ("releases", {"version": "1"}),
    ]:
        assert client.post(f"{ADMIN}/{path}", body, format="json").status_code == 403


def test_a_tenant_can_be_changed_suspended_and_given_a_package_or_a_feature_switch() -> None:
    owner = client_for("owner")
    tenant, _ = make_tenant()
    package = Package.objects.create(name="Basic", features=["reports"])
    url = f"{ADMIN}/tenants/{tenant.pk}"
    changed = owner.patch(url, {"package_id": str(package.pk)}, format="json").json()
    assert changed["features"] == ["reports"]
    switched = owner.patch(url, {"feature": "scanning", "enabled": True}, format="json").json()
    assert switched["features"] == ["scanning", "reports"] or "scanning" in switched["features"]
    assert owner.patch(url, {"status": "suspended"}, format="json").json()["status"] == "suspended"
    assert owner.patch(url, {"package_id": None}, format="json").json()["package"] is None
    unknown = "00000000-0000-0000-0000-00000000dead"
    assert owner.patch(url, {"package_id": unknown}, format="json").status_code == 400
    assert owner.patch(f"{ADMIN}/tenants/{unknown}", {}, format="json").status_code == 404
    assert owner.patch(url, {"feature": "teleport"}, format="json").status_code == 400


def test_packages_can_be_listed_renamed_and_must_have_unique_names() -> None:
    owner = client_for("owner")
    one = owner.post(f"{ADMIN}/packages", {"name": "A", "features": ["reports"]}, format="json")
    owner.post(f"{ADMIN}/packages", {"name": "B", "features": []}, format="json")
    assert (
        owner.post(f"{ADMIN}/packages", {"name": "A", "features": []}, format="json").status_code
        == 400
    )
    listed = owner.get(f"{ADMIN}/packages").json()
    assert [p["name"] for p in listed["packages"]] == ["A", "B"]
    assert listed["features"] == list(ALL_FEATURES)
    url = f"{ADMIN}/packages/{one.json()['id']}"
    body = {"name": "A2", "description": "More", "features": ["reports", "exports"]}
    assert owner.put(url, body, format="json").json()["features"] == ["reports", "exports"]
    clash = {"name": "B", "features": []}
    assert owner.put(url, clash, format="json").status_code == 400
    bad = {"name": "Z", "features": ["reports", "reports", "teleport"]}
    assert owner.put(url, bad, format="json").status_code == 400
    dup = {"name": "Z", "features": ["reports", "reports"]}
    assert owner.put(url, dup, format="json").json()["features"] == ["reports"]
    missing = f"{ADMIN}/packages/00000000-0000-0000-0000-00000000dead"
    assert owner.put(missing, body, format="json").status_code == 404


# ---- releases and rollout -------------------------------------------------------------------


def test_a_release_is_rolled_out_one_tenant_at_a_time_after_the_one_before_is_healthy() -> None:
    first, _ = make_tenant("alpha")
    make_tenant("beta")
    release = services.create_release("1.1.0", "Fixes")
    with pytest.raises(CentralError):
        services.create_release("1.1.0")
    rollouts = {r.tenant.slug: r for r in release.rollouts.select_related("tenant")}
    assert {r.status for r in rollouts.values()} == {Rollout.PENDING}

    with pytest.raises(CentralError):  # the first tenant must go first
        services.approve_rollout(rollouts["beta"])
    services.approve_rollout(rollouts["alpha"])
    with pytest.raises(CentralError):
        services.approve_rollout(rollouts["alpha"])  # already approved

    # The first tenant updates and reports the new version, so its rollout is finished.
    services.ingest_heartbeat(first, {"version": "1.1.0"}, services.db_now())
    rollouts["alpha"].refresh_from_db()
    assert rollouts["alpha"].status == Rollout.DEPLOYED

    # An unwell first tenant holds the second back.
    services.ingest_heartbeat(first, {"version": "1.1.0", "db_ok": False}, services.db_now())
    with pytest.raises(CentralError):
        services.approve_rollout(rollouts["beta"])
    services.ingest_heartbeat(first, {"version": "1.1.0"}, services.db_now())
    services.approve_rollout(rollouts["beta"])

    # A third tenant waits while the second is still being updated.
    third, _ = make_tenant("gamma")
    later = Rollout.objects.create(release=release, tenant=third)
    with pytest.raises(CentralError):
        services.approve_rollout(later)
    assert str(first) == "Alpha" and str(Package(name="Basic")) == "Basic"


def test_releases_are_added_listed_and_approved_through_the_api() -> None:
    owner = client_for("owner")
    make_tenant("alpha")
    made = owner.post(f"{ADMIN}/releases", {"version": "2.0.0", "notes": "Big"}, format="json")
    assert made.status_code == 201 and made.json()["rollouts"][0]["status"] == "pending"
    assert owner.post(f"{ADMIN}/releases", {"version": "2.0.0"}, format="json").status_code == 400
    assert owner.get(f"{ADMIN}/releases").json()[0]["version"] == "2.0.0"
    rollout_id = made.json()["rollouts"][0]["id"]
    approved = owner.post(f"{ADMIN}/rollouts/{rollout_id}/approve")
    assert approved.json()["rollouts"][0]["status"] == "approved"
    assert owner.post(f"{ADMIN}/rollouts/{rollout_id}/approve").status_code == 400
    missing = "00000000-0000-0000-0000-00000000dead"
    assert owner.post(f"{ADMIN}/rollouts/{missing}/approve").status_code == 404
    assert Release.objects.count() == 1


# ---- the feed and the metrics ---------------------------------------------------------------


def test_the_feed_lists_recent_events_and_alert_changes() -> None:
    owner = client_for("owner")
    tenant, _ = make_tenant()
    services.ingest_events(tenant, [event(1, total_minor=1)])
    services.ingest_heartbeat(tenant, {"version": "1"}, services.db_now())
    feed = owner.get(f"{ADMIN}/feed").json()
    assert feed["events"][0]["type"] == "order.paid" and feed["events"][0]["tenant"] == "Alpha"
    assert feed["alerts"][0]["state"] == "healthy"


def test_the_metrics_show_each_tenants_health_and_need_the_token(settings: Any) -> None:
    tenant, _ = make_tenant()
    services.ingest_heartbeat(tenant, {"version": "1.2.3", "queue_size": 4}, services.db_now())
    settings.METRICS_TOKEN = ""
    assert APIClient().get("/central/metrics").status_code == 404
    settings.METRICS_TOKEN = "tok"
    assert APIClient().get("/central/metrics").status_code == 403
    page = APIClient().get("/central/metrics", HTTP_AUTHORIZATION="Bearer tok")
    text = page.content.decode()
    assert 'tenant_up{tenant="alpha",version="1.2.3"} 1' in text
    assert 'tenant_silent{tenant="alpha",version="1.2.3"} 0' in text
    assert 'tenant_outbox_waiting{tenant="alpha",version="1.2.3"} 4' in text


def test_the_central_menu_is_offered_only_by_the_central_deployment(settings: Any) -> None:
    owner = client_for("owner")
    assert owner.get("/api/v1/auth/me").json()["permissions"]["central.view"] == "allowed"
    settings.CENTRAL_ADMIN_ENABLED = False
    modes = owner.get("/api/v1/auth/me").json()["permissions"]
    assert modes["central.view"] == "not_allowed" and modes["central.manage"] == "not_allowed"
    assert modes["order.view"] == "allowed"
