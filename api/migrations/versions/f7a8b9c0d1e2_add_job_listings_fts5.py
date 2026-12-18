"""add_job_listings_fts5

Revision ID: f7a8b9c0d1e2
Revises: 313b778d5be3
Create Date: 2026-12-18 03:30:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'f7a8b9c0d1e2'
down_revision: Union[str, None] = '313b778d5be3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_CREATE_FTS_SQL = """
CREATE VIRTUAL TABLE IF NOT EXISTS job_listings_fts USING fts5(
    job_id UNINDEXED,
    job_title,
    company_name,
    required_skills,
    preferred_skills,
    location,
    employment_type,
    experience_level,
    industry,
    job_function,
    description,
    tokenize = 'porter unicode61'
)
"""

_CREATE_TRIGGER_INSERT_SQL = """
CREATE TRIGGER IF NOT EXISTS trg_job_listings_fts_ai
AFTER INSERT ON job_listings
WHEN NEW.is_active = 1
BEGIN
    INSERT INTO job_listings_fts(
        rowid, job_id, job_title, company_name,
        required_skills, preferred_skills, location,
        employment_type, experience_level, industry, job_function, description
    ) VALUES (
        NEW.rowid,
        NEW.id,
        coalesce(NEW.job_title, ''),
        coalesce(NEW.company_name, ''),
        replace(replace(replace(replace(coalesce(NEW.required_skills, ''), '[', ' '), ']', ' '), '"', ' '), ',', ' '),
        replace(replace(replace(replace(coalesce(NEW.preferred_skills, ''), '[', ' '), ']', ' '), '"', ' '), ',', ' '),
        trim(coalesce(NEW.location, '') || ' ' || coalesce(NEW.city, '') || ' ' || coalesce(NEW.country, '')),
        replace(coalesce(NEW.employment_type, ''), '_', ' '),
        replace(coalesce(NEW.experience_level, ''), '_', ' '),
        coalesce(NEW.department, ''),
        coalesce(NEW.department, ''),
        coalesce(NEW.description, '')
    );
END
"""

_CREATE_TRIGGER_UPDATE_SQL = """
CREATE TRIGGER IF NOT EXISTS trg_job_listings_fts_au
AFTER UPDATE ON job_listings
BEGIN
    DELETE FROM job_listings_fts WHERE rowid = OLD.rowid;
    INSERT INTO job_listings_fts(
        rowid, job_id, job_title, company_name,
        required_skills, preferred_skills, location,
        employment_type, experience_level, industry, job_function, description
    )
    SELECT
        NEW.rowid,
        NEW.id,
        coalesce(NEW.job_title, ''),
        coalesce(NEW.company_name, ''),
        replace(replace(replace(replace(coalesce(NEW.required_skills, ''), '[', ' '), ']', ' '), '"', ' '), ',', ' '),
        replace(replace(replace(replace(coalesce(NEW.preferred_skills, ''), '[', ' '), ']', ' '), '"', ' '), ',', ' '),
        trim(coalesce(NEW.location, '') || ' ' || coalesce(NEW.city, '') || ' ' || coalesce(NEW.country, '')),
        replace(coalesce(NEW.employment_type, ''), '_', ' '),
        replace(coalesce(NEW.experience_level, ''), '_', ' '),
        coalesce(NEW.department, ''),
        coalesce(NEW.department, ''),
        coalesce(NEW.description, '')
    WHERE NEW.is_active = 1;
END
"""

_CREATE_TRIGGER_DELETE_SQL = """
CREATE TRIGGER IF NOT EXISTS trg_job_listings_fts_ad
AFTER DELETE ON job_listings
BEGIN
    DELETE FROM job_listings_fts WHERE rowid = OLD.rowid;
END
"""

_BACKFILL_FTS_SQL = """
INSERT INTO job_listings_fts(
    rowid, job_id, job_title, company_name,
    required_skills, preferred_skills, location,
    employment_type, experience_level, industry, job_function, description
)
SELECT
    rowid,
    id,
    coalesce(job_title, ''),
    coalesce(company_name, ''),
    replace(replace(replace(replace(coalesce(required_skills, ''), '[', ' '), ']', ' '), '"', ' '), ',', ' '),
    replace(replace(replace(replace(coalesce(preferred_skills, ''), '[', ' '), ']', ' '), '"', ' '), ',', ' '),
    trim(coalesce(location, '') || ' ' || coalesce(city, '') || ' ' || coalesce(country, '')),
    replace(coalesce(employment_type, ''), '_', ' '),
    replace(coalesce(experience_level, ''), '_', ' '),
    coalesce(department, ''),
    coalesce(department, ''),
    coalesce(description, '')
FROM job_listings
WHERE is_active = 1
"""


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "sqlite":
        return

    op.execute(sa.text(_CREATE_FTS_SQL))
    op.execute(sa.text(_CREATE_TRIGGER_INSERT_SQL))
    op.execute(sa.text(_CREATE_TRIGGER_UPDATE_SQL))
    op.execute(sa.text(_CREATE_TRIGGER_DELETE_SQL))
    op.execute(sa.text("DELETE FROM job_listings_fts"))
    op.execute(sa.text(_BACKFILL_FTS_SQL))
    op.execute(sa.text("INSERT INTO job_listings_fts(job_listings_fts) VALUES('optimize')"))


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "sqlite":
        return

    op.execute(sa.text("DROP TRIGGER IF EXISTS trg_job_listings_fts_ad"))
    op.execute(sa.text("DROP TRIGGER IF EXISTS trg_job_listings_fts_au"))
    op.execute(sa.text("DROP TRIGGER IF EXISTS trg_job_listings_fts_ai"))
    op.execute(sa.text("DROP TABLE IF EXISTS job_listings_fts"))
