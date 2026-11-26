import asyncio
from datetime import datetime, timedelta, timezone
import logging

import httpx
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.collectors.snmp import collect_snmp
from app.collectors.web import Collected, collect_web
from app.config import get_settings
from app.models import (
    AlertEpisode,
    AppSetting,
    NotificationDelivery,
    PollRun,
    Printer,
    ReplacementCandidate,
    SupplyReading,
)
from app.notification_policy import alert_notification_category, category_enabled
from app.security import decrypt_secret

logger = logging.getLogger(__name__)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _adapter(printer: Printer) -> str | None:
    if printer.web_adapter:
        return printer.web_adapter
    model = (printer.model or "").casefold()
    if "p2055" in model:
        return "hp_p2055"
    if "bizhub 4422" in model:
        return "km_4422"
    if "bizhub 758" in model:
        return "km_758"
    if "im c4510" in model:
        return "ricoh_im_c4510"
    return None


async def collect_printer(
    printer: Printer, global_community: str = "public"
) -> Collected:
    if printer.collection_mode == "web_only":
        return await collect_web(printer.address, _adapter(printer))
    community = (
        decrypt_secret(printer.community_encrypted)
        if printer.community_encrypted
        else global_community
    )
    snmp_error: Exception | None = None
    try:
        result = await collect_snmp(printer.address, community)
    except Exception as exc:
        snmp_error = exc
    else:
        if printer.collection_mode == "snmp_only":
            return result
        has_numeric_toner = any(
            supply.get("kind") in ("toner", "ink")
            and isinstance(supply.get("percent"), int)
            for supply in result.supplies
        )
        needs_web_activity = (
            result.activity in (None, "idle") and _adapter(printer) is not None
        )
        needs_web_supplies = not has_numeric_toner or result.operational_status in (
            "warning",
            "error",
        )
        if not needs_web_activity and not needs_web_supplies:
            return result
        try:
            web_result = await collect_web(printer.address, _adapter(printer))
        except Exception:
            result.source = f"{result.source}+web_failed"
            return result
        return _merge_collections(result, web_result)
    if printer.collection_mode == "snmp_only":
        raise RuntimeError(f"SNMP collection failed: {snmp_error}") from snmp_error
    try:
        result = await collect_web(printer.address, _adapter(printer))
    except Exception as web_error:
        raise RuntimeError(
            f"SNMP failed ({snmp_error}); web fallback failed ({web_error})"
        ) from web_error
    result.source = f"{result.source}+snmp_failed"
    return result


def _status_rank(value: str | None) -> int:
    return {
        "unknown": 0,
        "sleeping": 1,
        "ready": 1,
        "printing": 2,
        "warning": 3,
        "error": 4,
        "unreachable": 4,
    }.get(value or "unknown", 0)


def _merge_status(primary: str | None, supplementary: str | None) -> str:
    severe_statuses = {"error", "unreachable"}
    healthy_statuses = {"ready", "sleeping", "printing"}
    if primary in severe_statuses or supplementary in severe_statuses:
        return max((primary, supplementary), key=_status_rank) or "unknown"
    if primary == "warning" and supplementary in healthy_statuses:
        return supplementary
    return max((primary, supplementary), key=_status_rank) or "unknown"


def _severity_rank(value: str | None) -> int:
    return {"info": 0, "warning": 1, "error": 2, "critical": 3}.get(value or "info", 0)


def _merge_collections(primary: Collected, supplementary: Collected) -> Collected:
    components = dict(primary.components)
    for name, state in supplementary.components.items():
        components[name] = _merge_status(components.get(name), state)

    supplies = [dict(supply) for supply in primary.supplies]
    for supply in supplementary.supplies:
        match_index = next(
            (
                index
                for index, existing in enumerate(supplies)
                if existing.get("key") == supply.get("key")
            ),
            None,
        )
        if match_index is None and supply.get("color"):
            match_index = next(
                (
                    index
                    for index, existing in enumerate(supplies)
                    if existing.get("kind") == supply.get("kind")
                    and existing.get("color") == supply.get("color")
                ),
                None,
            )
        if match_index is None:
            supplies.append(dict(supply))
            continue
        existing = supplies[match_index]
        merged = {**existing, **supply}
        if supply.get("percent") is None and isinstance(existing.get("percent"), int):
            merged["percent"] = existing["percent"]
        if supply.get("state") in (None, "unknown"):
            merged["state"] = existing.get("state", "unknown")
        for field in ("part_number", "serial_number"):
            if not supply.get(field):
                merged[field] = existing.get(field)
        supplies[match_index] = merged

    alerts_by_key = {item["key"]: dict(item) for item in primary.alerts}
    for alert in supplementary.alerts:
        current = alerts_by_key.get(alert["key"])
        if current is None or _severity_rank(alert.get("severity")) > _severity_rank(
            current.get("severity")
        ):
            alerts_by_key[alert["key"]] = dict(alert)

    model = primary.model
    if supplementary.model and (
        not model or "jetdirect" in model.casefold() or "ethernet" in model.casefold()
    ):
        model = supplementary.model
    operational_status = _merge_status(
        primary.operational_status, supplementary.operational_status
    )
    activity = primary.activity
    if activity in (None, "idle") and supplementary.activity:
        activity = supplementary.activity
    return Collected(
        source=f"{primary.source}+{supplementary.source}",
        model=model,
        serial_number=primary.serial_number or supplementary.serial_number,
        operational_status=operational_status,
        activity=activity,
        components=components,
        supplies=supplies,
        alerts=list(alerts_by_key.values()),
        observed_sections=sorted(
            set(primary.observed_sections) | set(supplementary.observed_sections)
        ),
    )


def _active_alerts(db: Session, printer: Printer) -> dict[str, AlertEpisode]:
    rows = db.scalars(
        select(AlertEpisode).where(
            AlertEpisode.printer_id == printer.id, AlertEpisode.resolved_at.is_(None)
        )
    ).all()
    return {row.alert_key: row for row in rows}


def _queue_alert(
    db: Session,
    printer: Printer,
    alert: AlertEpisode,
    transition: str,
    notification_category: str | None = None,
) -> bool:
    if transition == "recovered" or not category_enabled(db, notification_category):
        return False
    key = f"{alert.id}:{notification_category}"
    if db.scalar(
        select(NotificationDelivery.id).where(NotificationDelivery.event_key == key)
    ):
        return False
    message = {
        "printer": printer.name,
        "address": printer.address,
        "severity": alert.severity,
        "message": alert.message,
        "transition": transition,
        "notification_category": notification_category,
        "timestamp": utcnow().isoformat(),
    }
    db.add(NotificationDelivery(event_key=key, payload=message))
    return True


def _normalize_alerts(
    printer: Printer, result: Collected, threshold: int
) -> dict[str, dict]:
    alerts = {
        item["key"]: item
        for item in result.alerts
        if item.get("key") and item.get("message")
    }
    for item in alerts.values():
        item["notification_category"] = alert_notification_category(
            item, result.operational_status
        )
    active_keys = {
        item.get("key")
        for item in (printer.current_observation or {}).get("active_alerts", [])
        if isinstance(item, dict)
    }
    if "supplies" in result.observed_sections:
        for supply in result.supplies:
            percent = supply.get("percent")
            if supply.get("kind") not in ("toner", "ink"):
                continue
            is_empty = supply.get("state") in ("empty", "out", "lifeend") or (
                isinstance(percent, int) and percent <= 0
            )
            key = (
                f"supply:{supply['key']}:out"
                if is_empty
                else f"supply:{supply['key']}:toner"
            )
            if is_empty:
                alerts[key] = {
                    "key": key,
                    "severity": "critical",
                    "message": f"{supply['name']} is empty",
                    "notification_category": "supply_empty",
                }
            elif isinstance(percent, int) and (
                percent <= threshold
                or percent <= 5
                or (key in active_keys and percent <= threshold + 3)
            ):
                severity = "critical" if percent <= 5 else "warning"
                previous = alerts.get(key)
                if (
                    previous
                    and previous["severity"] == "warning"
                    and percent <= threshold + 3
                    and percent > 5
                ):
                    # Preserve warning hysteresis until the supply recovers above 23%.
                    pass
                alerts[key] = {
                    "key": key,
                    "severity": severity,
                    "message": f"{supply['name']} is at {percent}%",
                    "notification_category": "supply_low" if percent <= 5 else None,
                }

    specific_failure_categories = {
        item.get("notification_category")
        for key, item in alerts.items()
        if key not in {"device:operational", "device:communication"}
    }
    has_ignored_paper_alert = any(
        item.get("notification_category") is None
        and any(
            word in str(item.get("message", "")).casefold()
            for word in ("paper", "tray", "papir")
        )
        for key, item in alerts.items()
        if key not in {"device:operational", "device:communication"}
    )
    if "supply_empty" in specific_failure_categories:
        for key in [
            key
            for key, item in alerts.items()
            if key.startswith("web:")
            and item.get("notification_category") == "supply_empty"
        ]:
            alerts.pop(key)

    if result.operational_status in ("error", "warning"):
        key = "device:operational"
        alerts[key] = {
            "key": key,
            "severity": "error" if result.operational_status == "error" else "warning",
            "message": f"Printer status: {result.operational_status}",
            "notification_category": (
                "system_failure"
                if result.operational_status == "error"
                and not has_ignored_paper_alert
                and not (
                    specific_failure_categories
                    & {"system_failure", "paper_stop", "supply_empty"}
                )
                else None
            ),
        }
    if result.operational_status == "unreachable":
        key = "device:communication"
        alerts[key] = {
            "key": key,
            "severity": "error",
            "message": "Printer is unreachable",
            "notification_category": "system_failure",
        }
    return alerts


def _reconcile_alerts(
    db: Session, printer: Printer, result: Collected, threshold: int
) -> None:
    active = _active_alerts(db, printer)
    printer.current_observation = {
        **(printer.current_observation or {}),
        "active_alerts": [
            {"key": key, "severity": item.severity} for key, item in active.items()
        ],
    }
    reported = _normalize_alerts(printer, result, threshold)
    may_resolve_devices = "alerts" in result.observed_sections
    may_resolve_supplies = "supplies" in result.observed_sections
    queued_categories: set[str] = set()
    for key, raw in reported.items():
        current = active.get(key)
        if current is None:
            current = AlertEpisode(
                printer_id=printer.id,
                alert_key=key,
                severity=raw["severity"],
                message=raw["message"],
            )
            db.add(current)
            db.flush()
            category = raw.get("notification_category")
            deduplicate_category = category in {"system_failure", "paper_stop"}
            queued = _queue_alert(
                db,
                printer,
                current,
                "opened",
                category
                if not deduplicate_category or category not in queued_categories
                else None,
            )
            if queued and deduplicate_category:
                queued_categories.add(category)
        elif current.severity != raw["severity"]:
            previous_severity = current.severity
            current.severity = raw["severity"]
            current.message = raw["message"]
            current.last_seen_at = utcnow()
            ranking = {"info": 0, "warning": 1, "error": 2, "critical": 3}
            transition = (
                "escalated"
                if ranking.get(raw["severity"], 0) > ranking.get(previous_severity, 0)
                else "severity changed"
            )
            category = raw.get("notification_category")
            deduplicate_category = category in {"system_failure", "paper_stop"}
            queued = _queue_alert(
                db,
                printer,
                current,
                transition,
                category
                if not deduplicate_category or category not in queued_categories
                else None,
            )
            if queued and deduplicate_category:
                queued_categories.add(category)
        else:
            current.last_seen_at = utcnow()
            current.message = raw["message"]
    for key, current in active.items():
        if key in reported:
            continue
        if key.startswith("supply:") and not may_resolve_supplies:
            continue
        if not key.startswith("supply:") and not may_resolve_devices:
            continue
        current.resolved_at = utcnow()
        _queue_alert(db, printer, current, "recovered")


def _record_readings_and_candidates(
    db: Session, printer: Printer, result: Collected
) -> None:
    if "supplies" not in result.observed_sections:
        return
    for supply in result.supplies:
        key = str(supply.get("key") or supply.get("name"))[:255]
        current = supply.get("percent")
        previous = db.scalar(
            select(SupplyReading)
            .where(
                SupplyReading.printer_id == printer.id,
                SupplyReading.supply_key == key,
                SupplyReading.source == result.source,
            )
            .order_by(SupplyReading.observed_at.desc())
            .limit(1)
        )
        serial_changed = bool(
            previous
            and supply.get("serial_number")
            and previous.supply.get("serial_number")
            and supply["serial_number"] != previous.supply.get("serial_number")
        )
        level_jump = bool(
            previous
            and isinstance(current, int)
            and isinstance(previous.percent, int)
            and current - previous.percent >= 30
        )
        if supply.get("kind") in ("toner", "ink") and (serial_changed or level_jump):
            pending = db.scalar(
                select(ReplacementCandidate).where(
                    ReplacementCandidate.printer_id == printer.id,
                    ReplacementCandidate.supply_key == key,
                    ReplacementCandidate.status == "pending",
                )
            )
            if pending is None:
                db.add(
                    ReplacementCandidate(
                        printer_id=printer.id,
                        supply_key=key,
                        evidence={
                            "supply_name": supply.get("name"),
                            "previous_percent": previous.percent if previous else None,
                            "current_percent": current,
                            "previous_serial": previous.supply.get("serial_number")
                            if previous
                            else None,
                            "current_serial": supply.get("serial_number"),
                            "source": result.source,
                            "inferred_at": utcnow().isoformat(),
                        },
                    )
                )
        db.add(
            SupplyReading(
                printer_id=printer.id,
                supply_key=key,
                observed_at=utcnow(),
                source=result.source,
                percent=current if isinstance(current, int) else None,
                supply=supply,
            )
        )


def save_result(
    db: Session, printer: Printer, result: Collected, started: datetime
) -> None:
    now = utcnow()
    existing = dict(printer.current_observation or {})
    for section in result.observed_sections:
        if section == "supplies":
            existing["supplies"] = result.supplies
        elif section == "alerts":
            existing["device_alerts"] = result.alerts
        elif section == "status":
            existing["components"] = result.components
            existing["operational_status"] = result.operational_status
        elif section == "activity":
            existing["activity"] = result.activity
        elif section == "identity":
            if result.model:
                printer.model = result.model
            if result.serial_number:
                existing["serial_number"] = result.serial_number
    existing["source"] = result.source
    existing["communication_status"] = "reachable"
    existing.pop("last_error", None)
    existing["observed_sections"] = sorted(
        set(existing.get("observed_sections", [])) | set(result.observed_sections)
    )
    existing["last_success_at"] = now.isoformat()
    existing["section_updated_at"] = {
        **existing.get("section_updated_at", {}),
        **{section: now.isoformat() for section in result.observed_sections},
    }
    printer.current_observation = existing
    printer.last_poll_at = now
    printer.consecutive_failures = 0
    _record_readings_and_candidates(db, printer, result)
    threshold_setting = db.get(AppSetting, "low_toner_threshold")
    threshold = (
        int(threshold_setting.value["value"])
        if threshold_setting
        else get_settings().low_toner_threshold
    )
    _reconcile_alerts(db, printer, result, threshold)
    db.add(
        PollRun(
            printer_id=printer.id,
            started_at=started,
            completed_at=now,
            outcome="success" if len(result.observed_sections) >= 3 else "partial",
            source=result.source,
        )
    )
    db.commit()


def save_failure(
    db: Session, printer: Printer, started: datetime, diagnostic: str
) -> None:
    now = utcnow()
    printer.last_poll_at = now
    printer.consecutive_failures += 1
    current = dict(printer.current_observation or {})
    current["last_error"] = diagnostic[:300]
    current["communication_status"] = (
        "unreachable" if printer.consecutive_failures >= 3 else "degraded"
    )
    current["last_attempt_at"] = now.isoformat()
    printer.current_observation = current
    db.add(
        PollRun(
            printer_id=printer.id,
            started_at=started,
            completed_at=now,
            outcome="failed",
            diagnostic=diagnostic[:300],
        )
    )
    if printer.consecutive_failures >= 3:
        active = _active_alerts(db, printer)
        if "device:communication" not in active:
            alert = AlertEpisode(
                printer_id=printer.id,
                alert_key="device:communication",
                severity="error",
                message="Printer is unreachable",
            )
            db.add(alert)
            db.flush()
            _queue_alert(db, printer, alert, "opened", "system_failure")
    db.commit()


async def poll_one(printer_id: str, global_community: str = "public") -> None:
    lock = _poll_locks.setdefault(printer_id, asyncio.Lock())
    if lock.locked():
        return
    async with lock:
        await _poll_one_locked(printer_id, global_community)


_poll_locks: dict[str, asyncio.Lock] = {}


async def _poll_one_locked(printer_id: str, global_community: str) -> None:
    from app.database import SessionLocal

    started = utcnow()
    db = SessionLocal()
    try:
        printer = db.get(Printer, printer_id)
        if printer is None or not printer.enabled or printer.archived_at is not None:
            return
        result = await asyncio.wait_for(
            collect_printer(printer, global_community), timeout=25
        )
        save_result(db, printer, result, started)
    except Exception as exc:
        printer = db.get(Printer, printer_id)
        if printer:
            save_failure(db, printer, started, f"{type(exc).__name__}: {exc}")
    finally:
        db.close()


async def poll_all() -> None:
    from app.database import SessionLocal

    db = SessionLocal()
    try:
        ids = db.scalars(
            select(Printer.id).where(
                Printer.enabled.is_(True), Printer.archived_at.is_(None)
            )
        ).all()
    finally:
        db.close()
    semaphore = asyncio.Semaphore(8)

    async def guarded(printer_id: str) -> None:
        async with semaphore:
            await poll_one(printer_id)

    await asyncio.gather(*(guarded(printer_id) for printer_id in ids))


async def polling_loop(stop: asyncio.Event) -> None:
    while not stop.is_set():
        from app.database import SessionLocal

        db = SessionLocal()
        try:
            setting = db.get(AppSetting, "poll_interval_seconds")
            interval = (
                int(setting.value["value"])
                if setting
                else get_settings().poll_interval_seconds
            )
        finally:
            db.close()
        start = asyncio.get_running_loop().time()
        await poll_all()
        delay = max(1, interval - (asyncio.get_running_loop().time() - start))
        try:
            await asyncio.wait_for(stop.wait(), timeout=delay)
        except TimeoutError:
            pass


def cleanup_old_history(db: Session, retention_days: int = 90) -> tuple[int, int]:
    cutoff = utcnow() - timedelta(days=retention_days)
    deleted_runs = (
        db.execute(delete(PollRun).where(PollRun.completed_at < cutoff)).rowcount or 0
    )
    deleted_readings = (
        db.execute(
            delete(SupplyReading).where(SupplyReading.observed_at < cutoff)
        ).rowcount
        or 0
    )
    db.commit()
    return deleted_runs, deleted_readings


async def retention_loop(stop: asyncio.Event) -> None:
    from app.database import SessionLocal

    while not stop.is_set():
        db = SessionLocal()
        try:
            cleanup_old_history(db)
        except Exception:
            db.rollback()
            logger.exception("Could not prune old printer monitoring history")
        finally:
            db.close()
        try:
            await asyncio.wait_for(stop.wait(), timeout=24 * 60 * 60)
        except TimeoutError:
            pass


async def notification_loop(stop: asyncio.Event) -> None:
    while not stop.is_set():
        await deliver_pending()
        try:
            await asyncio.wait_for(stop.wait(), timeout=2)
        except TimeoutError:
            pass


def _format_discord_message(payload: dict) -> str:
    default_transition = (
        "test" if payload.get("notification_category") == "test" else "opened"
    )
    transition = str(payload.get("transition") or default_transition).casefold()
    printer = str(payload.get("printer") or "Printer")
    message = str(payload.get("message") or "No details provided.")

    if transition == "test":
        lines = ["🧪 **Printer Watcher test**", message]
    elif transition == "recovered":
        lines = [f"✅ **RECOVERED — {printer}**", f"Issue cleared: {message}"]
    else:
        severity = str(payload.get("severity") or "info").casefold()
        icon = {
            "critical": "🚨",
            "error": "🔴",
            "warning": "🟠",
            "info": "ℹ️",
        }.get(severity, "🔵")
        transition_label = {
            "opened": "New issue",
            "escalated": "Severity increased",
            "severity changed": "Status changed",
        }.get(transition, "Update")
        lines = [
            f"{icon} **{severity.upper()} — {printer}**",
            f"{transition_label}: {message}",
        ]

    details = []
    address = payload.get("address")
    if address:
        details.append(f"**Printer IP:** `{address}`")
    timestamp = payload.get("timestamp")
    if timestamp:
        try:
            parsed = datetime.fromisoformat(str(timestamp).replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            details.append(f"<t:{int(parsed.timestamp())}:f>")
        except (TypeError, ValueError, OverflowError):
            pass
    if details:
        lines.append(" · ".join(details))
    return "\n".join(lines)


async def deliver_pending() -> None:
    from app.database import SessionLocal
    from app.models import AppSetting
    from app.security import decrypt_secret

    db = SessionLocal()
    try:
        row = db.scalar(select(AppSetting).where(AppSetting.key == "discord_webhook"))
        pending = db.scalar(
            select(NotificationDelivery)
            .where(
                NotificationDelivery.status == "pending",
                NotificationDelivery.next_attempt_at <= utcnow(),
            )
            .order_by(NotificationDelivery.created_at)
            .limit(1)
        )
        if pending is None:
            return
        payload = dict(pending.payload)
        category = payload.get("notification_category")
        if category != "test" and not category_enabled(db, category):
            pending.status = "disabled"
            db.commit()
            return
        webhook = decrypt_secret(row.value["encrypted"]) if row else None
        if not webhook:
            pending.status = "disabled"
            db.commit()
            return
        delivery_id = pending.id
        attempt = pending.attempts + 1
    finally:
        db.close()

    body = {
        "content": _format_discord_message(payload),
        "allowed_mentions": {"parse": []},
    }
    status_code = 0
    retry_after: float | None = None
    error: str | None = None
    try:
        async with httpx.AsyncClient(timeout=5, follow_redirects=False) as client:
            response = await client.post(webhook, json=body)
        status_code = response.status_code
        if status_code == 429:
            retry_after = float(response.headers.get("Retry-After", "2"))
            error = "Discord rate limit"
        elif status_code >= 400:
            error = f"Discord returned HTTP {status_code}"
    except Exception as exc:
        error = type(exc).__name__

    db = SessionLocal()
    try:
        row = db.get(NotificationDelivery, delivery_id)
        if row is None:
            return
        row.attempts = attempt
        if error is None:
            row.status = "delivered"
            row.last_error = None
        else:
            row.last_error = error[:300]
            if attempt >= 8:
                row.status = "failed"
            else:
                wait = (
                    retry_after if retry_after is not None else min(900, 2**attempt * 5)
                )
                row.next_attempt_at = utcnow() + timedelta(
                    seconds=max(1, min(wait, 900))
                )
        db.commit()
    finally:
        db.close()
