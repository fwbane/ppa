from __future__ import annotations

import tempfile
from pathlib import Path

from app.core.config import get_settings
from app.db.session import get_engine


def test_suite_never_points_at_real_database():
    assert "backend.db" not in get_settings().database_url
    tmp_root = Path(tempfile.gettempdir()).resolve()
    db_path = Path(get_engine().url.database).resolve()
    assert db_path.is_relative_to(tmp_root)
    assert db_path.parent.name.startswith("ppa-tests-")
    assert Path(get_settings().upload_dir).resolve().parent == db_path.parent
