from datetime import timedelta

import pytest
from sqlalchemy import select

from app.models import (
    AlertEpisode,
    AppSetting,
    NotificationDelivery,
    PollRun,
    Printer,
    ReplacementCandidate,
    SupplyReading,
)
from app.services import monitoring
from app.services.monitoring import (
    _reconcile_alerts,
    _record_readings_and_candidates,
    cleanup_old_history,
    save_result,
    utcnow,
)


def test_retention_prunes_old_runs_and_readings_but_keeps_recent_data(db_session):
    printer = Printer(name="Retention fixture", address="192.168.1.220")
    db_session.add(printer)
    db_session.flush()
    old = utcnow() - timedelta(days=91)
    recent = utcnow() - timedelta(days=2)
    db_session.add_all(
        [
            PollRun(
                printer_id=printer.id,
                started_at=old,
                completed_at=old,
                outcome="success",
            ),
            PollRun(
                printer_id=printer.id,
                started_at=recent,
                completed_at=recent,
                outcome="success",
            ),
            SupplyReading(
                printer_id=printer.id,
                supply_key="toner:black",
                observed_at=old,
                source="test",
                percent=10,
                supply={"name": "Black toner"},
            ),
            SupplyReading(
                printer_id=printer.id,
                supply_key="toner:black",
                observed_at=recent,
                source="test",
                percent=15,
                supply={"name": "Black toner"},
            ),
        ]
    )
    db_session.commit()

    assert cleanup_old_history(db_session) == (1, 1)
    assert len(db_session.scalars(select(PollRun)).all()) == 1
    assert len(db_session.scalars(select(SupplyReading)).all()) == 1


def test_successful_poll_clears_previous_error_and_reaches_printer(db_session):
    printer = Printer(
        name="Recovered printer",
        address="192.168.1.230",
        consecutive_failures=1,
        current_observation={
            "last_error": "Previous SNMP and web collection failure",
            "communication_status": "degraded",
        },
    )
    db_session.add(printer)
    db_session.flush()

    result = monitoring.Collected(
        "km_bizhub_758_web",
        operational_status="ready",
        activity="sleeping",
        components={"printer": "ready"},
        observed_sections=["identity", "status", "activity", "alerts"],
    )
    save_result(db_session, printer, result, utcnow())

    assert "last_error" not in printer.current_observation
    assert printer.current_observation["communication_status"] == "reachable"
    assert printer.current_observation["activity"] == "sleeping"
    assert printer.consecutive_failures == 0


@pytest.mark.asyncio
async def test_automatic_collection_falls_back_from_snmp_to_web(monkeypatch):
    calls = []

    async def snmp(_address, _community):
        calls.append("snmp")
        raise TimeoutError("SNMP not enabled")

    async def web(_address, adapter):
        calls.append(adapter)
        return monitoring.Collected(
            "hp_p2055_web",
            operational_status="ready",
            observed_sections=["identity", "status", "supplies"],
        )

    monkeypatch.setattr(monitoring, "collect_snmp", snmp)
    monkeypatch.setattr(monitoring, "collect_web", web)
    printer = Printer(
        name="Fallback fixture",
        address="192.168.1.221",
        model="HP LaserJet P2055dn",
        collection_mode="auto",
    )

    result = await monitoring.collect_printer(printer)

    assert calls == ["snmp", "hp_p2055"]
    assert result.source == "hp_p2055_web+snmp_failed"


@pytest.mark.asyncio
async def test_automatic_collection_supplements_unknown_snmp_toner(monkeypatch):
    async def snmp(_address, _community):
        return monitoring.Collected(
            "snmp_v2c",
            model="HP ETHERNET JETDIRECT",
            operational_status="ready",
            components={"printer": "ready"},
            supplies=[
                {
                    "key": "1.1",
                    "name": "Black cartridge",
                    "kind": "toner",
                    "color": "black",
                    "percent": None,
                    "state": "unknown",
                }
            ],
            observed_sections=["identity", "status", "supplies", "alerts"],
        )

    async def web(_address, _adapter):
        return monitoring.Collected(
            "hp_p2055_web",
            model="HP LaserJet P2055dn",
            operational_status="ready",
            components={"printer": "ready"},
            supplies=[
                {
                    "key": "toner:black",
                    "name": "Black toner",
                    "kind": "toner",
                    "color": "black",
                    "percent": 23,
                    "state": "ok",
                }
            ],
            observed_sections=["identity", "status", "supplies", "alerts"],
        )

    monkeypatch.setattr(monitoring, "collect_snmp", snmp)
    monkeypatch.setattr(monitoring, "collect_web", web)
    printer = Printer(
        name="HP supplement fixture",
        address="192.168.1.224",
        collection_mode="auto",
        web_adapter="hp_p2055",
    )

    result = await monitoring.collect_printer(printer)

    assert result.source == "snmp_v2c+hp_p2055_web"
    assert result.model == "HP LaserJet P2055dn"
    assert len(result.supplies) == 1
    assert result.supplies[0]["percent"] == 23


@pytest.mark.asyncio
async def test_automatic_collection_uses_web_activity_when_snmp_is_idle(monkeypatch):
    calls = []

    async def snmp(_address, _community):
        return monitoring.Collected(
            "snmp_v2c",
            operational_status="ready",
            activity="idle",
            supplies=[{"kind": "toner", "percent": 80}],
            observed_sections=["status", "activity", "supplies"],
        )

    async def web(_address, adapter):
        calls.append(adapter)
        return monitoring.Collected(
            "hp_p2055_web",
            operational_status="ready",
            activity="sleeping",
            observed_sections=["status", "activity"],
        )

    monkeypatch.setattr(monitoring, "collect_snmp", snmp)
    monkeypatch.setattr(monitoring, "collect_web", web)
    printer = Printer(
        name="HP activity fixture",
        address="192.168.1.226",
        model="HP LaserJet P2055dn",
        collection_mode="auto",
    )

    result = await monitoring.collect_printer(printer)

    assert calls == ["hp_p2055"]
    assert result.activity == "sleeping"


@pytest.mark.asyncio
async def test_automatic_collection_skips_unavailable_web_activity_adapter(monkeypatch):
    async def snmp(_address, _community):
        return monitoring.Collected(
            "snmp_v2c",
            operational_status="ready",
            supplies=[{"kind": "toner", "percent": 80}],
            observed_sections=["status", "activity", "supplies"],
        )

    async def web(*_args):
        raise AssertionError("unsupported printer must not trigger a web poll")

    monkeypatch.setattr(monitoring, "collect_snmp", snmp)
    monkeypatch.setattr(monitoring, "collect_web", web)
    printer = Printer(
        name="Unsupported activity fixture",
        address="192.168.1.227",
        model="Generic SNMP printer",
        collection_mode="auto",
    )

    result = await monitoring.collect_printer(printer)

    assert result.activity is None
    assert result.source == "snmp_v2c"


@pytest.mark.asyncio
async def test_automatic_collection_keeps_mib_warnings_and_adds_web_errors(monkeypatch):
    async def snmp(_address, _community):
        return monitoring.Collected(
            "snmp_v2c",
            operational_status="warning",
            components={"printer": "warning"},
            alerts=[
                {
                    "key": "snmp:paper",
                    "severity": "warning",
                    "message": "Paper tray low",
                }
            ],
            observed_sections=["identity", "status", "supplies", "alerts"],
        )

    async def web(_address, _adapter):
        return monitoring.Collected(
            "ricoh_im_c4510_web",
            operational_status="error",
            components={"printer": "error"},
            alerts=[
                {
                    "key": "web:paper-out",
                    "severity": "error",
                    "message": "Paper tray is empty",
                }
            ],
            observed_sections=["identity", "status", "alerts"],
        )

    monkeypatch.setattr(monitoring, "collect_snmp", snmp)
    monkeypatch.setattr(monitoring, "collect_web", web)
    printer = Printer(
        name="Ricoh supplement fixture",
        address="192.168.1.225",
        collection_mode="auto",
        web_adapter="ricoh_im_c4510",
    )

    result = await monitoring.collect_printer(printer)

    assert result.operational_status == "error"
    assert result.components["printer"] == "error"
    assert {item["message"] for item in result.alerts} == {
        "Paper tray low",
        "Paper tray is empty",
    }


@pytest.mark.asyncio
async def test_automatic_collection_uses_web_ready_status_but_keeps_snmp_warnings(
    monkeypatch,
):
    async def snmp(_address, _community):
        return monitoring.Collected(
            "snmp_v2c",
            operational_status="warning",
            components={"printer": "warning"},
            alerts=[
                {
                    "key": "snmp:tray",
                    "severity": "warning",
                    "message": "No Paper Tray3",
                },
                {
                    "key": "snmp:sleep",
                    "severity": "warning",
                    "message": "Sleep",
                },
            ],
            observed_sections=["identity", "status", "alerts"],
        )

    async def web(_address, _adapter):
        return monitoring.Collected(
            "km_bizhub_758_web",
            operational_status="ready",
            components={"printer": "ready"},
            observed_sections=["identity", "status", "alerts"],
        )

    monkeypatch.setattr(monitoring, "collect_snmp", snmp)
    monkeypatch.setattr(monitoring, "collect_web", web)
    printer = Printer(
        name="Bizhub status fixture",
        address="192.168.1.226",
        collection_mode="auto",
        web_adapter="km_758",
    )

    result = await monitoring.collect_printer(printer)

    assert result.operational_status == "ready"
    assert result.components["printer"] == "ready"
    assert {item["message"] for item in result.alerts} == {
        "No Paper Tray3",
        "Sleep",
    }


@pytest.mark.asyncio
async def test_automatic_collection_keeps_snmp_errors_over_web_ready(monkeypatch):
    async def snmp(_address, _community):
        return monitoring.Collected(
            "snmp_v2c",
            operational_status="error",
            components={"printer": "error"},
            alerts=[
                {
                    "key": "snmp:fuser",
                    "severity": "error",
                    "message": "Fuser failure",
                }
            ],
            observed_sections=["identity", "status", "alerts"],
        )

    async def web(_address, _adapter):
        return monitoring.Collected(
            "km_bizhub_758_web",
            operational_status="ready",
            components={"printer": "ready"},
            observed_sections=["identity", "status", "alerts"],
        )

    monkeypatch.setattr(monitoring, "collect_snmp", snmp)
    monkeypatch.setattr(monitoring, "collect_web", web)
    printer = Printer(
        name="Bizhub error fixture",
        address="192.168.1.227",
        collection_mode="auto",
        web_adapter="km_758",
    )

    result = await monitoring.collect_printer(printer)

    assert result.operational_status == "error"
    assert result.components["printer"] == "error"
    assert result.alerts[0]["message"] == "Fuser failure"


def test_low_toner_alert_has_recovery_hysteresis(db_session):
    printer = Printer(name="Alert fixture", address="192.168.1.222")
    db_session.add(printer)
    db_session.flush()

    def observation(percent):
        return monitoring.Collected(
            "test",
            operational_status="ready",
            supplies=[
                {
                    "key": "toner:black",
                    "name": "Black toner",
                    "kind": "toner",
                    "percent": percent,
                    "state": "ok",
                }
            ],
            observed_sections=["status", "alerts", "supplies"],
        )

    _reconcile_alerts(db_session, printer, observation(20), threshold=20)
    db_session.commit()
    alert = db_session.query(AlertEpisode).filter_by(resolved_at=None).one()
    assert alert.message == "Black toner is at 20%"

    _reconcile_alerts(db_session, printer, observation(22), threshold=20)
    db_session.commit()
    assert alert.resolved_at is None

    _reconcile_alerts(db_session, printer, observation(24), threshold=20)
    db_session.commit()
    assert alert.resolved_at is not None


def test_discord_supply_alerts_only_queue_at_five_percent_and_when_empty(db_session):
    printer = Printer(name="Discord supply fixture", address="192.168.1.229")
    db_session.add(printer)
    db_session.flush()

    def observation(percent, state="ok"):
        return monitoring.Collected(
            "test",
            supplies=[
                {
                    "key": "toner:black",
                    "name": "Black toner",
                    "kind": "toner",
                    "percent": percent,
                    "state": state,
                }
            ],
            observed_sections=["alerts", "supplies"],
        )

    _reconcile_alerts(db_session, printer, observation(20), threshold=20)
    db_session.commit()
    assert db_session.query(NotificationDelivery).count() == 0

    _reconcile_alerts(db_session, printer, observation(5), threshold=20)
    db_session.commit()
    low_delivery = db_session.query(NotificationDelivery).one()
    assert low_delivery.payload["notification_category"] == "supply_low"
    assert low_delivery.payload["message"] == "Black toner is at 5%"

    _reconcile_alerts(db_session, printer, observation(4), threshold=20)
    db_session.commit()
    assert db_session.query(NotificationDelivery).count() == 1

    _reconcile_alerts(db_session, printer, observation(0, "empty"), threshold=20)
    db_session.commit()
    assert {
        row.payload["notification_category"]
        for row in db_session.query(NotificationDelivery).all()
    } == {"supply_low", "supply_empty"}


def test_waste_toner_capacity_is_not_classified_as_low_toner(db_session):
    printer = Printer(name="Ricoh waste toner fixture", address="192.168.1.233")
    result = monitoring.Collected(
        "snmp",
        supplies=[
            {
                "key": "toner:waste",
                "name": "Resttoner",
                "kind": "waste_container",
                "percent": 5,
                "state": "ok",
            }
        ],
        observed_sections=["supplies", "alerts"],
    )

    assert monitoring._normalize_alerts(printer, result, threshold=20) == {}


def test_discord_supply_notifications_preserve_each_low_supply(db_session):
    printer = Printer(name="Multiple supply fixture", address="192.168.1.231")
    db_session.add(printer)
    db_session.flush()
    result = monitoring.Collected(
        "test",
        supplies=[
            {
                "key": "toner:cyan",
                "name": "Cyan toner",
                "kind": "toner",
                "percent": 5,
                "state": "ok",
            },
            {
                "key": "toner:magenta",
                "name": "Magenta toner",
                "kind": "toner",
                "percent": 4,
                "state": "ok",
            },
        ],
        observed_sections=["supplies"],
    )

    _reconcile_alerts(db_session, printer, result, threshold=20)
    db_session.commit()

    assert {
        row.payload["message"] for row in db_session.query(NotificationDelivery).all()
    } == {"Cyan toner is at 5%", "Magenta toner is at 4%"}


def test_discord_low_supply_alert_sends_once_until_the_issue_resolves(db_session):
    printer = Printer(name="Supply episode fixture", address="192.168.1.232")
    db_session.add(printer)
    db_session.flush()

    def observation(percent):
        return monitoring.Collected(
            "test",
            supplies=[
                {
                    "key": "toner:black",
                    "name": "Black toner",
                    "kind": "toner",
                    "percent": percent,
                    "state": "ok",
                }
            ],
            observed_sections=["alerts", "supplies"],
        )

    _reconcile_alerts(db_session, printer, observation(5), threshold=20)
    _reconcile_alerts(db_session, printer, observation(10), threshold=20)
    _reconcile_alerts(db_session, printer, observation(5), threshold=20)
    db_session.commit()

    assert db_session.query(NotificationDelivery).count() == 1


def test_discord_paper_and_system_alerts_ignore_empty_trays_but_notify_stops(
    db_session,
):
    printer = Printer(name="Discord failure fixture", address="192.168.1.230")
    db_session.add(printer)
    db_session.flush()

    spare_tray = monitoring.Collected(
        "snmp",
        operational_status="error",
        alerts=[
            {"key": "snmp:tray3", "severity": "error", "message": "No Paper Tray3"},
            {"key": "snmp:tray4", "severity": "warning", "message": "Paper tray low"},
        ],
        observed_sections=["alerts"],
    )
    _reconcile_alerts(db_session, printer, spare_tray, threshold=20)
    db_session.commit()
    assert db_session.query(NotificationDelivery).count() == 0

    empty_tray = monitoring.Collected(
        "web",
        operational_status="error",
        alerts=[
            {
                "key": "web:paper-out",
                "severity": "error",
                "message": "Paper tray is empty",
            }
        ],
        observed_sections=["alerts"],
    )
    _reconcile_alerts(db_session, printer, empty_tray, threshold=20)
    db_session.commit()
    assert db_session.query(NotificationDelivery).count() == 0

    paper_stop = monitoring.Collected(
        "web",
        operational_status="error",
        alerts=[
            {
                "key": "web:paper-jam",
                "severity": "error",
                "message": "Paper jam in tray 2",
            }
        ],
        observed_sections=["alerts"],
    )
    _reconcile_alerts(db_session, printer, paper_stop, threshold=20)
    db_session.commit()
    paper_delivery = db_session.query(NotificationDelivery).one()
    assert paper_delivery.payload["notification_category"] == "paper_stop"
    assert paper_delivery.payload["message"] == "Paper jam in tray 2"

    system_failure = monitoring.Collected(
        "snmp",
        operational_status="error",
        alerts=[
            {
                "key": "snmp:system",
                "severity": "error",
                "message": "Fuser system failure",
            }
        ],
        observed_sections=["alerts"],
    )
    _reconcile_alerts(db_session, printer, system_failure, threshold=20)
    db_session.commit()
    deliveries = db_session.query(NotificationDelivery).all()
    assert [row.payload["notification_category"] for row in deliveries] == [
        "paper_stop",
        "system_failure",
    ]


@pytest.mark.parametrize(
    "message",
    [
        "Paper tray is empty",
        "Paper out",
        "Paper exhausted",
        "No Paper Tray3",
        "Der mangler papir",
        "Papir opbrugt",
    ],
)
def test_empty_tray_messages_are_not_classified_as_paper_stops(message):
    alert = {"key": "web:paper-out", "severity": "error", "message": message}

    assert monitoring.alert_notification_category(alert, "error") is None


@pytest.mark.asyncio
@pytest.mark.parametrize("category", [None, "supply_low"])
async def test_delivery_suppresses_uncategorized_or_disabled_automatic_alerts(
    db_session, monkeypatch, category
):
    from app import database

    db_session.add(
        AppSetting(key="discord_notifications", value={"value": {"supply_low": False}})
    )
    db_session.add(
        AppSetting(
            key="discord_webhook",
            value={"encrypted": "not needed for a suppressed message"},
        )
    )
    db_session.add(
        NotificationDelivery(
            event_key=f"suppressed:{category}",
            payload={
                "printer": "Test printer",
                "message": "Test alert",
                "notification_category": category,
            },
        )
    )
    db_session.commit()
    monkeypatch.setattr(database, "SessionLocal", lambda: db_session)

    await monitoring.deliver_pending()

    delivery = db_session.query(NotificationDelivery).one()
    assert delivery.status == "disabled"
    assert delivery.attempts == 0


def test_discord_alert_message_is_readable_and_uses_discord_local_time():
    payload = {
        "printer": "Lokale62",
        "address": "192.168.12.39",
        "severity": "warning",
        "transition": "opened",
        "message": "Black toner is at 17%",
        "timestamp": "2026-11-25T09:55:38.621260+00:00",
    }

    content = monitoring._format_discord_message(payload)

    assert content.startswith("🟠 **WARNING — Lokale62**")
    assert "New issue: Black toner is at 17%" in content
    assert "**Printer IP:** `192.168.12.39`" in content
    assert "<t:" in content and ":f>" in content
    assert payload["timestamp"] not in content

    payload["transition"] = "recovered"
    recovered = monitoring._format_discord_message(payload)
    assert recovered.startswith("✅ **RECOVERED — Lokale62**")
    assert "Issue cleared: Black toner is at 17%" in recovered


@pytest.mark.asyncio
async def test_manual_test_delivery_ignores_alert_preferences(db_session, monkeypatch):
    from app import database
    from app.security import encrypt_secret

    sent = []
    webhook = "https://discord.com/api/webhooks/123/test"

    class FakeResponse:
        status_code = 204
        headers = {}

    class FakeClient:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def post(self, url, json):
            sent.append((url, json))
            return FakeResponse()

    db_session.add(
        AppSetting(
            key="discord_notifications",
            value={
                "value": {
                    "supply_low": False,
                    "supply_empty": False,
                    "system_failure": False,
                    "paper_stop": False,
                }
            },
        )
    )
    db_session.add(
        AppSetting(key="discord_webhook", value={"encrypted": encrypt_secret(webhook)})
    )
    db_session.add(
        NotificationDelivery(
            event_key="manual-test",
            payload={"message": "Test notification", "notification_category": "test"},
        )
    )
    db_session.commit()
    monkeypatch.setattr(database, "SessionLocal", lambda: db_session)
    monkeypatch.setattr(monitoring.httpx, "AsyncClient", FakeClient)

    await monitoring.deliver_pending()

    delivery = db_session.query(NotificationDelivery).one()
    assert delivery.status == "delivered"
    assert sent[0][0] == webhook
    assert sent[0][1]["content"].startswith("🧪 **Printer Watcher test**")


def test_toner_level_jump_creates_one_replacement_suggestion(db_session):
    printer = Printer(name="Replacement fixture", address="192.168.1.223")
    db_session.add(printer)
    db_session.flush()

    def observation(percent):
        return monitoring.Collected(
            "test",
            supplies=[
                {
                    "key": "toner:black",
                    "name": "Black toner",
                    "kind": "toner",
                    "percent": percent,
                    "state": "ok",
                }
            ],
            observed_sections=["supplies"],
        )

    _record_readings_and_candidates(db_session, printer, observation(10))
    _record_readings_and_candidates(db_session, printer, observation(40))
    _record_readings_and_candidates(db_session, printer, observation(80))
    db_session.commit()

    candidates = db_session.query(ReplacementCandidate).all()
    assert len(candidates) == 1
    assert candidates[0].status == "pending"
    assert candidates[0].evidence["previous_percent"] == 10
    assert candidates[0].evidence["current_percent"] == 40
