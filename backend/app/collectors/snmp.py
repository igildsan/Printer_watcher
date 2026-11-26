from dataclasses import dataclass

from app.collectors.web import Collected


@dataclass
class VarBind:
    oid: str
    value: object


async def collect_snmp(address: str, community: str = "public") -> Collected:
    try:
        from pysnmp.hlapi.v3arch.asyncio import (
            CommunityData,
            ContextData,
            ObjectIdentity,
            ObjectType,
            SnmpEngine,
            UdpTransportTarget,
            get_cmd,
            walk_cmd,
        )
    except ImportError as exc:
        raise RuntimeError("PySNMP is not installed") from exc

    engine = SnmpEngine()
    target = await UdpTransportTarget.create((address, 161), timeout=2, retries=1)
    error_indication, error_status, _error_index, bindings = await get_cmd(
        engine,
        CommunityData(community, mpModel=1),
        target,
        ContextData(),
        ObjectType(ObjectIdentity("1.3.6.1.2.1.1.1.0")),
    )
    if error_indication or error_status:
        engine.close_dispatcher()
        raise TimeoutError(str(error_indication or error_status))
    description = str(bindings[0][1]) if bindings else ""

    # Printer-MIB supplies table. Each row is keyed by the final table index.
    columns = {
        "type": "1.3.6.1.2.1.43.11.1.1.5",
        "description": "1.3.6.1.2.1.43.11.1.1.6",
        "unit": "1.3.6.1.2.1.43.11.1.1.7",
        "capacity": "1.3.6.1.2.1.43.11.1.1.8",
        "level": "1.3.6.1.2.1.43.11.1.1.9",
    }
    rows: dict[str, dict] = {}
    try:
        for name, oid in columns.items():
            async for error, status, _index, var_binds in walk_cmd(
                engine,
                CommunityData(community, mpModel=1),
                target,
                ContextData(),
                ObjectType(ObjectIdentity(oid)),
                lexicographicMode=False,
                lookupMib=False,
            ):
                if error or status:
                    if name == "type":
                        break
                    raise RuntimeError(str(error or status))
                for var_bind in var_binds:
                    object_id, value = var_bind
                    oid_text = str(object_id)
                    index = oid_text.removeprefix(oid + ".")
                    if not index or index == oid_text:
                        continue
                    rows.setdefault(index, {})[name] = str(value)
        alerts = await _walk_alerts(
            engine,
            CommunityData(community, mpModel=1),
            target,
            ContextData(),
            walk_cmd,
            ObjectType,
            ObjectIdentity,
        )
        activity = await _walk_activity(
            engine,
            CommunityData(community, mpModel=1),
            target,
            ContextData(),
            walk_cmd,
            ObjectType,
            ObjectIdentity,
        )
    finally:
        engine.close_dispatcher()

    supplies = []
    for index, row in rows.items():
        name = row.get("description", f"Supply {index}")
        level = _integer(row.get("level"))
        capacity = _integer(row.get("capacity"))
        percent = (
            round(max(0, min(100, level * 100 / capacity)))
            if level is not None and capacity and capacity > 0 and level >= 0
            else None
        )
        kind, color = _classify_supply(name, row.get("type"))
        supplies.append(
            {
                "key": index,
                "name": name[:255],
                "kind": kind,
                "color": color,
                "percent": percent,
                "level": level,
                "capacity": capacity,
                "unit": row.get("unit"),
                "state": "unknown" if level in (-1, -2, -3) else "ok",
                "part_number": None,
                "serial_number": None,
            }
        )
    if not description and not supplies:
        raise ValueError("Printer returned no usable SNMP identity or supplies")
    device_status = (
        "error"
        if any(item["severity"] == "error" for item in alerts)
        else "warning"
        if alerts
        else "ready"
        if description
        else "unknown"
    )
    sections = ["identity", "status", "activity", "alerts"] + (
        ["supplies"] if supplies else []
    )
    return Collected(
        "snmp_v2c",
        model=description[:160] if description else None,
        operational_status=device_status,
        activity=activity,
        components={"printer": device_status},
        supplies=supplies,
        alerts=alerts,
        observed_sections=sections,
    )


async def _walk_activity(
    engine, community, target, context, walk_cmd, object_type, object_identity
) -> str | None:
    oid = "1.3.6.1.2.1.25.3.5.1.1"
    try:
        async for error, status, _index, bindings in walk_cmd(
            engine,
            community,
            target,
            context,
            object_type(object_identity(oid)),
            lexicographicMode=False,
            lookupMib=False,
        ):
            if error or status:
                return None
            for object_id, value in bindings:
                suffix = str(object_id).removeprefix(f"{oid}.")
                if suffix != str(object_id):
                    activity = _activity_from_status(value)
                    if activity:
                        return activity
    except Exception:
        return None
    return None


def _activity_from_status(value: object) -> str | None:
    value_text = str(value).strip().casefold()
    activity_by_value = {
        "3": "idle",
        "idle": "idle",
        "idle(3)": "idle",
        "4": "printing",
        "printing": "printing",
        "printing(4)": "printing",
        "5": "warming_up",
        "warmup": "warming_up",
        "warm-up": "warming_up",
        "warmup(5)": "warming_up",
        "warm-up(5)": "warming_up",
    }
    return activity_by_value.get(value_text)


async def _walk_alerts(
    engine, community, target, context, walk_cmd, object_type, object_identity
) -> list[dict]:
    columns = {
        "severity": "1.3.6.1.2.1.43.18.1.1.2",
        "code": "1.3.6.1.2.1.43.18.1.1.7",
        "description": "1.3.6.1.2.1.43.18.1.1.8",
    }
    rows: dict[str, dict] = {}
    for name, oid in columns.items():
        try:
            async for error, status, _index, bindings in walk_cmd(
                engine,
                community,
                target,
                context,
                object_type(object_identity(oid)),
                lexicographicMode=False,
                lookupMib=False,
            ):
                if error or status:
                    break
                for object_id, value in bindings:
                    oid_text = str(object_id)
                    suffix = oid_text.removeprefix(oid + ".")
                    if suffix and suffix != oid_text:
                        rows.setdefault(suffix, {})[name] = str(value)
        except Exception:
            continue
    alerts = []
    for key, row in rows.items():
        severity = _integer(row.get("severity"))
        if severity is None or severity in (1, 2):
            continue
        alerts.append(
            {
                "key": f"snmp:{key}:{row.get('code', 'alert')}",
                "severity": "error" if severity == 3 else "warning",
                "message": (
                    row.get("description") or f"Printer alert {row.get('code', '')}"
                )[:500],
            }
        )
    return alerts


def _integer(value: str | None) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _classify_supply(
    name: str, supply_type: int | str | None = None
) -> tuple[str, str | None]:
    label = name.casefold()
    type_label = str(supply_type).casefold() if supply_type is not None else ""
    color = next(
        (item for item in ("black", "cyan", "magenta", "yellow") if item in label), None
    )
    # Printer-MIB type 4 is a waste toner receptacle. For receptacles, level
    # reports the remaining space, so the normal level/capacity calculation is correct.
    if (
        _integer(type_label) == 4
        or "wastetoner" in type_label
        or "waste" in label
        or "resttoner" in label
    ):
        return "waste_container", color
    if "staple" in label:
        return "other", color
    if "ink" in label:
        return "ink", color
    if "toner" in label or "cartridge" in label:
        return "toner", color
    if "drum" in label or "imaging" in label:
        return "drum", color
    if "maintenance" in label or "fuser" in label or "transfer" in label:
        return "maintenance", color
    return "other", color
