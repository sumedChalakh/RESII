"""add_job_listings_trigram

Revision ID: b1c2d3e4f5a6
Revises: a9b8c7d6e5f4
Create Date: 2026-12-18 19:40:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b1c2d3e4f5a6'
down_revision: Union[str, None] = 'a9b8c7d6e5f4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_CREATE_TRIGRAM_SQL = """
CREATE VIRTUAL TABLE IF NOT EXISTS job_listings_trigram USING fts5(
    job_id UNINDEXED,
    job_title,
    company_name,
    skills_text,
    tokenize = 'trigram'
)
"""

_CREATE_TRI_INSERT_SQL = """
CREATE TRIGGER IF NOT EXISTS trg_job_listings_tri_ai
AFTER INSERT ON job_listings
WHEN NEW.is_active = 1
BEGIN
    INSERT INTO job_listings_trigram(rowid, job_id, job_title, company_name, skills_text)
    VALUES (
        NEW.rowid,
        NEW.id,
        coalesce(NEW.job_title, ''),
        coalesce(NEW.company_name, ''),
        replace(replace(replace(replace(coalesce(NEW.required_skills, '') || ' ' || coalesce(NEW.normalized_skills, ''), '[', ' '), ']', ' '), '"', ' '), ',', ' ')
    );
END
"""

_CREATE_TRI_UPDATE_SQL = """
CREATE TRIGGER IF NOT EXISTS trg_job_listings_tri_au
AFTER UPDATE ON job_listings
BEGIN
    DELETE FROM job_listings_trigram WHERE rowid = OLD.rowid;
    INSERT INTO job_listings_trigram(rowid, job_id, job_title, company_name, skills_text)
    SELECT
        NEW.rowid,
        NEW.id,
        coalesce(NEW.job_title, ''),
        coalesce(NEW.company_name, ''),
        replace(replace(replace(replace(coalesce(NEW.required_skills, '') || ' ' || coalesce(NEW.normalized_skills, ''), '[', ' '), ']', ' '), '"', ' '), ',', ' ')
    WHERE NEW.is_active = 1;
END
"""

_CREATE_TRI_DELETE_SQL = """
CREATE TRIGGER IF NOT EXISTS trg_job_listings_tri_ad
AFTER DELETE ON job_listings
BEGIN
    DELETE FROM job_listings_trigram WHERE rowid = OLD.rowid;
END
"""

_BACKFILL_TRIGRAM_SQL = """
INSERT INTO job_listings_trigram(rowid, job_id, job_title, company_name, skills_text)
SELECT
    rowid,
    id,
    coalesce(job_title, ''),
    coalesce(company_name, ''),
    replace(replace(replace(replace(coalesce(required_skills, '') || ' ' || coalesce(normalized_skills, ''), '[', ' '), ']', ' '), '"', ' '), ',', ' ')
FROM job_listings
WHERE is_active = 1
"""


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "sqlite":
        return

    op.execute(sa.text(_CREATE_TRIGRAM_SQL))
    op.execute(sa.text(_CREATE_TRI_INSERT_SQL))
    op.execute(sa.text(_CREATE_TRI_UPDATE_SQL))
    op.execute(sa.text(_CREATE_TRI_DELETE_SQL))
    op.execute(sa.text("DELETE FROM job_listings_trigram"))
    op.execute(sa.text(_BACKFILL_TRIGRAM_SQL))
    op.execute(sa.text("INSERT INTO job_listings_trigram(job_listings_trigram) VALUES('optimize')"))


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "sqlite":
        return

    op.execute(sa.text("DROP TRIGGER IF EXISTS trg_job_listings_tri_ad"))
    op.execute(sa.text("DROP TRIGGER IF EXISTS trg_job_listings_tri_au"))
    op.execute(sa.text("DROP TRIGGER IF EXISTS trg_job_listings_tri_ai"))
    op.execute(sa.text("DROP TABLE IF EXISTS job_listings_trigram"))
