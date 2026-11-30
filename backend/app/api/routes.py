import csv
import ipaddress
import io
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse
from uuid import uuid4

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    HTTPException,
    Query,
    UploadFile,
)
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.collectors.network import normalize_address
from app.config import get_settings as app_config
from app.database import get_db
from app.models import (
    AlertEpisode,
    AppSetting,
    NotificationDelivery,
    Printer,
    PrinterUserEvent,
    PrinterUserState,
    ReplacementCandidate,
    ReplacementRecord,
    SupplyReading,
)
from app.notification_policy import (
    CRITICAL_ALERT_CATEGORIES,
    NOTIFIABLE_SEVERITIES,
    alert_notification_category,
    discord_notification_preferences,
    has_specific_or_noncritical_paper_issue,
    notification_catalog,
    notification_overrides,
    notification_type,
    save_notification_overrides,
)
from app.schemas import (
    CriticalAlertFeedOut,
    PrinterCreate,
    PrinterOut,
    PrinterUpdate,
    ReplacementCreate,
    SettingsUpdate,
)
from app.security import allowed_request_address, encrypt_secret
from app.services.monitoring import poll_all, poll_one, utcnow

router = APIRouter(prefix="/api")
WEB_ADAPTERS = {"hp_p2055", "km_4422", "km_758", "ricoh_im_c4510"}


def _schedule_poll(background: BackgroundTasks, function, *args) -> None:
    if app_config().app_environment != "test":
        background.add_task(function, *args)


def _printer_or_404(db: Session, printer_id: str) -> Printer:
    printer = db.get(Printer, printer_id)
    if printer is None or printer.archived_at is not None:
        raise HTTPException(
            404, detail={"code": "NOT_FOUND", "message": "Printer not found"}
        )
    return printer


def _set_community(printer: Printer, community: str | None) -> None:
    if community:
        printer.community_encrypted = encrypt_secret(community)


def _as_printer(printer: Printer) -> PrinterOut:
    return PrinterOut.model_validate(printer)


def _page(query: list, page: int, page_size: int, total: int) -> dict:
    return {"items": query, "total": total, "page": page, "page_size": page_size}


def _timestamp(value) -> float | None:
    if not value:
        return None
    try:
        parsed = value if isinstance(value, datetime) else datetime.fromisoformat(value)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.timestamp()
    except (OSError, OverflowError, TypeError, ValueError):
        return None


def _logged_in_user(
    printer: Printer, state: PrinterUserState | None, fresh_since: float
) -> dict:
    observed = _timestamp(state.observed_at) if state is not None else None
    if (
        not printer.enabled
        or printer.collection_mode == "snmp_only"
        or state is None
        or not state.available
        or observed is None
        or observed < fresh_since
    ):
        return {"status": "unavailable", "username": None, "observed_at": None}
    return {
        "status": "signed_in" if state.username is not None else "signed_out",
        "username": state.username,
        "observed_at": datetime.fromtimestamp(observed, timezone.utc).isoformat(),
    }


def _system_status_label(row: dict) -> str:
    observation = row.get("current_observation") or {}
    if row.get("stale"):
        return "stale"
    if observation.get("communication_status") == "unreachable":
        state = "unreachable"
    else:
        components = observation.get("components") or {}
        state = (
            components.get("system")
            or components.get("printer")
            or observation.get("operational_status")
            or "unknown"
        )
    labels = {
        "ready": "ready",
        "sleeping": "sleeping",
        "printing": "printing",
        "warning": "warning",
        "error": "error",
        "critical": "critical",
        "unknown": "waiting for data",
        "unreachable": "offline",
    }
    state = str(state).casefold()
    return labels.get(state, state)


def _activity_from_observation(observation: dict) -> str | None:
    supported = {"idle", "printing", "sleeping", "warming_up"}
    activity = observation.get("activity")
    if activity in supported:
        return activity
    components = observation.get("components") or {}
    for state in (components.get("printer"), observation.get("operational_status")):
        if state in supported:
            return state
    return None


def _sort_value(row: dict, sort_by: str):
    if sort_by == "name":
        return str(row.get("name") or "").casefold()
    if sort_by == "address":
        try:
            return int(ipaddress.IPv4Address(row.get("address", "")))
        except ipaddress.AddressValueError:
            return None
    if sort_by == "model":
        return str(row.get("model") or "").casefold()
    if sort_by == "status":
        return str(row.get("status") or "").casefold()
    if sort_by == "system_status":
        return _system_status_label(row)
    if sort_by == "activity":
        labels = {
            "idle": "idle",
            "printing": "printing",
            "sleeping": "sleeping",
            "warming_up": "warming up",
        }
        activity = row.get("activity")
        return labels.get(activity) if activity else None
    if sort_by == "current_issue":
        observation = row.get("current_observation") or {}
        last_error = observation.get("last_error")
        if last_error:
            return (3, str(last_error).casefold())
        active_count = row.get("active_alert_count", 0)
        if active_count:
            return (2, active_count)
        if row.get("low_toner"):
            return (1, row.get("min_toner") if row.get("min_toner") is not None else 0)
        return (0, "")
    if sort_by == "min_toner":
        return row.get("min_toner")
    if sort_by == "last_seen":
        observation = row.get("current_observation") or {}
        return _timestamp(observation.get("last_success_at"))
    if sort_by == "last_poll_at":
        return _timestamp(row.get("last_poll_at"))
    return None


def _sort_printer_rows(rows: list[dict], sort_by: str, reverse: bool) -> None:
    # Establish a consistent name and ID order first; the stable field sort then
    # leaves ties in that order in both directions.
    rows.sort(
        key=lambda row: (
            str(row.get("name") or "").casefold(),
            str(row.get("id") or ""),
        )
    )
    populated = []
    missing = []
    for row in rows:
        value = _sort_value(row, sort_by)
        (missing if value is None else populated).append((row, value))
    populated.sort(key=lambda item: item[1], reverse=reverse)
    rows[:] = [row for row, _value in populated] + [row for row, _value in missing]


@router.get("/printers")
def list_printers(
    search: str = "",
    status_filter: str | None = Query(default=None, alias="status"),
    attention_needed: bool = False,
    sort_by: str = "name",
    sort_order: str = "asc",
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
    db: Session = Depends(get_db),
):
    printers = db.execute(
        select(Printer, PrinterUserState)
        .outerjoin(PrinterUserState, Printer.id == PrinterUserState.printer_id)
        .where(Printer.archived_at.is_(None))
        .order_by(Printer.name)
    ).all()
    threshold = _setting(db, "low_toner_threshold", 20)
    stale_after = max(180, _setting(db, "poll_interval_seconds", 60) * 3)
    fresh_since = utcnow().timestamp() - stale_after
    rows = []
    needle = search.strip().casefold()
    for printer, user_state in printers:
        observation = printer.current_observation or {}
        supplies = observation.get("supplies", [])
        low = any(
            isinstance(item.get("percent"), int)
            and item.get("kind") in ("toner", "ink")
            and item["percent"] <= threshold
            for item in supplies
        )
        active_count = (
            db.query(AlertEpisode)
            .filter(
                AlertEpisode.printer_id == printer.id,
                AlertEpisode.resolved_at.is_(None),
            )
            .count()
        )
        status_value = (
            "unreachable"
            if observation.get("communication_status") == "unreachable"
            else "degraded"
            if observation.get("communication_status") == "degraded"
            else observation.get("operational_status", "unknown")
        )
        last_success = observation.get("last_success_at")
        try:
            success_time = (
                datetime.fromisoformat(last_success) if last_success else None
            )
            stale = (
                success_time is not None
                and (utcnow() - success_time).total_seconds() > stale_after
            )
        except (TypeError, ValueError):
            stale = True
        row = {
            **_as_printer(printer).model_dump(mode="json"),
            "active_alert_count": active_count,
            "low_toner": low,
            "status": status_value,
            "stale": stale,
            "logged_in_user": _logged_in_user(printer, user_state, fresh_since),
            "activity": (
                _activity_from_observation(observation)
                if not stale
                and observation.get("communication_status") != "unreachable"
                else None
            ),
            "min_toner": min(
                (
                    item["percent"]
                    for item in supplies
                    if isinstance(item.get("percent"), int)
                    and item.get("kind") in ("toner", "ink")
                ),
                default=None,
            ),
        }
        haystack = " ".join(
            str(printer.__getattribute__(field) or "")
            for field in ("name", "address", "model", "location")
        ).casefold()
        if needle and needle not in haystack:
            continue
        if status_filter and status_value != status_filter:
            continue
        if attention_needed and active_count == 0 and not low:
            continue
        rows.append(row)
    if sort_by not in {
        "name",
        "address",
        "model",
        "status",
        "system_status",
        "activity",
        "current_issue",
        "min_toner",
        "last_seen",
        "last_poll_at",
    }:
        raise HTTPException(
            422,
            detail={"code": "VALIDATION_ERROR", "message": "Unsupported sort field"},
        )
    reverse = sort_order.casefold() == "desc"
    if sort_order.casefold() not in {"asc", "desc"}:
        raise HTTPException(
            422,
            detail={
                "code": "VALIDATION_ERROR",
                "message": "sort_order must be asc or desc",
            },
        )
    _sort_printer_rows(rows, sort_by, reverse)
    total = len(rows)
    return _page(
        rows[(page - 1) * page_size : page * page_size], page, page_size, total
    )


@router.post("/printers", response_model=PrinterOut, status_code=201)
def create_printer(
    body: PrinterCreate, background: BackgroundTasks, db: Session = Depends(get_db)
):
    address = allowed_request_address(body.address)
    if body.web_adapter and body.web_adapter not in WEB_ADAPTERS:
        raise HTTPException(
            422, detail={"code": "VALIDATION_ERROR", "message": "Unknown web adapter"}
        )
    if db.scalar(
        select(Printer).where(Printer.address == address, Printer.archived_at.is_(None))
    ):
        raise HTTPException(
            409,
            detail={
                "code": "DUPLICATE_ADDRESS",
                "message": "A printer already uses this address",
            },
        )
    if db.query(Printer).filter(Printer.archived_at.is_(None)).count() >= 50:
        raise HTTPException(
            409,
            detail={
                "code": "FLEET_LIMIT",
                "message": "The first version supports up to 50 printers",
            },
        )
    printer = Printer(
        name=body.name,
        address=address,
        location=body.location,
        model=body.model,
        collection_mode=body.collection_mode,
        web_adapter=body.web_adapter,
    )
    _set_community(printer, body.community)
    db.add(printer)
    db.commit()
    db.refresh(printer)
    _schedule_poll(background, poll_one, printer.id)
    return printer


@router.get("/printers/{printer_id}")
def get_printer(printer_id: str, db: Session = Depends(get_db)):
    printer = _printer_or_404(db, printer_id)
    alerts = db.scalars(
        select(AlertEpisode)
        .where(AlertEpisode.printer_id == printer_id)
        .order_by(AlertEpisode.opened_at.desc())
        .limit(100)
    ).all()
    candidates = db.scalars(
        select(ReplacementCandidate)
        .where(
            ReplacementCandidate.printer_id == printer_id,
            ReplacementCandidate.status == "pending",
        )
        .order_by(ReplacementCandidate.created_at.desc())
    ).all()
    return {
        "printer": _as_printer(printer).model_dump(mode="json"),
        "alerts": [_alert_json(item) for item in alerts],
        "replacement_candidates": [_candidate_json(item) for item in candidates],
    }


@router.patch("/printers/{printer_id}", response_model=PrinterOut)
def update_printer(printer_id: str, body: PrinterUpdate, db: Session = Depends(get_db)):
    printer = _printer_or_404(db, printer_id)
    values = body.model_dump(exclude_unset=True)
    community = values.pop("community", None)
    if "address" in values and values["address"]:
        values["address"] = allowed_request_address(
            normalize_address(values["address"])
        )
        duplicate = db.scalar(
            select(Printer).where(
                Printer.address == values["address"],
                Printer.id != printer_id,
                Printer.archived_at.is_(None),
            )
        )
        if duplicate:
            raise HTTPException(
                409,
                detail={
                    "code": "DUPLICATE_ADDRESS",
                    "message": "A printer already uses this address",
                },
            )
    if values.get("web_adapter") and values["web_adapter"] not in WEB_ADAPTERS:
        raise HTTPException(
            422, detail={"code": "VALIDATION_ERROR", "message": "Unknown web adapter"}
        )
    if any(
        key in values and values[key] != getattr(printer, key)
        for key in ("address", "web_adapter", "model", "collection_mode", "enabled")
    ):
        user_state = db.get(PrinterUserState, printer.id)
        if user_state is not None:
            if values.get("address", printer.address) != printer.address:
                db.delete(user_state)
            else:
                user_state.available = False
    for key, value in values.items():
        setattr(printer, key, value)
    _set_community(printer, community)
    db.commit()
    db.refresh(printer)
    return printer


@router.get("/printers/{printer_id}/user-log")
def list_printer_user_log(
    printer_id: str,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
    db: Session = Depends(get_db),
):
    _printer_or_404(db, printer_id)
    entries = select(PrinterUserEvent).where(PrinterUserEvent.printer_id == printer_id)
    total = db.scalar(select(func.count()).select_from(entries.subquery())) or 0
    events = db.scalars(
        entries.order_by(
            PrinterUserEvent.observed_at.desc(), PrinterUserEvent.id.desc()
        )
        .limit(page_size)
        .offset((page - 1) * page_size)
    )
    return _page(
        [
            {
                "id": item.id,
                "username": item.username,
                "event": item.event,
                "observed_at": item.observed_at.replace(
                    tzinfo=timezone.utc
                ).isoformat(),
            }
            for item in events
        ],
        page,
        page_size,
        total,
    )


@router.delete("/printers/{printer_id}", status_code=204)
def archive_printer(printer_id: str, db: Session = Depends(get_db)):
    printer = _printer_or_404(db, printer_id)
    printer.archived_at = utcnow()
    printer.enabled = False
    db.commit()


@router.post("/printers/{printer_id}/refresh", status_code=202)
def refresh_printer(
    printer_id: str, background: BackgroundTasks, db: Session = Depends(get_db)
):
    printer = _printer_or_404(db, printer_id)
    _schedule_poll(background, poll_one, printer.id)
    return {"status": "queued", "printer_id": printer.id}


@router.post("/refresh", status_code=202)
def refresh_all(background: BackgroundTasks, db: Session = Depends(get_db)):
    count = (
        db.query(Printer)
        .filter(Printer.enabled.is_(True), Printer.archived_at.is_(None))
        .count()
    )
    _schedule_poll(background, poll_all)
    return {"status": "queued", "printer_count": count}


@router.post("/import/preview")
async def preview_import(file: UploadFile = File(...), db: Session = Depends(get_db)):
    raw = await file.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024:
        raise HTTPException(
            413,
            detail={
                "code": "FILE_TOO_LARGE",
                "message": "CSV must be no larger than 1 MiB",
            },
        )
    try:
        text = raw.decode("utf-8-sig")
        reader = csv.DictReader(io.StringIO(text))
    except UnicodeDecodeError as exc:
        raise HTTPException(
            422,
            detail={"code": "INVALID_CSV", "message": "CSV must use UTF-8 encoding"},
        ) from exc
    if not reader.fieldnames or not {"name", "address"}.issubset(
        set(reader.fieldnames)
    ):
        raise HTTPException(
            422,
            detail={
                "code": "INVALID_CSV",
                "message": "CSV requires name and address columns",
            },
        )
    rows = list(reader)
    if len(rows) > 500:
        raise HTTPException(
            413,
            detail={
                "code": "TOO_MANY_ROWS",
                "message": "CSV may contain at most 500 rows",
            },
        )
    seen: set[str] = set()
    preview = []
    for index, row in enumerate(rows, start=2):
        values = {
            key: (row.get(key) or "").strip()
            for key in ("name", "address", "location", "collection_mode", "web_adapter")
        }
        errors = []
        try:
            values["address"] = allowed_request_address(
                normalize_address(values["address"])
            )
        except ValueError as exc:
            errors.append(str(exc))
        if not values["name"]:
            errors.append("Name is required")
        if values["collection_mode"] and values["collection_mode"] not in {
            "auto",
            "web_only",
            "snmp_only",
        }:
            errors.append("Invalid collection_mode")
        if values["web_adapter"] and values["web_adapter"] not in WEB_ADAPTERS:
            errors.append("Unknown web_adapter")
        address = values["address"]
        if address:
            if address in seen:
                errors.append("Duplicate address in this CSV")
            seen.add(address)
            if db.scalar(
                select(Printer).where(
                    Printer.address == address, Printer.archived_at.is_(None)
                )
            ):
                errors.append("Address already exists and will be skipped")
        preview.append(
            {
                "row": index,
                "values": values,
                "errors": errors,
                "status": "duplicate"
                if any(
                    "already exists" in error or "Duplicate address" in error
                    for error in errors
                )
                else "invalid"
                if errors
                else "ready",
            }
        )
    return {
        "items": preview,
        "ready_count": sum(row["status"] == "ready" for row in preview),
        "invalid_count": sum(row["status"] == "invalid" for row in preview),
        "duplicate_count": sum(row["status"] == "duplicate" for row in preview),
    }


@router.post("/import/commit", status_code=201)
async def commit_import(
    background: BackgroundTasks,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    preview = await preview_import(file, db)
    invalid = [item for item in preview["items"] if item["status"] == "invalid"]
    if invalid:
        raise HTTPException(
            422,
            detail={
                "code": "INVALID_IMPORT",
                "message": "Fix invalid rows before import",
                "rows": invalid,
            },
        )
    ready_count = preview["ready_count"]
    existing_count = db.query(Printer).filter(Printer.archived_at.is_(None)).count()
    if existing_count + ready_count > 50:
        raise HTTPException(
            409,
            detail={
                "code": "FLEET_LIMIT",
                "message": "Import would exceed the 50 printer limit",
            },
        )
    created = []
    try:
        for item in preview["items"]:
            if item["status"] != "ready":
                continue
            values = item["values"]
            printer = Printer(
                name=values["name"],
                address=values["address"],
                location=values["location"] or None,
                collection_mode=values["collection_mode"] or "auto",
                web_adapter=values["web_adapter"] or None,
            )
            db.add(printer)
            created.append(printer)
        db.commit()
    except Exception:
        db.rollback()
        raise
    for printer in created:
        db.refresh(printer)
        _schedule_poll(background, poll_one, printer.id)
    return {
        "created": [_as_printer(item).model_dump(mode="json") for item in created],
        "skipped_duplicates": preview["duplicate_count"],
    }


@router.get("/printers/{printer_id}/readings")
def supply_readings(
    printer_id: str,
    supply_key: str | None = None,
    days: int = Query(default=30, ge=1, le=90),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
):
    _printer_or_404(db, printer_id)
    statement = select(SupplyReading).where(
        SupplyReading.printer_id == printer_id,
        SupplyReading.observed_at >= utcnow() - timedelta(days=days),
    )
    if supply_key:
        statement = statement.where(SupplyReading.supply_key == supply_key)
    rows = db.scalars(
        statement.order_by(SupplyReading.observed_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    total = (
        db.query(SupplyReading)
        .filter(
            SupplyReading.printer_id == printer_id,
            SupplyReading.observed_at >= utcnow() - timedelta(days=days),
        )
        .count()
    )
    return _page(
        [
            {
                "id": row.id,
                "supply_key": row.supply_key,
                "observed_at": row.observed_at.isoformat(),
                "source": row.source,
                "percent": row.percent,
                "supply": row.supply,
            }
            for row in rows
        ],
        page,
        page_size,
        total,
    )


@router.get("/alerts")
def list_alerts(
    active_only: bool = False,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
    db: Session = Depends(get_db),
):
    statement = select(AlertEpisode).order_by(AlertEpisode.opened_at.desc())
    if active_only:
        statement = statement.where(AlertEpisode.resolved_at.is_(None))
    rows = db.scalars(statement.offset((page - 1) * page_size).limit(page_size)).all()
    return _page(
        [_alert_json(row) for row in rows],
        page,
        page_size,
        db.query(AlertEpisode)
        .filter(AlertEpisode.resolved_at.is_(None) if active_only else True)
        .count(),
    )


@router.get(
    "/alerts/critical-active",
    response_model=CriticalAlertFeedOut,
    response_model_exclude_unset=True,
)
def list_active_critical_alerts(all_types: bool = False, db: Session = Depends(get_db)):
    rows = db.execute(
        select(AlertEpisode, Printer.name)
        .join(Printer, Printer.id == AlertEpisode.printer_id)
        .where(
            AlertEpisode.resolved_at.is_(None),
            Printer.enabled.is_(True),
            Printer.archived_at.is_(None),
        )
        .order_by(AlertEpisode.opened_at, AlertEpisode.id)
    )
    classified = []
    specific_by_printer = defaultdict(list)
    for episode, printer_name in rows:
        alert = {
            "key": episode.alert_key,
            "message": episode.message,
            "severity": episode.severity,
        }
        alert["notification_category"] = alert_notification_category(alert)
        classified.append((episode, printer_name, alert))
        if episode.alert_key != "device:operational":
            specific_by_printer[episode.printer_id].append(alert)

    suppressed = {
        printer_id
        for printer_id, alerts in specific_by_printer.items()
        if has_specific_or_noncritical_paper_issue(alerts)
    }
    toast_overrides = notification_overrides(db, "toast") if all_types else {}
    items = []
    for episode, printer_name, alert in classified:
        category = alert["notification_category"]
        if (
            episode.alert_key == "device:operational"
            and episode.printer_id in suppressed
        ):
            category = None
        critical = category in CRITICAL_ALERT_CATEGORIES
        if not critical and (
            not all_types or episode.severity not in NOTIFIABLE_SEVERITIES
        ):
            continue
        item = {
            "id": episode.id,
            "printer_name": printer_name,
            "category": category,
            "message": episode.message,
        }
        if all_types:
            kind = notification_type(
                episode.alert_key, episode.message, episode.severity, category
            )
            item.update(
                notification_type=kind.key,
                toast_enabled=toast_overrides.get(kind.key, critical),
            )
        items.append(item)
    if all_types:
        return {"items": items, "toast_notification_overrides": toast_overrides}
    return {"items": items}


@router.get("/printers/{printer_id}/replacement-candidates")
def list_candidates(printer_id: str, db: Session = Depends(get_db)):
    _printer_or_404(db, printer_id)
    rows = db.scalars(
        select(ReplacementCandidate)
        .where(ReplacementCandidate.printer_id == printer_id)
        .order_by(ReplacementCandidate.created_at.desc())
    ).all()
    return {"items": [_candidate_json(item) for item in rows]}


@router.post("/replacement-candidates/{candidate_id}/confirm", status_code=201)
def confirm_candidate(candidate_id: str, db: Session = Depends(get_db)):
    candidate = db.get(ReplacementCandidate, candidate_id)
    if candidate is None:
        raise HTTPException(
            404, detail={"code": "NOT_FOUND", "message": "Candidate not found"}
        )
    existing = db.scalar(
        select(ReplacementRecord).where(ReplacementRecord.candidate_id == candidate_id)
    )
    if existing:
        return _replacement_json(existing)
    if candidate.status != "pending":
        raise HTTPException(
            409,
            detail={
                "code": "CANDIDATE_RESOLVED",
                "message": "Candidate is no longer pending",
            },
        )
    printer = _printer_or_404(db, candidate.printer_id)
    supply = next(
        (
            item
            for item in printer.current_observation.get("supplies", [])
            if str(item.get("key")) == candidate.supply_key
        ),
        {},
    )
    candidate.status = "confirmed"
    candidate.resolved_at = utcnow()
    record = ReplacementRecord(
        printer_id=printer.id,
        supply_key=candidate.supply_key,
        supply_name=supply.get("name")
        or candidate.evidence.get("supply_name")
        or candidate.supply_key,
        candidate_id=candidate.id,
        replaced_at=utcnow(),
    )
    db.add(record)
    db.commit()
    db.refresh(record)
    return _replacement_json(record)


@router.post("/replacement-candidates/{candidate_id}/dismiss")
def dismiss_candidate(candidate_id: str, db: Session = Depends(get_db)):
    candidate = db.get(ReplacementCandidate, candidate_id)
    if candidate is None:
        raise HTTPException(
            404, detail={"code": "NOT_FOUND", "message": "Candidate not found"}
        )
    if candidate.status == "pending":
        candidate.status = "dismissed"
        candidate.resolved_at = utcnow()
        db.commit()
    return _candidate_json(candidate)


@router.get("/printers/{printer_id}/replacements")
def list_replacements(printer_id: str, db: Session = Depends(get_db)):
    _printer_or_404(db, printer_id)
    rows = db.scalars(
        select(ReplacementRecord)
        .where(ReplacementRecord.printer_id == printer_id)
        .order_by(ReplacementRecord.replaced_at.desc())
    ).all()
    return {"items": [_replacement_json(item) for item in rows]}


@router.post("/printers/{printer_id}/replacements", status_code=201)
def create_replacement(
    printer_id: str, body: ReplacementCreate, db: Session = Depends(get_db)
):
    _printer_or_404(db, printer_id)
    record = ReplacementRecord(
        printer_id=printer_id,
        supply_key=body.supply_key,
        supply_name=body.supply_name,
        replaced_at=body.replaced_at or utcnow(),
        note=body.note,
    )
    db.add(record)
    db.commit()
    db.refresh(record)
    return _replacement_json(record)


@router.get("/settings")
def get_settings(db: Session = Depends(get_db)):
    webhook = db.get(AppSetting, "discord_webhook")
    discord_defaults = discord_notification_preferences(db)
    discord_overrides = notification_overrides(db, "discord")
    toast_overrides = notification_overrides(db, "toast")
    return {
        "poll_interval_seconds": _setting(db, "poll_interval_seconds", 60),
        "low_toner_threshold": _setting(db, "low_toner_threshold", 20),
        "discord_configured": webhook is not None,
        "discord_notifications": discord_defaults,
        "toast_notification_overrides": toast_overrides,
        "notification_types": notification_catalog(
            db, discord_defaults, discord_overrides, toast_overrides
        ),
    }


@router.patch("/settings")
def update_settings(body: SettingsUpdate, db: Session = Depends(get_db)):
    values = body.model_dump(exclude_unset=True)
    webhook = values.pop("discord_webhook", None)
    clear_webhook = values.pop("clear_discord_webhook", False)
    discord_notifications = values.pop("discord_notifications", None)
    notification_preferences = values.pop("notification_preferences", None)
    if webhook:
        parsed = urlparse(webhook)
        if (
            parsed.scheme != "https"
            or parsed.hostname not in {"discord.com", "discordapp.com"}
            or not re.fullmatch(r"/api/webhooks/[0-9]+/[A-Za-z0-9._-]+", parsed.path)
        ):
            raise HTTPException(
                422,
                detail={
                    "code": "INVALID_WEBHOOK",
                    "message": "Use a Discord HTTPS webhook URL",
                },
            )
        db.merge(
            AppSetting(
                key="discord_webhook", value={"encrypted": encrypt_secret(webhook)}
            )
        )
    if clear_webhook:
        record = db.get(AppSetting, "discord_webhook")
        if record:
            db.delete(record)
    if discord_notifications is not None:
        current = discord_notification_preferences(db)
        current.update(discord_notifications)
        db.merge(AppSetting(key="discord_notifications", value={"value": current}))
    for channel, changes in (notification_preferences or {}).items():
        save_notification_overrides(db, channel, changes)
    for key, value in values.items():
        db.merge(AppSetting(key=key, value={"value": value}))
    db.commit()
    return get_settings(db)


@router.get("/notification-deliveries")
def list_deliveries(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
    db: Session = Depends(get_db),
):
    rows = db.scalars(
        select(NotificationDelivery)
        .order_by(NotificationDelivery.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return _page(
        [
            {
                "id": row.id,
                "status": row.status,
                "attempts": row.attempts,
                "last_error": row.last_error,
                "created_at": row.created_at.isoformat(),
                "payload": row.payload,
            }
            for row in rows
        ],
        page,
        page_size,
        db.query(NotificationDelivery).count(),
    )


@router.post("/notifications/test", status_code=202)
def test_notification(db: Session = Depends(get_db)):
    if db.get(AppSetting, "discord_webhook") is None:
        raise HTTPException(
            409,
            detail={
                "code": "WEBHOOK_NOT_CONFIGURED",
                "message": "Configure a Discord webhook first",
            },
        )
    row = NotificationDelivery(
        event_key=f"test:{uuid4()}",
        payload={
            "printer": "Printer Watcher",
            "address": "local",
            "severity": "info",
            "message": "Discord notifications are configured.",
            "transition": "test",
            "notification_category": "test",
        },
    )
    db.add(row)
    db.commit()
    return {"status": "queued", "delivery_id": row.id}


@router.get("/health/live")
def live():
    return {"status": "ok"}


@router.get("/health/ready")
def ready(db: Session = Depends(get_db)):
    db.execute(select(Printer.id).limit(1))
    return {"status": "ready", "database": "ok"}


def _setting(db: Session, key: str, default: int) -> int:
    row = db.get(AppSetting, key)
    return int(row.value["value"]) if row else default


def _alert_json(item: AlertEpisode) -> dict:
    return {
        "id": item.id,
        "printer_id": item.printer_id,
        "key": item.alert_key,
        "severity": item.severity,
        "message": item.message,
        "opened_at": item.opened_at.isoformat(),
        "last_seen_at": item.last_seen_at.isoformat(),
        "resolved_at": item.resolved_at.isoformat() if item.resolved_at else None,
    }


def _candidate_json(item: ReplacementCandidate) -> dict:
    return {
        "id": item.id,
        "printer_id": item.printer_id,
        "supply_key": item.supply_key,
        "evidence": item.evidence,
        "status": item.status,
        "created_at": item.created_at.isoformat(),
    }


def _replacement_json(item: ReplacementRecord) -> dict:
    return {
        "id": item.id,
        "printer_id": item.printer_id,
        "supply_key": item.supply_key,
        "supply_name": item.supply_name,
        "replaced_at": item.replaced_at.isoformat(),
        "note": item.note,
        "candidate_id": item.candidate_id,
    }
