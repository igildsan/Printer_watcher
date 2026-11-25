from datetime import timedelta

import pytest
from sqlalchemy import select

from app.models import (
    AlertEpisode,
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
