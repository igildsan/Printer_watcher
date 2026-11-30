import pytest
from sqlalchemy import select

from app import database
from app.models import AlertEpisode, NotificationDelivery, Printer
from app.services.monitoring import Collected, _reconcile_alerts, deliver_pending


def test_standard_alert_can_be_enabled_before_a_printer_reports_it(client, db_session):
    settings = client.get("/api/settings").json()
    standard = {item["key"]: item for item in settings["notification_types"]}
    assert standard["snmp_30208"]["label"] == "Stapler jam"
    assert standard["snmp_30208"]["discord"] is None
    assert standard["snmp_30208"]["toast"] is None

    response = client.patch(
        "/api/settings",
        json={
            "notification_preferences": {
                "discord": {"snmp_30208": True},
                "toast": {"snmp_30208": False},
            }
        },
    )
    assert response.status_code == 200
    printer = Printer(name="Office", address="192.168.1.250")
    db_session.add(printer)
    db_session.flush()
    _reconcile_alerts(
        db_session,
        printer,
        Collected(
            "snmp",
            alerts=[
                {
                    "key": "snmp:8:30208",
                    "severity": "warning",
                    "message": "Staples stuck inside finisher",
                }
            ],
            observed_sections=["alerts"],
        ),
        20,
    )
    db_session.commit()
    pending = db_session.scalars(select(NotificationDelivery)).one()
    assert pending.payload["notification_type"] == "snmp_30208"
    alerts = client.get("/api/alerts/critical-active?all_types=true").json()["items"]
    assert alerts[0]["notification_type"] == "snmp_30208"
    assert alerts[0]["toast_enabled"] is False


def test_discovered_types_can_be_configured_independently(client, db_session):
    printer = Printer(name="Office", address="192.168.1.250")
    db_session.add(printer)
    db_session.flush()
    db_session.add(
        AlertEpisode(
            printer_id=printer.id,
            alert_key="snmp:5:999",
            severity="warning",
            message="Finisher needs service",
        )
    )
    db_session.commit()

    def types():
        return {
            item["label"]: item
            for item in client.get("/api/settings").json()["notification_types"]
        }

    discovered = types()["Finisher needs service"]
    assert not discovered["discord"] and not discovered["toast"]
    key = discovered["key"]
    response = client.patch(
        "/api/settings", json={"notification_preferences": {"discord": {key: True}}}
    )
    assert response.status_code == 200
    assert types()["Finisher needs service"]["discord"]
    assert not types()["Finisher needs service"]["toast"]

    # A recurring SNMP code can occupy a different row in the printer alert table.
    _reconcile_alerts(
        db_session,
        printer,
        Collected(
            "snmp",
            alerts=[
                {
                    "key": "snmp:8:999",
                    "severity": "warning",
                    "message": "Finisher needs service",
                }
            ],
            observed_sections=["alerts"],
        ),
        20,
    )
    db_session.commit()
    pending = db_session.scalars(select(NotificationDelivery)).one()
    assert pending.payload["notification_type"] == key
    alerts = client.get("/api/alerts/critical-active?all_types=true").json()["items"]
    assert [item["notification_type"] for item in alerts] == [key]
    assert not alerts[0]["toast_enabled"]

    response = client.patch(
        "/api/settings", json={"notification_preferences": {"toast": {key: True}}}
    )
    assert response.status_code == 200
    assert types()["Finisher needs service"]["discord"]
    alerts = client.get("/api/alerts/critical-active?all_types=true").json()["items"]
    assert alerts[0]["toast_enabled"]


def test_two_errors_in_the_same_policy_group_are_independent(client, db_session):
    printer = Printer(name="Office", address="192.168.1.250")
    db_session.add(printer)
    db_session.flush()
    _reconcile_alerts(
        db_session,
        printer,
        Collected(
            "snmp",
            operational_status="error",
            alerts=[
                {
                    "key": "snmp:7:1001",
                    "severity": "error",
                    "message": "Fuser too cold",
                },
                {
                    "key": "snmp:8:1003",
                    "severity": "error",
                    "message": "Fuser timing error",
                },
            ],
            observed_sections=["alerts"],
        ),
        20,
    )
    db_session.commit()
    deliveries = db_session.scalars(select(NotificationDelivery)).all()
    assert {item.payload["notification_type"] for item in deliveries} == {
        "snmp_1001",
        "snmp_1003",
    }


def test_generic_snmp_code_keeps_each_distinct_message_discoverable(client, db_session):
    printer = Printer(name="Office", address="192.168.1.250")
    db_session.add(printer)
    db_session.flush()
    for message in ("Stapler needs service", "Bindery needs service"):
        _reconcile_alerts(
            db_session,
            printer,
            Collected(
                "snmp",
                alerts=[{"key": "snmp:7:1", "severity": "warning", "message": message}],
                observed_sections=["alerts"],
            ),
            20,
        )
        db_session.commit()

    settings = client.get("/api/settings").json()
    assert {"Stapler needs service", "Bindery needs service"} <= {
        item["label"] for item in settings["notification_types"]
    }
    alerts = client.get("/api/alerts/critical-active?all_types=true").json()["items"]
    assert [item["message"] for item in alerts] == ["Bindery needs service"]


@pytest.mark.asyncio
async def test_muting_a_type_cancels_its_pending_discord_delivery(
    client, db_session, monkeypatch
):
    webhook = client.patch(
        "/api/settings",
        json={"discord_webhook": "https://discord.com/api/webhooks/123/test-hook"},
    )
    assert webhook.status_code == 200
    printer = Printer(name="Office", address="192.168.1.250")
    db_session.add(printer)
    db_session.flush()
    alert = AlertEpisode(
        printer_id=printer.id,
        alert_key="snmp:7:1001",
        severity="error",
        message="Fuser too cold",
    )
    db_session.add(alert)
    db_session.flush()
    db_session.add(
        NotificationDelivery(
            event_key=f"{alert.id}:system_failure",
            payload={
                "message": alert.message,
                "severity": alert.severity,
                "notification_category": "system_failure",
            },
        )
    )
    db_session.commit()
    client.patch(
        "/api/settings",
        json={"notification_preferences": {"discord": {"snmp_1001": False}}},
    )
    monkeypatch.setattr(database, "SessionLocal", lambda: db_session)

    def unexpected_http_request(*args, **kwargs):
        pytest.fail("A muted alert must never open a Discord connection")

    monkeypatch.setattr(
        "app.services.monitoring.httpx.AsyncClient", unexpected_http_request
    )
    await deliver_pending()
    delivery = db_session.scalars(select(NotificationDelivery)).one()
    assert delivery.status == "disabled"
    assert delivery.attempts == 0
