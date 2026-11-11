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


def test_migration_0003_adds_practice_file_sha256_unique_and_preserves_rows(tmp_path):
    db_path = tmp_path / "migration_0003.db"
    database_url = f"sqlite:///{db_path}"
    config = _build_alembic_config(database_url)

    command.upgrade(config, "0002_reference_pattern_params")
    engine = create_engine(database_url)
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO practice_sessions (id, performed_at, filename, duration_ms) "
                "VALUES ('p-pre-0003', '2026-01-01 00:00:00', 'old.mid', 1000.0)"
            )
        )
    engine.dispose()

    command.upgrade(config, "head")

    engine = create_engine(database_url)
    inspector = inspect(engine)
    columns = {col["name"]: col for col in inspector.get_columns("practice_sessions")}
    assert columns["file_sha256"]["nullable"] is True
    indexes = {idx["name"]: idx for idx in inspector.get_indexes("practice_sessions")}
    assert indexes["ix_practice_sessions_file_sha256"]["unique"]

    with engine.begin() as connection:
        row = connection.execute(
            text("SELECT filename, file_sha256 FROM practice_sessions WHERE id = 'p-pre-0003'")
        ).one()
        assert row.filename == "old.mid"
        assert row.file_sha256 is None
        # Several legacy NULLs are fine; a repeated non-NULL hash is not.
        connection.execute(
            text(
                "INSERT INTO practice_sessions (id, performed_at, filename, duration_ms) "
                "VALUES ('p2', '2026-01-01 00:00:00', 'b.mid', 1.0)"
            )
        )
        connection.execute(text("UPDATE practice_sessions SET file_sha256 = :h WHERE id = 'p-pre-0003'"), {"h": "b" * 64})
    import pytest
    from sqlalchemy.exc import IntegrityError

    with pytest.raises(IntegrityError):
        with engine.begin() as connection:
            connection.execute(text("UPDATE practice_sessions SET file_sha256 = :h WHERE id = 'p2'"), {"h": "b" * 64})
    engine.dispose()

    command.downgrade(config, "0002_reference_pattern_params")
    downgraded = create_engine(database_url)
    assert "file_sha256" not in {c["name"] for c in inspect(downgraded).get_columns("practice_sessions")}
    downgraded.dispose()


def test_migration_0004_adds_practice_status_defaulting_existing_rows_to_ready(tmp_path):
    db_path = tmp_path / "migration_0004.db"
    database_url = f"sqlite:///{db_path}"
    config = _build_alembic_config(database_url)

    command.upgrade(config, "0003_practice_file_sha256")
    engine = create_engine(database_url)
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO practice_sessions (id, performed_at, filename, duration_ms) "
                "VALUES ('p-pre-0004', '2026-01-01 00:00:00', 'old.mid', 1000.0)"
            )
        )
    engine.dispose()

    command.upgrade(config, "head")

    engine = create_engine(database_url)
    columns = {col["name"]: col for col in inspect(engine).get_columns("practice_sessions")}
    assert columns["status"]["nullable"] is False
    assert columns["error_message"]["nullable"] is True
    with engine.begin() as connection:
        row = connection.execute(
            text("SELECT filename, status, error_message FROM practice_sessions WHERE id = 'p-pre-0004'")
        ).one()
        assert row.filename == "old.mid"
        assert row.status == "ready"
        assert row.error_message is None
        # Rows inserted without a status (e.g. by older scripts) also default to 'ready'.
        connection.execute(
            text(
                "INSERT INTO practice_sessions (id, performed_at, filename, duration_ms) "
                "VALUES ('p-new', '2026-01-02 00:00:00', 'new.mid', 1.0)"
            )
        )
        assert connection.execute(text("SELECT status FROM practice_sessions WHERE id = 'p-new'")).scalar() == "ready"
    engine.dispose()

    command.downgrade(config, "0003_practice_file_sha256")
    downgraded = create_engine(database_url)
    downgraded_columns = {c["name"] for c in inspect(downgraded).get_columns("practice_sessions")}
    assert "status" not in downgraded_columns
    assert "error_message" not in downgraded_columns
    assert "file_sha256" in downgraded_columns
    downgraded.dispose()
