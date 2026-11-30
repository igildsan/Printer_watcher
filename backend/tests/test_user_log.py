from datetime import timedelta

import httpx
import pytest

from app.collectors.web import Collected, collect_ricoh_im_c4510
from app.services import monitoring


@pytest.mark.parametrize(
    ("message", "username"),
    [
        ("Logget p&aring;:[test-bruger]", "test-bruger"),
        ("Logged in:[test&amp;user]", "test&user"),
        ("Klar", None),
    ],
)
@pytest.mark.asyncio
async def test_ricoh_reads_user_only_from_the_summary_notice(message, username):
    html = f"""
    <div id="machine">
      <dl><dt><a href="getStatus.cgi#linkStateMsg">Meddelelser</a></dt>
        <dd>{message}</dd></dl>
      <dl><dt><a href="getStatus.cgi#linkSystem">System</a></dt><dd>Status OK</dd></dl>
    </div>
    <p>Logged in:[unrelated]</p>
    """
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, text=html))
    ) as client:
        result = await collect_ricoh_im_c4510("192.168.1.80", client)

    assert "panel_user" in result.observed_sections
    assert result.panel_user == username


@pytest.mark.parametrize(
    ("status", "html"),
    [
        (200, "<html><p>Logget på:[outside-summary]</p></html>"),
        (
            200,
            '<div id="machine"><dl><dt><a href="getStatus.cgi#linkStateMsg">'
            "Messages</a></dt><dd>Logged in:[]</dd></dl>"
            '<dl><dt><a href="getStatus.cgi#linkSystem">System</a></dt></dl></div>',
        ),
        (503, "<html><p>Printer unavailable</p></html>"),
    ],
)
@pytest.mark.asyncio
async def test_ricoh_unknown_summary_does_not_observe_a_sign_out(status, html):
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(status, text=html))
    ) as client:
        if status != 200:
            with pytest.raises(httpx.HTTPStatusError):
                await collect_ricoh_im_c4510("192.168.1.80", client)
        else:
            result = await collect_ricoh_im_c4510("192.168.1.80", client)
            assert "panel_user" not in result.observed_sections


def test_user_log_records_transitions_and_hides_unavailable_state(client, db_session):
    from app.models import Printer

    printer = Printer(
        name="Ricoh", address="192.168.1.80", web_adapter="ricoh_im_c4510"
    )
    other = Printer(name="Other", address="192.168.1.81")
    db_session.add_all([printer, other])
    db_session.commit()

    def observe(username):
        monitoring.save_result(
            db_session,
            printer,
            Collected(
                "ricoh_im_c4510_web",
                observed_sections=["panel_user"],
                panel_user=username,
            ),
            monitoring.utcnow(),
        )

    def current(printer_id=printer.id):
        rows = client.get("/api/printers").json()["items"]
        return next(row["logged_in_user"] for row in rows if row["id"] == printer_id)

    def history():
        return client.get(f"/api/printers/{printer.id}/user-log").json()["items"]

    assert current()["status"] == "unavailable"
    observe(None)
    assert current()["status"] == "signed_out"
    assert history() == []
    observe("alex")
    observe("alex")
    assert current()["username"] == "alex"
    monitoring.save_result(
        db_session, printer, Collected("snmp_v2c"), monitoring.utcnow()
    )
    assert current()["status"] == "unavailable"
    assert current()["username"] is None
    assert len(history()) == 1
    observe("alex")
    monitoring.save_failure(db_session, printer, monitoring.utcnow(), "offline")
    assert current()["status"] == "unavailable"
    assert len(history()) == 1
    observe("sam")
    observe(None)
    assert current()["status"] == "signed_out"
    assert current(other.id)["status"] == "unavailable"
    assert [(row["event"], row["username"]) for row in history()] == [
        ("sign_out", "sam"),
        ("sign_in", "sam"),
        ("sign_out", "alex"),
        ("sign_in", "alex"),
    ]
    assert client.get(f"/api/printers/{other.id}/user-log").json()["items"] == []
    page = client.get(f"/api/printers/{printer.id}/user-log?page=2&page_size=2").json()
    assert page["total"] == 4
    assert [row["event"] for row in page["items"]] == ["sign_out", "sign_in"]
    assert all(row["observed_at"].endswith("+00:00") for row in page["items"])
    assert client.get("/api/printers/missing/user-log").status_code == 404


@pytest.mark.asyncio
async def test_healthy_snmp_still_collects_ricoh_panel_user(monkeypatch):
    from app.models import Printer

    async def snmp(*_args):
        return Collected(
            "snmp_v2c",
            model="RICOH IM C4510",
            operational_status="ready",
            activity="printing",
            supplies=[{"key": "black", "kind": "toner", "percent": 70}],
        )

    async def web(_address, adapter):
        assert adapter == "ricoh_im_c4510"
        return Collected(
            "ricoh_im_c4510_web", observed_sections=["panel_user"], panel_user="alex"
        )

    monkeypatch.setattr(monitoring, "collect_snmp", snmp)
    monkeypatch.setattr(monitoring, "collect_web", web)
    printer = Printer(name="Ricoh", address="192.168.1.80", collection_mode="auto")
    result = await monitoring.collect_printer(printer)
    assert result.panel_user == "alex"
    assert "panel_user" in result.observed_sections


def test_old_user_events_expire_without_extending_the_current_reading(
    client, db_session
):
    from app.models import Printer

    printer = Printer(
        name="Ricoh", address="192.168.1.80", web_adapter="ricoh_im_c4510"
    )
    db_session.add(printer)
    db_session.commit()
    observed_at = monitoring.utcnow() - timedelta(days=91)
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setattr(monitoring, "utcnow", lambda: observed_at)
        monitoring.save_result(
            db_session,
            printer,
            Collected(
                "ricoh_im_c4510_web",
                observed_sections=["panel_user"],
                panel_user="alex",
            ),
            observed_at,
        )
    row = client.get("/api/printers").json()["items"][0]
    assert row["logged_in_user"]["status"] == "unavailable"
    monitoring.cleanup_old_history(db_session)
    assert client.get(f"/api/printers/{printer.id}/user-log").json()["items"] == []
