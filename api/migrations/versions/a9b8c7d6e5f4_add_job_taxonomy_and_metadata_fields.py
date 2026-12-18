"""add_job_taxonomy_and_metadata_fields

Revision ID: a9b8c7d6e5f4
Revises: f7a8b9c0d1e2
Create Date: 2026-12-18 19:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a9b8c7d6e5f4'
down_revision: Union[str, None] = 'f7a8b9c0d1e2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_P3_TRIGGER_INSERT_SQL = """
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
        replace(replace(replace(replace(coalesce(NEW.required_skills, '') || ' ' || coalesce(NEW.normalized_skills, ''), '[', ' '), ']', ' '), '"', ' '), ',', ' '),
        replace(replace(replace(replace(coalesce(NEW.preferred_skills, ''), '[', ' '), ']', ' '), '"', ' '), ',', ' '),
        trim(coalesce(NEW.location, '') || ' ' || coalesce(NEW.city, '') || ' ' || coalesce(NEW.state, '') || ' ' || coalesce(NEW.country, '')),
        replace(coalesce(NEW.employment_type, ''), '_', ' '),
        replace(coalesce(NEW.experience_level, ''), '_', ' '),
        trim(coalesce(NEW.department, '') || ' ' || replace(replace(replace(replace(coalesce(NEW.industries, ''), '[', ' '), ']', ' '), '"', ' '), ',', ' ')),
        trim(coalesce(NEW.department, '') || ' ' || replace(replace(replace(replace(coalesce(NEW.functions, ''), '[', ' '), ']', ' '), '"', ' '), ',', ' ')),
        coalesce(NEW.description, '')
    );
END
"""

_P3_TRIGGER_UPDATE_SQL = """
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
        replace(replace(replace(replace(coalesce(NEW.required_skills, '') || ' ' || coalesce(NEW.normalized_skills, ''), '[', ' '), ']', ' '), '"', ' '), ',', ' '),
        replace(replace(replace(replace(coalesce(NEW.preferred_skills, ''), '[', ' '), ']', ' '), '"', ' '), ',', ' '),
        trim(coalesce(NEW.location, '') || ' ' || coalesce(NEW.city, '') || ' ' || coalesce(NEW.state, '') || ' ' || coalesce(NEW.country, '')),
        replace(coalesce(NEW.employment_type, ''), '_', ' '),
        replace(coalesce(NEW.experience_level, ''), '_', ' '),
        trim(coalesce(NEW.department, '') || ' ' || replace(replace(replace(replace(coalesce(NEW.industries, ''), '[', ' '), ']', ' '), '"', ' '), ',', ' ')),
        trim(coalesce(NEW.department, '') || ' ' || replace(replace(replace(replace(coalesce(NEW.functions, ''), '[', ' '), ']', ' '), '"', ' '), ',', ' ')),
        coalesce(NEW.description, '')
    WHERE NEW.is_active = 1;
END
"""

_P2_TRIGGER_INSERT_SQL = """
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

_P2_TRIGGER_UPDATE_SQL = """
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

_TRIGGER_DELETE_SQL = """
CREATE TRIGGER IF NOT EXISTS trg_job_listings_fts_ad
AFTER DELETE ON job_listings
BEGIN
    DELETE FROM job_listings_fts WHERE rowid = OLD.rowid;
END
"""

_P3_BACKFILL_FTS_SQL = """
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
    replace(replace(replace(replace(coalesce(required_skills, '') || ' ' || coalesce(normalized_skills, ''), '[', ' '), ']', ' '), '"', ' '), ',', ' '),
    replace(replace(replace(replace(coalesce(preferred_skills, ''), '[', ' '), ']', ' '), '"', ' '), ',', ' '),
    trim(coalesce(location, '') || ' ' || coalesce(city, '') || ' ' || coalesce(state, '') || ' ' || coalesce(country, '')),
    replace(coalesce(employment_type, ''), '_', ' '),
    replace(coalesce(experience_level, ''), '_', ' '),
    trim(coalesce(department, '') || ' ' || replace(replace(replace(replace(coalesce(industries, ''), '[', ' '), ']', ' '), '"', ' '), ',', ' ')),
    trim(coalesce(department, '') || ' ' || replace(replace(replace(replace(coalesce(functions, ''), '[', ' '), ']', ' '), '"', ' '), ',', ' ')),
    coalesce(description, '')
FROM job_listings
WHERE is_active = 1
"""

_P2_BACKFILL_FTS_SQL = """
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
    with op.batch_alter_table('job_listings', schema=None) as batch_op:
        batch_op.add_column(sa.Column('state', sa.String(length=128), nullable=True))
        batch_op.add_column(sa.Column('functions', sa.JSON(), server_default=sa.text("'[]'"), nullable=False))
        batch_op.add_column(sa.Column('industries', sa.JSON(), server_default=sa.text("'[]'"), nullable=False))
        batch_op.add_column(sa.Column('normalized_skills', sa.JSON(), server_default=sa.text("'[]'"), nullable=False))
        batch_op.add_column(sa.Column('internship_duration', sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column('is_paid', sa.Boolean(), nullable=True))
        batch_op.add_column(sa.Column('degree_requirements', sa.JSON(), server_default=sa.text("'[]'"), nullable=False))
        batch_op.add_column(sa.Column('graduation_batch', sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column('visa_sponsorship', sa.Boolean(), nullable=True))
        batch_op.create_index(batch_op.f('ix_job_listings_state'), ['state'], unique=False)

    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        # batch_alter_table recreates `job_listings`, which drops prior triggers; restore & upgrade them
        op.execute(sa.text("DROP TRIGGER IF EXISTS trg_job_listings_fts_ai"))
        op.execute(sa.text("DROP TRIGGER IF EXISTS trg_job_listings_fts_au"))
        op.execute(sa.text("DROP TRIGGER IF EXISTS trg_job_listings_fts_ad"))
        op.execute(sa.text(_P3_TRIGGER_INSERT_SQL))
        op.execute(sa.text(_P3_TRIGGER_UPDATE_SQL))
        op.execute(sa.text(_TRIGGER_DELETE_SQL))
        op.execute(sa.text("DELETE FROM job_listings_fts"))
        op.execute(sa.text(_P3_BACKFILL_FTS_SQL))
        op.execute(sa.text("INSERT INTO job_listings_fts(job_listings_fts) VALUES('optimize')"))


def downgrade() -> None:
    with op.batch_alter_table('job_listings', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_job_listings_state'))
        batch_op.drop_column('visa_sponsorship')
        batch_op.drop_column('graduation_batch')
        batch_op.drop_column('degree_requirements')
        batch_op.drop_column('is_paid')
        batch_op.drop_column('internship_duration')
        batch_op.drop_column('normalized_skills')
        batch_op.drop_column('industries')
        batch_op.drop_column('functions')
        batch_op.drop_column('state')

    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        op.execute(sa.text("DROP TRIGGER IF EXISTS trg_job_listings_fts_ai"))
        op.execute(sa.text("DROP TRIGGER IF EXISTS trg_job_listings_fts_au"))
        op.execute(sa.text("DROP TRIGGER IF EXISTS trg_job_listings_fts_ad"))
        op.execute(sa.text(_P2_TRIGGER_INSERT_SQL))
        op.execute(sa.text(_P2_TRIGGER_UPDATE_SQL))
        op.execute(sa.text(_TRIGGER_DELETE_SQL))
        op.execute(sa.text("DELETE FROM job_listings_fts"))
        op.execute(sa.text(_P2_BACKFILL_FTS_SQL))
        op.execute(sa.text("INSERT INTO job_listings_fts(job_listings_fts) VALUES('optimize')"))
