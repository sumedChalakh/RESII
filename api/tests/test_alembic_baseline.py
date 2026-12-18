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


def test_init_db_skips_create_all_when_alembic_tracked_or_production(tmp_path, monkeypatch):
    """Startup init_db must not silently create tables when Alembic tracks the DB or in production."""
    from sqlalchemy import inspect as sa_inspect, text as sa_text
    from api.config import settings
    from api.db import init_db

    # 1. Alembic-tracked SQLite database: drop a non-core table check via missing table creation
    db1 = tmp_path / "alembic_tracked.db"
    eng1 = create_engine(f"sqlite:///{db1.as_posix()}")
    with eng1.begin() as conn:
        conn.execute(sa_text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL PRIMARY KEY)"))
        conn.execute(sa_text("INSERT INTO alembic_version (version_num) VALUES ('313b778d5be3')"))
    init_db(custom_engine=eng1)
    assert not sa_inspect(eng1).has_table("job_dedup_audit"), "init_db must not create_all when alembic_version exists"
    eng1.dispose()

    # 2. Production environment: never run create_all even without alembic_version
    db2 = tmp_path / "prod_no_alembic.db"
    eng2 = create_engine(f"sqlite:///{db2.as_posix()}")
    monkeypatch.setattr(settings.security, "ENVIRONMENT", "production")
    init_db(custom_engine=eng2)
    assert not sa_inspect(eng2).has_table("users"), "init_db must not create_all in production"
    eng2.dispose()


def test_d3e4f5a6b7c8_reconciles_existing_job_dedup_audit_preserving_rows(tmp_path):
    """d3e4f5a6b7c8 preserves an existing job_dedup_audit table & rows and restores missing indexes/defaults."""
    from sqlalchemy import inspect as sa_inspect, text as sa_text

    db_file = tmp_path / "reconcile_audit.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    cfg = _alembic_cfg(db_url)
    command.upgrade(cfg, "c2d3e4f5a6b7")

    eng = create_engine(db_url)
    with eng.begin() as conn:
        # Simulate pre-existing out-of-band create_all table (missing defaults and missing status index)
        conn.execute(sa_text("""
            CREATE TABLE job_dedup_audit (
                id VARCHAR(64) NOT NULL PRIMARY KEY,
                merge_batch_id VARCHAR(64) NOT NULL,
                winner_id VARCHAR(64) NOT NULL,
                loser_id VARCHAR(64) NOT NULL,
                reason VARCHAR(64) NOT NULL,
                confidence FLOAT NOT NULL,
                loser_prev_is_active BOOLEAN NOT NULL,
                loser_prev_verification_status VARCHAR(32) NOT NULL,
                loser_prev_canonical_job_id VARCHAR(64),
                loser_prev_updated_at VARCHAR(64) NOT NULL,
                winner_prev_snapshot JSON NOT NULL,
                winner_post_snapshot JSON NOT NULL,
                status VARCHAR(32) NOT NULL,
                merged_at VARCHAR(64) NOT NULL,
                reverted_at VARCHAR(64)
            )
        """))
        conn.execute(sa_text("""
            INSERT INTO job_dedup_audit (
                id, merge_batch_id, winner_id, loser_id, reason, confidence,
                loser_prev_is_active, loser_prev_verification_status, loser_prev_canonical_job_id,
                loser_prev_updated_at, winner_prev_snapshot, winner_post_snapshot, status, merged_at
            ) VALUES (
                'aud_keep_1', 'batch_1', 'w1', 'l1', 'url_match', 1.0,
                1, 'verified', NULL, '2026-12-18T00:00:00Z', '{}', '{}', 'applied', '2026-12-18T00:00:00Z'
            )
        """))
    eng.dispose()

    command.upgrade(cfg, "head")
    command.check(cfg)

    eng2 = create_engine(db_url)
    insp = sa_inspect(eng2)
    idxs = {i["name"] for i in insp.get_indexes("job_dedup_audit")}
    cols = {c["name"]: c for c in insp.get_columns("job_dedup_audit")}
    with eng2.connect() as conn:
        kept = conn.execute(sa_text("SELECT id FROM job_dedup_audit")).fetchall()
    eng2.dispose()

    assert kept == [("aud_keep_1",)]
    assert {
        "ix_job_dedup_audit_merge_batch_id",
        "ix_job_dedup_audit_winner_id",
        "ix_job_dedup_audit_loser_id",
        "ix_job_dedup_audit_status",
    } <= idxs
    assert cols["winner_prev_snapshot"]["default"] is not None
    assert cols["winner_post_snapshot"]["default"] is not None
    assert cols["status"]["default"] is not None
