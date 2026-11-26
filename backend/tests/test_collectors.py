import json

import httpx
import pytest

from app.collectors.network import normalize_address
from app.config import get_settings
from app.collectors.snmp import _activity_from_status, _classify_supply
from app.collectors.web import (
    _classify_activity,
    _classify_status,
    _alerts_from_text,
    collect_bizhub_4422,
    collect_bizhub_758,
    collect_hp,
    collect_ricoh_im_c4510,
)
from app.notification_policy import alert_notification_category


def test_private_address_validation():
    assert normalize_address(" 192.168.12.30 ") == "192.168.12.30"
    with pytest.raises(ValueError):
        normalize_address("127.0.0.1")
    with pytest.raises(ValueError):
        normalize_address("example.com")


def test_configured_printer_network_can_be_customized(monkeypatch):
    monkeypatch.setenv("ALLOWED_NETWORKS", "100.64.0.0/10")
    get_settings.cache_clear()
    try:
        assert normalize_address("100.64.12.30") == "100.64.12.30"
        with pytest.raises(ValueError):
            normalize_address("192.168.12.30")
    finally:
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_hp_parser_extracts_black_toner_and_status(fixture_dir):
    body = (fixture_dir / "hp-p2055-supply.html").read_text(encoding="utf-8")

    async def handle(_request):
        return httpx.Response(200, text=body, headers={"content-type": "text/html"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        result = await collect_hp("192.168.12.30", client)
    assert result.model == "HP LaserJet P2055dn"
    assert result.supplies[0]["percent"] == 23
    assert result.supplies[0]["color"] == "black"
    assert result.operational_status == "ready"


@pytest.mark.asyncio
async def test_bizhub_adapter_keeps_unknown_separate_from_zero(fixture_dir):
    body = json.loads(
        (fixture_dir / "bizhub-4422-status.json").read_text(encoding="utf-8")
    )

    async def handle(_request):
        return httpx.Response(200, json=body)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        result = await collect_bizhub_4422("192.168.12.31", client)
    toner = next(item for item in result.supplies if item["kind"] == "toner")
    drum = next(item for item in result.supplies if item["kind"] == "drum")
    unknown = next(
        item for item in result.supplies if item["name"] == "Waste Toner Bottle"
    )
    assert toner["percent"] == 59
    assert drum["percent"] == 36
    assert unknown["percent"] is None
    assert result.model == "Konica Minolta bizhub 4422"


def test_status_parser_does_not_treat_sleep_as_fault():
    assert _classify_status("Energy Saver Mode") == "sleeping"
    assert _classify_status("Paper exhausted") == "error"
    assert _classify_status("Advarsel menu") == "unknown"


def test_activity_sources_map_only_explicit_activity_states():
    assert _activity_from_status("3") == "idle"
    assert _activity_from_status("idle(3)") == "idle"
    assert _activity_from_status("4") == "printing"
    assert _activity_from_status("printing(4)") == "printing"
    assert _activity_from_status("5") == "warming_up"
    assert _activity_from_status("warmup(5)") == "warming_up"
    assert _activity_from_status("2") is None
    assert _activity_from_status("99") is None
    assert _classify_activity("Printer is printing") == "printing"
    assert _classify_activity("Energy saver mode") == "sleeping"
    assert _classify_activity("Warming up") == "warming_up"
    assert _classify_activity("Idle") == "idle"
    assert _classify_activity("Ready") is None


def test_activity_prefers_explicit_web_sleep_over_snmp_idle():
    from app.collectors.web import Collected
    from app.services.monitoring import _merge_collections

    merged = _merge_collections(
        Collected("snmp_v2c", activity="idle"),
        Collected("hp_p2055_web", activity="sleeping"),
    )
    assert merged.activity == "sleeping"

    printing = _merge_collections(
        Collected("snmp_v2c", activity="printing"),
        Collected("hp_p2055_web", activity="sleeping"),
    )
    assert printing.activity == "printing"


@pytest.mark.asyncio
async def test_snmp_activity_walk_failure_is_optional():
    from app.collectors.snmp import _walk_activity

    async def broken_walk(*_args, **_kwargs):
        raise TimeoutError("activity table unavailable")
        yield

    assert (
        await _walk_activity(
            None,
            None,
            None,
            None,
            broken_walk,
            lambda value: value,
            lambda value: value,
        )
        is None
    )


def test_supply_names_distinguish_waste_and_staple_from_toner():
    assert _classify_supply("Waste Toner Box")[0] == "waste_container"
    assert _classify_supply("Receptacle", 4) == ("waste_container", None)
    assert _classify_supply("Resttoner", 4) == ("waste_container", None)
    assert _classify_supply("Resttoner") == ("waste_container", None)
    assert _classify_supply("Staple Cartridge")[0] == "other"
    assert _classify_supply("Black toner cartridge")[0] == "toner"


@pytest.mark.asyncio
async def test_hp_parser_accepts_an_encoding_declaration(fixture_dir):
    body = (fixture_dir / "hp-p2055-supply.html").read_bytes()
    body = b'<?xml version="1.0" encoding="UTF-8"?>' + body

    async def handle(_request):
        return httpx.Response(200, content=body, headers={"content-type": "text/html"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        result = await collect_hp("192.168.12.30", client)
    assert result.supplies[0]["percent"] == 23


@pytest.mark.asyncio
async def test_ricoh_parser_ignores_menu_warning_and_finds_empty_tray():
    body = """<html><body>Advarsel System Status OK Toner Status OK
    Resttonerbeholder Status OK Kassette Papir opbrugt Modtagebakke Status OK
    </body></html>"""

    async def handle(_request):
        return httpx.Response(200, text=body)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        result = await collect_ricoh_im_c4510("192.168.12.38", client)
    assert result.operational_status == "error"
    assert result.components["system"] == "ready"
    assert result.components["kassette"] == "error"
    assert result.alerts[0]["message"] == "Paper tray is empty"


def test_ricoh_parser_recognizes_danish_paper_stop_as_a_notification():
    alerts = _alerts_from_text("Kassette 2 Papirstop")

    assert len(alerts) == 1
    assert alert_notification_category(alerts[0], "error") == "paper_stop"


@pytest.mark.asyncio
async def test_bizhub_758_xml_and_guest_status_cookie():
    body = b"""<?xml version="1.0" encoding="UTF-8"?>
    <root><model>Konica Minolta bizhub 758</model>
    <supply>Toner (Black) level 85</supply></root>"""
    final_cookie = None

    async def handle(request):
        nonlocal final_cookie
        if request.url.path == "/wcd/system_device.xml":
            final_cookie = request.headers.get("cookie", "")
            return httpx.Response(200, content=body)
        return httpx.Response(200, text="guest status")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        result = await collect_bizhub_758("192.168.12.37", client)
    assert result.model == "Konica Minolta bizhub 758"
    assert result.supplies[0]["percent"] == 85
    assert "lang=En" in final_cookie
