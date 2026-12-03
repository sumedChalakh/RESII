"""
Tests for Alembic baseline migration & SQLite batch mode (Amendment 9).
"""

import os
from sqlalchemy import create_engine
from alembic import command
from alembic.config import Config
from api.models import Base


def _alembic_cfg(db_url: str) -> Config:
    repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
    ini_path = os.path.join(repo_root, "alembic.ini")
    cfg = Config(ini_path)
    cfg.set_main_option("script_location", os.path.join(repo_root, "api", "migrations"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    return cfg


def test_alembic_upgrade_head_and_check_empty_diff(tmp_path):
    """Fresh database upgraded via Alembic has zero autogenerate diff."""
    db_file = tmp_path / "alembic_fresh.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    cfg = _alembic_cfg(db_url)

    command.upgrade(cfg, "head")
    command.check(cfg)


def test_alembic_stamp_head_on_create_all_db(tmp_path):
    """Existing create_all database stamped to head has zero autogenerate diff."""
    db_file = tmp_path / "alembic_existing.db"
    db_url = f"sqlite:///{db_file.as_posix()}"

    eng = create_engine(db_url)
    Base.metadata.create_all(bind=eng)
    eng.dispose()

    cfg = _alembic_cfg(db_url)
    command.stamp(cfg, "head")
    command.check(cfg)
