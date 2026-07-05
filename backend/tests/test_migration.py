from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect


def _build_alembic_config(database_url: str) -> Config:
    backend_root = Path(__file__).resolve().parents[1]
    config = Config(str(backend_root / "alembic.ini"))
    config.set_main_option("script_location", str(backend_root / "alembic"))
    config.set_main_option("sqlalchemy.url", database_url)
    return config


def test_migration_upgrade_and_downgrade_smoke(tmp_path):
    db_path = tmp_path / "migration_smoke.db"
    database_url = f"sqlite:///{db_path}"
    config = _build_alembic_config(database_url)

    command.upgrade(config, "head")

    engine = create_engine(database_url)
    inspector = inspect(engine)
    table_names = set(inspector.get_table_names())

    assert "practice_sessions" in table_names
    assert "reference_pieces" in table_names
    assert "reference_notes" in table_names
    assert "segments" in table_names
    assert "performance_notes" in table_names

    perf_indexes = {idx["name"] for idx in inspector.get_indexes("performance_notes")}
    assert "ix_performance_notes_segment_onset" in perf_indexes
    ref_columns = {col["name"] for col in inspector.get_columns("reference_pieces")}
    assert "file_sha256" in ref_columns
    assert "coarse_seed_signature" in ref_columns
    assert "seed_version" in ref_columns
    ref_indexes = {idx["name"] for idx in inspector.get_indexes("reference_pieces")}
    assert "ix_reference_pieces_seed_version" in ref_indexes

    engine.dispose()

    command.downgrade(config, "base")
    downgraded_engine = create_engine(database_url)
    downgraded_tables = set(inspect(downgraded_engine).get_table_names())
    assert "performance_notes" not in downgraded_tables
    assert "segments" not in downgraded_tables
    downgraded_engine.dispose()
