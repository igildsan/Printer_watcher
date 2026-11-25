from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.collectors.network import normalize_address


class PrinterCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    address: str
    location: str | None = Field(default=None, max_length=120)
    model: str | None = Field(default=None, max_length=160)
    collection_mode: Literal["auto", "snmp_only", "web_only"] = "auto"
    web_adapter: str | None = Field(default=None, max_length=40)
    community: str | None = Field(default=None, max_length=128)

    @field_validator("address")
    @classmethod
    def valid_private_address(cls, value: str) -> str:
        return normalize_address(value)

    @field_validator("name")
    @classmethod
    def trim_name(cls, value: str) -> str:
        result = value.strip()
        if not result:
            raise ValueError("Name cannot be empty")
        return result


class PrinterUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    address: str | None = None
    location: str | None = Field(default=None, max_length=120)
    model: str | None = Field(default=None, max_length=160)
    collection_mode: Literal["auto", "snmp_only", "web_only"] | None = None
    web_adapter: str | None = Field(default=None, max_length=40)
    community: str | None = Field(default=None, max_length=128)
    enabled: bool | None = None

    @field_validator("address")
    @classmethod
    def valid_private_address(cls, value: str | None) -> str | None:
        return normalize_address(value) if value is not None else value


class PrinterOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    name: str
    address: str
    location: str | None
    model: str | None
    collection_mode: str
    web_adapter: str | None
    enabled: bool
    last_poll_at: datetime | None
    consecutive_failures: int
    current_observation: dict


class ReplacementCreate(BaseModel):
    supply_key: str = Field(min_length=1, max_length=255)
    supply_name: str = Field(min_length=1, max_length=255)
    replaced_at: datetime | None = None
    note: str | None = Field(default=None, max_length=500)


class DiscordNotificationSettings(BaseModel):
    supply_low: bool = True
    supply_empty: bool = True
    system_failure: bool = True
    paper_stop: bool = True


class SettingsUpdate(BaseModel):
    poll_interval_seconds: int | None = Field(default=None, ge=30, le=3600)
    low_toner_threshold: int | None = Field(default=None, ge=1, le=50)
    discord_webhook: str | None = Field(default=None, max_length=2000)
    clear_discord_webhook: bool = False
    discord_notifications: DiscordNotificationSettings | None = None
