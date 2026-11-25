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
