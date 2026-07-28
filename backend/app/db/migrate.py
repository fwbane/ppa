"""Programmatic Alembic invocation so the app can self-migrate on startup."""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config

from app.core.config import get_settings

_BACKEND_ROOT = Path(__file__).resolve().parents[2]


def run_migrations_to_head() -> None:
    """Create/upgrade the configured database to the latest Alembic revision."""
    config = Config(str(_BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(_BACKEND_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", get_settings().database_url)
    command.upgrade(config, "head")
