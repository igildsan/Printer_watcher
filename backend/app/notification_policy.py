import re
from dataclasses import dataclass
from hashlib import sha256

from sqlalchemy import func, select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.models import AlertEpisode, AppSetting
from app.printer_alert_codes import STANDARD_ALERT_LABELS

DISCORD_NOTIFICATION_DEFAULTS = {
    "supply_low": True,
    "supply_empty": True,
    "system_failure": True,
    "paper_stop": True,
}
DISCORD_NOTIFICATION_CATEGORIES = frozenset(DISCORD_NOTIFICATION_DEFAULTS)
CRITICAL_ALERT_CATEGORIES = frozenset({"paper_stop", "supply_empty", "system_failure"})
NOTIFIABLE_SEVERITIES = ("warning", "error", "critical")


@dataclass(frozen=True)
class NotificationType:
    key: str
    label: str
    severity: str | None
    category: str | None = None


BUILTIN_NOTIFICATION_TYPES = {
    item.key: item
    for item in (
        NotificationType("supply_warning", "Low toner or ink warning", "warning"),
        NotificationType(
            "supply_low", "Toner or ink at 5% or lower", "critical", "supply_low"
        ),
        NotificationType(
            "supply_empty", "Toner or ink is empty", "critical", "supply_empty"
        ),
        NotificationType("paper_low", "Low paper", "warning"),
        NotificationType("paper_empty", "Paper tray is empty", "warning"),
        NotificationType("paper_jam", "Paper jam", "error", "paper_stop"),
        NotificationType("paper_stop", "Paper stop", "error", "paper_stop"),
        NotificationType("paper_error", "Paper or tray error", "error", "paper_stop"),
        NotificationType(
            "unreachable", "Printer unreachable", "error", "system_failure"
        ),
        NotificationType(
            "system_failure", "Printer system failure", "error", "system_failure"
        ),
        NotificationType("device_warning", "Printer status warning", "warning"),
    )
}


def notification_overrides(db: Session, channel: str) -> dict[str, bool]:
    setting = db.get(AppSetting, f"{channel}_notification_types")
    stored = setting.value.get("value") if setting else None
    if not isinstance(stored, dict):
        return {}
    return {key: value for key, value in stored.items() if isinstance(value, bool)}


def save_notification_overrides(
    db: Session, channel: str, changes: dict[str, bool]
) -> None:
    if not changes:
        return
    key = f"{channel}_notification_types"
    if db.get_bind().dialect.name == "sqlite":
        statement = sqlite_insert(AppSetting).values(key=key, value={"value": changes})
        db.execute(
            statement.on_conflict_do_update(
                index_elements=[AppSetting.key],
                set_={
                    "value": func.json_patch(AppSetting.value, statement.excluded.value)
                },
            )
        )
    else:
        current = notification_overrides(db, channel)
        current.update(changes)
        db.merge(AppSetting(key=key, value={"value": current}))


def notification_catalog(
    db: Session,
    discord_defaults: dict[str, bool],
    discord_overrides: dict[str, bool],
    toast_overrides: dict[str, bool],
) -> list[dict]:
    types = BUILTIN_NOTIFICATION_TYPES.copy()
    history = db.execute(
        select(AlertEpisode.alert_key, AlertEpisode.message, AlertEpisode.severity)
        .where(AlertEpisode.severity.in_(NOTIFIABLE_SEVERITIES))
        .distinct()
        .order_by(AlertEpisode.alert_key, AlertEpisode.message, AlertEpisode.severity)
    )
    for key, message, severity in history:
        category = alert_notification_category(
            {"key": key, "message": message, "severity": severity}
        )
        kind = notification_type(key, message, severity, category)
        types.setdefault(kind.key, kind)
    for code, label in STANDARD_ALERT_LABELS.items():
        key = f"snmp_{code}"
        types.setdefault(key, NotificationType(key, label, None))
    return [
        {
            "key": kind.key,
            "label": kind.label,
            "severity": kind.severity,
            "discord": discord_overrides.get(
                kind.key,
                discord_defaults.get(kind.category, False) if kind.severity else None,
            ),
            "toast": toast_overrides.get(
                kind.key,
                kind.category in CRITICAL_ALERT_CATEGORIES if kind.severity else None,
            ),
        }
        for kind in types.values()
    ]


def notification_type(
    key: str, message: str, severity: str, category: str | None
) -> NotificationType:
    normalized = message.casefold()
    snmp_code = re.fullmatch(r"snmp:[^:]+:(\d+|alert)", key)
    if snmp_code and snmp_code[1].isdigit():
        code = int(snmp_code[1])
        if code in STANDARD_ALERT_LABELS:
            return NotificationType(
                f"snmp_{code}", STANDARD_ALERT_LABELS[code], severity, category
            )

    builtin = None
    if category in {"supply_low", "supply_empty"}:
        builtin = category
    elif key.startswith("supply:") and key.endswith(":toner"):
        builtin = "supply_warning"
    elif key == "device:communication":
        builtin = "unreachable"
    elif key == "device:operational":
        builtin = "device_warning" if severity == "warning" else "system_failure"
    elif category == "paper_stop":
        if re.search(r"\bjam(?:med)?\b", normalized):
            builtin = "paper_jam"
        elif re.search(r"\b(?:paper\s*stop|papirstop)\b", normalized):
            builtin = "paper_stop"
        elif key == "web:paper-or-tray-error":
            builtin = "paper_error"
    elif any(word in normalized for word in ("paper", "tray", "papir")):
        if _is_low_paper(normalized):
            builtin = "paper_low"
        elif _is_empty_paper(normalized):
            builtin = "paper_empty"
    if builtin is not None:
        return BUILTIN_NOTIFICATION_TYPES[builtin]

    if snmp_code:
        # Generic codes share a number across unrelated problems.
        code = snmp_code[1]
        key = f"snmp:{code}"
        if code in {"0", "1", "2", "alert"}:
            key = f"{key}:{' '.join(normalized.split())}"
    digest = sha256(key.encode()).hexdigest()
    return NotificationType(f"reported_{digest}", message, severity, category)


def has_specific_or_noncritical_paper_issue(alerts: list[dict]) -> bool:
    return any(
        alert.get("notification_category") in CRITICAL_ALERT_CATEGORIES
        or (
            alert.get("notification_category") is None
            and any(
                word in str(alert.get("message", "")).casefold()
                for word in ("paper", "tray", "papir")
            )
        )
        for alert in alerts
    )


def discord_notification_preferences(db: Session) -> dict[str, bool]:
    setting = db.get(AppSetting, "discord_notifications")
    stored = setting.value.get("value", {}) if setting else {}
    if not isinstance(stored, dict):
        stored = {}
    return {
        category: stored.get(category)
        if isinstance(stored.get(category), bool)
        else default
        for category, default in DISCORD_NOTIFICATION_DEFAULTS.items()
    }


def category_enabled(db: Session, category: str | None) -> bool:
    if category not in DISCORD_NOTIFICATION_CATEGORIES:
        return False
    return discord_notification_preferences(db)[category]


def alert_notification_category(
    alert: dict, operational_status: str | None = None
) -> str | None:
    explicit = alert.get("notification_category")
    if explicit in DISCORD_NOTIFICATION_CATEGORIES:
        return explicit

    key = str(alert.get("key", ""))
    message = str(alert.get("message", ""))
    normalized = message.casefold()
    severity = alert.get("severity")

    if key.startswith("supply:") and key.endswith(":out"):
        return "supply_empty"
    if key.startswith("supply:") and key.endswith(":toner"):
        return "supply_low" if severity == "critical" else None
    if (
        key.startswith("web:")
        and "toner" in normalized
        and any(word in normalized for word in ("empty", "out", "exhausted", "tom"))
    ):
        return "supply_empty"

    if "paper" in normalized or "tray" in normalized or "papir" in normalized:
        if _is_low_paper(normalized):
            return None
        jam = r"(?:jam(?:med)?|paper\s*stop|papirstop)"
        if re.search(rf"\b(?:no|without|not)\b.{{0,20}}\b{jam}\b", normalized):
            return None
        if re.search(rf"\b{jam}\b", normalized):
            return "paper_stop"
        if _is_empty_paper(normalized):
            return None
        if severity == "error":
            return "paper_stop"
        return None

    if key in {"device:operational", "device:communication"}:
        return "system_failure" if severity == "error" else None
    if severity == "error":
        return "system_failure"
    return None


def _is_low_paper(message: str) -> bool:
    return bool(re.search(r"\b(low|near|almost|låg|lav)\b", message))


def _is_empty_paper(message: str) -> bool:
    patterns = (
        r"\bno\s+(?:\w+\s+){0,2}paper(?:\s+tray(?:\s*\d+)?)?\b",
        r"\b(?:paper|papir|tray)\b.{0,40}\b(?:empty|out|exhausted|opbrugt|tom|mangler)\b",
        r"\b(?:empty|out\s+of|exhausted|mangler)\b.{0,40}\b(?:paper|papir|tray)\b",
    )
    return any(re.search(pattern, message) for pattern in patterns)
