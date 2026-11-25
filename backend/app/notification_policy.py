import re

from sqlalchemy.orm import Session

from app.models import AppSetting

DISCORD_NOTIFICATION_DEFAULTS = {
    "supply_low": True,
    "supply_empty": True,
    "system_failure": True,
    "paper_stop": True,
}
DISCORD_NOTIFICATION_CATEGORIES = frozenset(DISCORD_NOTIFICATION_DEFAULTS)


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
        return None
    if (
        key.startswith("web:")
        and "toner" in normalized
        and any(word in normalized for word in ("empty", "out", "exhausted", "tom"))
    ):
        return "supply_empty"

    if "paper" in normalized or "tray" in normalized or "papir" in normalized:
        if re.search(r"\b(low|near|almost|låg|lav)\b", normalized):
            return None
        jam = r"(?:jam(?:med)?|paper\s*stop|papirstop)"
        if re.search(rf"\b(?:no|without|not)\b.{{0,20}}\b{jam}\b", normalized):
            return None
        if re.search(rf"\b{jam}\b", normalized):
            return "paper_stop"
        empty_paper_patterns = (
            r"\bno\s+(?:\w+\s+){0,2}paper(?:\s+tray(?:\s*\d+)?)?\b",
            r"\b(?:paper|papir|tray)\b.{0,40}\b(?:empty|out|exhausted|opbrugt|tom|mangler)\b",
            r"\b(?:empty|out\s+of|exhausted|mangler)\b.{0,40}\b(?:paper|papir|tray)\b",
        )
        if any(re.search(pattern, normalized) for pattern in empty_paper_patterns):
            return None
        if severity == "error":
            return "paper_stop"
        return None

    if key in {"device:operational", "device:communication"}:
        return "system_failure" if severity == "error" else None
    if severity == "error":
        return "system_failure"
    return None
