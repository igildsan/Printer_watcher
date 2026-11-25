from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "sqlite:////data/printer-watcher.db"
    app_encryption_key: SecretStr | None = None
    poll_interval_seconds: int = Field(default=60, ge=30, le=3600)
    low_toner_threshold: int = Field(default=20, ge=1, le=50)
    allowed_networks: str = "10.0.0.0/8,172.16.0.0/12,192.168.0.0/16"
    data_dir: Path = Path("/data")
    app_environment: str = "production"
    trusted_origins: str = "http://localhost:5173,http://127.0.0.1:5173"


@lru_cache
def get_settings() -> Settings:
    return Settings()
