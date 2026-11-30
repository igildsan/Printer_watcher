def test_critical_active_alerts_are_fleet_wide_and_independent_of_discord(
    client, db_session
):
    from app.models import AlertEpisode, AppSetting, Printer, now_utc

    def add_printer(name, suffix, **kwargs):
        printer = Printer(name=name, address=f"192.168.12.{suffix}", **kwargs)
        db_session.add(printer)
        db_session.flush()
        return printer

    def add_alert(printer, key, severity, message, **kwargs):
        alert = AlertEpisode(
            printer_id=printer.id,
            alert_key=key,
            severity=severity,
            message=message,
            **kwargs,
        )
        db_session.add(alert)
        db_session.flush()
        return alert.id

    office = add_printer("Office", 201)
    lobby = add_printer("Lobby", 202)
    warehouse = add_printer("Warehouse", 203)
    shipping = add_printer("Shipping", 204)
    paused = add_printer("Paused", 205, enabled=False)
    archived = add_printer("Archived", 206, archived_at=now_utc())
    db_session.add(
        AppSetting(
            key="discord_notifications",
            value={
                "value": dict.fromkeys(
                    ["paper_stop", "supply_empty", "system_failure"], False
                )
            },
        )
    )

    jam = add_alert(office, "web:jam", "warning", "Paper jam in tray 2")
    toner = add_alert(office, "supply:black:out", "critical", "Black toner is empty")
    offline = add_alert(
        lobby, "device:communication", "error", "Printer is unreachable"
    )
    failure = add_alert(warehouse, "snmp:fuser", "error", "Fuser system failure")
    generic = add_alert(lobby, "device:operational", "error", "Printer status: error")
    add_alert(office, "device:operational", "error", "Printer status: error")
    add_alert(office, "supply:cyan:toner", "critical", "Cyan toner is at 2%")
    add_alert(shipping, "device:operational", "error", "Printer status: error")
    add_alert(shipping, "snmp:tray", "error", "Paper tray is empty")
    add_alert(shipping, "snmp:resolved", "error", "Paper stop", resolved_at=now_utc())
    add_alert(paused, "web:jam", "error", "Paper jam")
    add_alert(archived, "web:jam", "error", "Paper jam")
    db_session.commit()

    response = client.get("/api/alerts/critical-active")
    assert response.status_code == 200
    assert response.json()["items"] == [
        {
            "id": jam,
            "printer_name": "Office",
            "category": "paper_stop",
            "message": "Paper jam in tray 2",
        },
        {
            "id": toner,
            "printer_name": "Office",
            "category": "supply_empty",
            "message": "Black toner is empty",
        },
        {
            "id": offline,
            "printer_name": "Lobby",
            "category": "system_failure",
            "message": "Printer is unreachable",
        },
        {
            "id": failure,
            "printer_name": "Warehouse",
            "category": "system_failure",
            "message": "Fuser system failure",
        },
    ]
    assert generic not in [item["id"] for item in response.json()["items"]]


def test_web_only_empty_toner_reaches_alert_feed(client, db_session):
    from app.models import Printer
    from app.services.monitoring import Collected, _reconcile_alerts

    printer = Printer(name="Web printer", address="192.168.12.207")
    db_session.add(printer)
    db_session.flush()
    _reconcile_alerts(
        db_session,
        printer,
        Collected(
            "web",
            operational_status="error",
            alerts=[
                {"key": "web:toner", "severity": "error", "message": "Toner is empty"}
            ],
            observed_sections=["alerts"],
        ),
        threshold=20,
    )
    db_session.commit()

    items = client.get("/api/alerts/critical-active").json()["items"]
    assert len(items) == 1
    assert items[0]["category"] == "supply_empty"
    assert items[0]["message"] == "Toner is empty"


def test_create_printer_and_reject_public_or_duplicate_address(client):
    response = client.post(
        "/api/printers", json={"name": "Office", "address": "192.168.12.30"}
    )
    assert response.status_code == 201
    assert response.json()["address"] == "192.168.12.30"
    duplicate = client.post(
        "/api/printers", json={"name": "Duplicate", "address": "192.168.12.30"}
    )
    assert duplicate.status_code == 409
    public = client.post("/api/printers", json={"name": "Public", "address": "8.8.8.8"})
    assert public.status_code == 422


def test_printer_list_search_attention_and_archive(client):
    created = client.post(
        "/api/printers",
        json={
            "name": "Library copier",
            "address": "192.168.12.31",
            "location": "Library",
        },
    )
    printer_id = created.json()["id"]
    assert client.get("/api/printers?search=library").json()["total"] == 1
    assert client.get("/api/printers?search=missing").json()["total"] == 0
    assert client.delete(f"/api/printers/{printer_id}").status_code == 204
    assert client.get("/api/printers").json()["total"] == 0


def test_printer_list_sorts_by_lowest_numeric_supply_and_keeps_unknown_last(
    client, db_session
):
    from app.models import Printer

    fixtures = [
        ("20 percent B", "192.168.12.31", [{"kind": "toner", "percent": 20}]),
        ("Zero percent", "192.168.12.32", [{"kind": "toner", "percent": 0}]),
        ("100 percent", "192.168.12.33", [{"kind": "ink", "percent": 100}]),
        (
            "Unknown",
            "192.168.12.34",
            [
                {"kind": "toner", "percent": None},
                {"kind": "waste_container", "percent": 1},
            ],
        ),
        ("5 percent", "192.168.12.35", [{"kind": "ink", "percent": 5}]),
        (
            "20 percent A",
            "192.168.12.36",
            [
                {"kind": "ink", "percent": 20},
                {"kind": "toner", "percent": 80},
            ],
        ),
        ("Waste only", "192.168.12.37", [{"kind": "waste_container", "percent": 0}]),
    ]
    for name, address, supplies in fixtures:
        response = client.post("/api/printers", json={"name": name, "address": address})
        assert response.status_code == 201
        printer = db_session.get(Printer, response.json()["id"])
        printer.current_observation = {
            "communication_status": "reachable",
            "operational_status": "ready",
            "supplies": supplies,
        }
    db_session.commit()

    ascending = client.get("/api/printers?sort_by=min_toner&sort_order=asc").json()
    assert [item["name"] for item in ascending["items"]] == [
        "Zero percent",
        "5 percent",
        "20 percent A",
        "20 percent B",
        "100 percent",
        "Unknown",
        "Waste only",
    ]

    descending = client.get("/api/printers?sort_by=min_toner&sort_order=desc").json()
    assert [item["name"] for item in descending["items"]] == [
        "100 percent",
        "20 percent A",
        "20 percent B",
        "5 percent",
        "Zero percent",
        "Unknown",
        "Waste only",
    ]

    second_page = client.get(
        "/api/printers?sort_by=min_toner&sort_order=asc&page=2&page_size=2"
    ).json()
    assert [item["name"] for item in second_page["items"]] == [
        "20 percent A",
        "20 percent B",
    ]
    assert second_page["total"] == 7

    filtered = client.get(
        "/api/printers?search=percent&sort_by=min_toner&sort_order=asc"
    ).json()
    assert [item["name"] for item in filtered["items"]] == [
        "Zero percent",
        "5 percent",
        "20 percent A",
        "20 percent B",
        "100 percent",
    ]

    attention_only = client.get(
        "/api/printers?attention_needed=true&sort_by=min_toner&sort_order=asc"
    ).json()
    assert [item["name"] for item in attention_only["items"]] == [
        "Zero percent",
        "5 percent",
        "20 percent A",
        "20 percent B",
    ]


def test_printer_list_sorts_by_each_visible_column_and_keeps_missing_values_last(
    client, db_session
):
    from datetime import datetime, timedelta, timezone

    from app.models import AlertEpisode, Printer

    now = datetime.now(timezone.utc)
    fixtures = [
        {
            "name": "Zulu",
            "address": "192.168.12.100",
            "model": "Z model",
            "status": "ready",
            "last_seen": now - timedelta(minutes=2),
            "issue": None,
            "supply": 80,
            "alerts": 0,
        },
        {
            "name": "alpha",
            "address": "192.168.12.2",
            "model": "a model",
            "status": "warning",
            "last_seen": now - timedelta(minutes=1),
            "issue": None,
            "supply": 5,
            "alerts": 0,
        },
        {
            "name": "Bravo",
            "address": "192.168.12.10",
            "model": "A model",
            "status": "unreachable",
            "last_seen": None,
            "issue": None,
            "supply": 60,
            "alerts": 2,
        },
        {
            "name": "Charlie",
            "address": "192.168.12.9",
            "model": "b model",
            "status": "sleeping",
            "last_seen": now - timedelta(minutes=8),
            "issue": "Paper jam",
            "supply": 50,
            "alerts": 0,
        },
    ]

    for index, fixture in enumerate(fixtures):
        response = client.post(
            "/api/printers",
            json={
                "name": fixture["name"],
                "address": fixture["address"],
                "model": fixture["model"],
            },
        )
        assert response.status_code == 201
        printer = db_session.get(Printer, response.json()["id"])
        printer.current_observation = {
            "communication_status": fixture["status"],
            "operational_status": fixture["status"],
            "components": {"system": fixture["status"]},
            "last_success_at": fixture["last_seen"].isoformat()
            if fixture["last_seen"]
            else None,
            "last_error": fixture["issue"],
            "supplies": [{"kind": "toner", "percent": fixture["supply"]}],
        }
        printer.last_poll_at = now - timedelta(minutes=10 - index)
        for alert_index in range(fixture["alerts"]):
            db_session.add(
                AlertEpisode(
                    printer_id=printer.id,
                    alert_key=f"alert-{alert_index}",
                    severity="warning",
                    message="Test alert",
                )
            )
    db_session.commit()

    def names(sort_by: str, sort_order: str = "asc"):
        response = client.get(
            f"/api/printers?sort_by={sort_by}&sort_order={sort_order}"
        )
        assert response.status_code == 200
        return [item["name"] for item in response.json()["items"]]

    assert names("name") == ["alpha", "Bravo", "Charlie", "Zulu"]
    assert names("name", "desc") == ["Zulu", "Charlie", "Bravo", "alpha"]
    assert names("address") == ["alpha", "Charlie", "Bravo", "Zulu"]
    assert names("model") == ["alpha", "Bravo", "Charlie", "Zulu"]
    assert names("model", "desc") == ["Zulu", "Charlie", "alpha", "Bravo"]
    assert names("system_status") == ["Bravo", "Zulu", "Charlie", "alpha"]
    assert names("system_status", "desc") == [
        "alpha",
        "Charlie",
        "Zulu",
        "Bravo",
    ]
    assert names("current_issue") == ["Zulu", "alpha", "Bravo", "Charlie"]
    assert names("current_issue", "desc") == ["Charlie", "Bravo", "alpha", "Zulu"]
    assert names("last_seen") == ["Charlie", "Zulu", "alpha", "Bravo"]
    assert names("last_seen", "desc") == ["alpha", "Zulu", "Charlie", "Bravo"]

    # The old sort values remain accepted for existing API clients.
    assert client.get("/api/printers?sort_by=status").status_code == 200
    assert client.get("/api/printers?sort_by=last_poll_at").status_code == 200


def test_printer_activity_is_sorted_and_hidden_when_unavailable(client, db_session):
    from datetime import datetime, timedelta, timezone

    from app.models import Printer

    now = datetime.now(timezone.utc)
    fixtures = [
        ("Idle", "192.168.12.40", "idle", "ready", "reachable", now),
        ("Printing", "192.168.12.41", "printing", "printing", "reachable", now),
        ("Sleeping", "192.168.12.42", "sleeping", "sleeping", "reachable", now),
        ("Warming", "192.168.12.43", "warming_up", "ready", "reachable", now),
        ("Legacy printing", "192.168.12.44", None, "printing", "reachable", now),
        ("Offline", "192.168.12.45", "printing", "ready", "unreachable", now),
        (
            "Stale",
            "192.168.12.46",
            "printing",
            "ready",
            "reachable",
            now - timedelta(minutes=10),
        ),
        ("Unknown", "192.168.12.47", None, "unknown", "reachable", None),
    ]
    for name, address, activity, status, communication, last_seen in fixtures:
        created = client.post("/api/printers", json={"name": name, "address": address})
        printer = db_session.get(Printer, created.json()["id"])
        printer.current_observation = {
            "activity": activity,
            "operational_status": status,
            "communication_status": communication,
            "last_success_at": last_seen.isoformat() if last_seen else None,
        }
    db_session.commit()

    ascending = client.get("/api/printers?sort_by=activity&sort_order=asc").json()
    assert [item["name"] for item in ascending["items"]] == [
        "Idle",
        "Legacy printing",
        "Printing",
        "Sleeping",
        "Warming",
        "Offline",
        "Stale",
        "Unknown",
    ]
    by_name = {item["name"]: item for item in ascending["items"]}
    assert by_name["Idle"]["activity"] == "idle"
    assert by_name["Legacy printing"]["activity"] == "printing"
    assert by_name["Offline"]["activity"] is None
    assert by_name["Stale"]["activity"] is None

    descending = client.get("/api/printers?sort_by=activity&sort_order=desc").json()
    assert [item["name"] for item in descending["items"]] == [
        "Warming",
        "Sleeping",
        "Legacy printing",
        "Printing",
        "Idle",
        "Offline",
        "Stale",
        "Unknown",
    ]


def test_csv_import_preview_and_commit(client):
    csv_content = "name,address,model\nIT,192.168.12.30,HP LaserJet P2055dn\nLibrary,192.168.12.36,Konica Minolta bizhub 4422\n"
    preview = client.post(
        "/api/import/preview", files={"file": ("printers.csv", csv_content, "text/csv")}
    )
    assert preview.status_code == 200
    assert preview.json()["ready_count"] == 2
    imported = client.post(
        "/api/import/commit", files={"file": ("printers.csv", csv_content, "text/csv")}
    )
    assert imported.status_code == 201
    assert len(imported.json()["created"]) == 2
    duplicate_preview = client.post(
        "/api/import/preview", files={"file": ("printers.csv", csv_content, "text/csv")}
    )
    assert duplicate_preview.json()["duplicate_count"] == 2


def test_settings_hide_webhook_and_require_discord_url(client):
    invalid = client.patch(
        "/api/settings", json={"discord_webhook": "https://example.com/hook"}
    )
    assert invalid.status_code == 422
    saved = client.patch(
        "/api/settings",
        json={"discord_webhook": "https://discord.com/api/webhooks/123/abcXYZ"},
    )
    assert saved.status_code == 200
    assert saved.json()["discord_configured"] is True
    assert "discord_webhook" not in saved.text
    client.patch(
        "/api/settings",
        json={
            "discord_notifications": {
                "supply_low": False,
                "supply_empty": False,
                "system_failure": False,
                "paper_stop": False,
            }
        },
    )
    assert client.post("/api/notifications/test").status_code == 202
    delivery = client.get("/api/notification-deliveries").json()["items"][0]
    assert delivery["payload"]["notification_category"] == "test"


def test_discord_notification_preferences_default_on_and_patch_independently(client):
    defaults = client.get("/api/settings").json()["discord_notifications"]
    assert defaults == {
        "supply_low": True,
        "supply_empty": True,
        "system_failure": True,
        "paper_stop": True,
    }

    saved = client.patch(
        "/api/settings", json={"discord_notifications": {"supply_low": False}}
    )
    assert saved.status_code == 200
    assert saved.json()["discord_notifications"] == {
        "supply_low": False,
        "supply_empty": True,
        "system_failure": True,
        "paper_stop": True,
    }

    unchanged = client.patch("/api/settings", json={"poll_interval_seconds": 90})
    assert (
        unchanged.json()["discord_notifications"]
        == saved.json()["discord_notifications"]
    )


def test_cross_origin_mutation_is_rejected(client):
    response = client.post(
        "/api/printers",
        headers={"origin": "https://attacker.invalid"},
        json={"name": "Office", "address": "192.168.1.50"},
    )
    assert response.status_code == 403
