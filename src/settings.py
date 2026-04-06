"""Application settings and environment-driven configuration."""

import os

from .db_manager import DB_PATH as DEFAULT_DB_PATH


def _split_csv_env(value: str | None) -> list[str]:
    if not value:
        return []
    return [item.strip() for item in value.split(",") if item.strip()]


DB_PATH: str = os.getenv("PPA_DB_PATH", DEFAULT_DB_PATH)
PERFORMANCE_DATA_DIR: str = os.getenv("PPA_PERFORMANCE_DATA_DIR", "data/performance")
DEFAULT_CORS_ORIGINS: list[str] = [
    "http://localhost:5173",
    "http://localhost:3000",
    "http://127.0.0.1:5173",
    "http://127.0.0.1:3000",
]
CORS_ALLOW_ORIGINS: list[str] = (
    _split_csv_env(os.getenv("PPA_CORS_ORIGINS")) or DEFAULT_CORS_ORIGINS
)
