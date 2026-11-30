from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


class Printer(Base):
    __tablename__ = "printers"
    __table_args__ = (
        Index(
            "uq_printers_active_address",
            "address",
            unique=True,
            sqlite_where=text("archived_at IS NULL"),
        ),
    )

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid4())
    )
    name: Mapped[str] = mapped_column(String(120))
    address: Mapped[str] = mapped_column(String(255), index=True)
    location: Mapped[str | None] = mapped_column(String(120), nullable=True)
    model: Mapped[str | None] = mapped_column(String(160), nullable=True)
    collection_mode: Mapped[str] = mapped_column(String(20), default="auto")
    web_adapter: Mapped[str | None] = mapped_column(String(40), nullable=True)
    community_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    archived_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc
    )
    last_poll_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    consecutive_failures: Mapped[int] = mapped_column(Integer, default=0)
    current_observation: Mapped[dict] = mapped_column(JSON, default=dict)
    poll_runs: Mapped[list["PollRun"]] = relationship(
        back_populates="printer", cascade="all, delete-orphan"
    )
    readings: Mapped[list["SupplyReading"]] = relationship(
        back_populates="printer", cascade="all, delete-orphan"
    )
    alerts: Mapped[list["AlertEpisode"]] = relationship(
        back_populates="printer", cascade="all, delete-orphan"
    )


class PrinterUserState(Base):
    __tablename__ = "printer_user_states"

    printer_id: Mapped[str] = mapped_column(
        ForeignKey("printers.id", ondelete="CASCADE"), primary_key=True
    )
    username: Mapped[str | None] = mapped_column(String(255))
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    available: Mapped[bool] = mapped_column(Boolean)


class PrinterUserEvent(Base):
    __tablename__ = "printer_user_events"
    __table_args__ = (
        Index("ix_printer_user_events_printer_time", "printer_id", "observed_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    printer_id: Mapped[str] = mapped_column(
        ForeignKey("printers.id", ondelete="CASCADE")
    )
    username: Mapped[str] = mapped_column(String(255))
    event: Mapped[str] = mapped_column(String(12))
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class PollRun(Base):
    __tablename__ = "poll_runs"
    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid4())
    )
    printer_id: Mapped[str] = mapped_column(
        ForeignKey("printers.id", ondelete="CASCADE"), index=True
    )
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc
    )
    completed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc
    )
    outcome: Mapped[str] = mapped_column(String(20))
    source: Mapped[str | None] = mapped_column(String(40), nullable=True)
    diagnostic: Mapped[str | None] = mapped_column(Text, nullable=True)
    printer: Mapped[Printer] = relationship(back_populates="poll_runs")


class SupplyReading(Base):
    __tablename__ = "supply_readings"
    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid4())
    )
    printer_id: Mapped[str] = mapped_column(
        ForeignKey("printers.id", ondelete="CASCADE"), index=True
    )
    supply_key: Mapped[str] = mapped_column(String(255), index=True)
    observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc, index=True
    )
    source: Mapped[str] = mapped_column(String(40))
    percent: Mapped[int | None] = mapped_column(Integer, nullable=True)
    supply: Mapped[dict] = mapped_column(JSON)
    printer: Mapped[Printer] = relationship(back_populates="readings")


class AlertEpisode(Base):
    __tablename__ = "alert_episodes"
    __table_args__ = (
        UniqueConstraint(
            "printer_id", "alert_key", "resolved_at", name="uq_alert_episode_state"
        ),
    )
    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid4())
    )
    printer_id: Mapped[str] = mapped_column(
        ForeignKey("printers.id", ondelete="CASCADE"), index=True
    )
    alert_key: Mapped[str] = mapped_column(String(255), index=True)
    severity: Mapped[str] = mapped_column(String(20))
    message: Mapped[str] = mapped_column(String(500))
    opened_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc
    )
    resolved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    printer: Mapped[Printer] = relationship(back_populates="alerts")


class ReplacementCandidate(Base):
    __tablename__ = "replacement_candidates"
    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid4())
    )
    printer_id: Mapped[str] = mapped_column(
        ForeignKey("printers.id", ondelete="CASCADE"), index=True
    )
    supply_key: Mapped[str] = mapped_column(String(255))
    evidence: Mapped[dict] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(20), default="pending")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc
    )
    resolved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class ReplacementRecord(Base):
    __tablename__ = "replacement_records"
    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid4())
    )
    printer_id: Mapped[str] = mapped_column(
        ForeignKey("printers.id", ondelete="CASCADE"), index=True
    )
    supply_key: Mapped[str] = mapped_column(String(255))
    supply_name: Mapped[str] = mapped_column(String(255))
    replaced_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc
    )
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    candidate_id: Mapped[str | None] = mapped_column(
        ForeignKey("replacement_candidates.id"), nullable=True, unique=True
    )


class AppSetting(Base):
    __tablename__ = "app_settings"
    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[dict] = mapped_column(JSON)


class NotificationDelivery(Base):
    __tablename__ = "notification_deliveries"
    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid4())
    )
    event_key: Mapped[str] = mapped_column(String(255), unique=True)
    payload: Mapped[dict] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc
    )
    last_error: Mapped[str | None] = mapped_column(String(300), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc
    )
