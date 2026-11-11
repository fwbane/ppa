from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text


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


def test_migration_0002_adds_pattern_columns_and_preserves_existing_rows(tmp_path):
    db_path = tmp_path / "migration_0002.db"
    database_url = f"sqlite:///{db_path}"
    config = _build_alembic_config(database_url)

    # Land on 0001 first (the schema every pre-existing row was written
    # under), insert a row the way legacy ingestion always has -- with no
    # notion of pattern_family/pattern_params -- then upgrade to head and
    # confirm that row is still there, untouched, with both new columns
    # simply absent/NULL rather than the upgrade rejecting or truncating it.
    command.upgrade(config, "0001_initial_schema")
    engine = create_engine(database_url)
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO reference_pieces "
                "(id, title, composer, file_sha256, coarse_seed_signature, seed_version, created_at) "
                "VALUES ('ref-pre-0002', 'Prelude', 'Bach', :sha, '[60, 62, 64]', 1, '2026-01-01 00:00:00')"
            ),
            {"sha": "a" * 64},
        )
    engine.dispose()

    command.upgrade(config, "head")

    engine = create_engine(database_url)
    inspector = inspect(engine)

    ref_columns = {col["name"]: col for col in inspector.get_columns("reference_pieces")}
    assert "pattern_family" in ref_columns
    assert ref_columns["pattern_family"]["nullable"] is True
    assert "pattern_params" in ref_columns
    assert ref_columns["pattern_params"]["nullable"] is True

    ref_indexes = {idx["name"] for idx in inspector.get_indexes("reference_pieces")}
    assert "ix_reference_pieces_pattern_family" in ref_indexes

    with engine.connect() as connection:
        row = connection.execute(
            text("SELECT title, composer, pattern_family, pattern_params FROM reference_pieces WHERE id = 'ref-pre-0002'")
        ).one()
    assert row.title == "Prelude"
    assert row.composer == "Bach"
    assert row.pattern_family is None
    assert row.pattern_params is None
    engine.dispose()

    command.downgrade(config, "0001_initial_schema")
    downgraded_engine = create_engine(database_url)
    downgraded_columns = {col["name"] for col in inspect(downgraded_engine).get_columns("reference_pieces")}
    assert "pattern_family" not in downgraded_columns
    assert "pattern_params" not in downgraded_columns
    downgraded_engine.dispose()
