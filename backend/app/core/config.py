"""Environment-driven service configuration."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Anchor to the backend package dir so paths are correct regardless of the
# process's current working directory (e.g. `cd backend` vs. repo root).
BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
DEFAULT_DATABASE_URL = f"sqlite:///{BACKEND_DIR / 'backend.db'}"


class Settings(BaseSettings):
    """Runtime settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=BACKEND_DIR / ".env",
        env_prefix="BACKEND_",
        case_sensitive=False,
        extra="ignore",
    )

    service_name: str = Field(default="midi-backend")
    service_version: str = Field(default="0.1.0")
    environment: Literal["local", "dev", "staging", "prod"] = Field(default="local")
    api_prefix: str = Field(default="/api")
    debug: bool = Field(default=False)
    database_url: str = Field(default=DEFAULT_DATABASE_URL)
    # Durable home for raw practice MIDI uploads (not the OS temp dir).
    upload_dir: Path = Field(default=BACKEND_DIR / "uploads")
    cors_origins: str = Field(default="http://localhost:5173,http://localhost:3000")

    @field_validator("api_prefix")
    @classmethod
    def validate_api_prefix(cls, value: str) -> str:
        if not value.startswith("/"):
            raise ValueError("api_prefix must start with '/'")
        return value.rstrip("/") or "/"

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    """Return cached settings to keep config stable for each process."""
    return Settings()


def validate_settings_on_startup() -> Settings:
    """Force settings parsing during startup to fail fast if env is invalid."""
    return get_settings()
