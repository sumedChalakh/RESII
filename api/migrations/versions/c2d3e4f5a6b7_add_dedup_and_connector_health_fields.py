"""add_dedup_and_connector_health_fields

Revision ID: c2d3e4f5a6b7
Revises: b1c2d3e4f5a6
Create Date: 2026-12-18 20:20:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c2d3e4f5a6b7'
down_revision: Union[str, None] = 'b1c2d3e4f5a6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_FTS_AI_SQL = """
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

_FTS_AU_SQL = """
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

_FTS_AD_SQL = """
CREATE TRIGGER IF NOT EXISTS trg_job_listings_fts_ad
AFTER DELETE ON job_listings
BEGIN
    DELETE FROM job_listings_fts WHERE rowid = OLD.rowid;
END
"""

_TRI_AI_SQL = """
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

_TRI_AU_SQL = """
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

_TRI_AD_SQL = """
CREATE TRIGGER IF NOT EXISTS trg_job_listings_tri_ad
AFTER DELETE ON job_listings
BEGIN
    DELETE FROM job_listings_trigram WHERE rowid = OLD.rowid;
END
"""


def upgrade() -> None:
    # Add columns directly without recreating job_listings so FTS5/trigram triggers stay intact
    op.add_column('job_listings', sa.Column('canonical_url', sa.String(length=1024), nullable=True))
    op.add_column('job_listings', sa.Column('canonical_job_id', sa.String(length=64), nullable=True))
    op.add_column('job_listings', sa.Column('dedup_fingerprint', sa.String(length=64), nullable=True))
    op.add_column('job_listings', sa.Column('source_provenance', sa.JSON(), server_default=sa.text("'[]'"), nullable=False))
    op.create_index(op.f('ix_job_listings_canonical_url'), 'job_listings', ['canonical_url'], unique=False)
    op.create_index(op.f('ix_job_listings_canonical_job_id'), 'job_listings', ['canonical_job_id'], unique=False)
    op.create_index(op.f('ix_job_listings_dedup_fingerprint'), 'job_listings', ['dedup_fingerprint'], unique=False)

    op.add_column('job_sync_logs', sa.Column('duplicates_detected', sa.Integer(), server_default=sa.text('0'), nullable=False))
    op.add_column('job_sync_logs', sa.Column('rate_limit_responses', sa.Integer(), server_default=sa.text('0'), nullable=False))
    op.add_column('job_sync_logs', sa.Column('error_count', sa.Integer(), server_default=sa.text('0'), nullable=False))


def downgrade() -> None:
    with op.batch_alter_table('job_sync_logs', schema=None) as batch_op:
        batch_op.drop_column('error_count')
        batch_op.drop_column('rate_limit_responses')
        batch_op.drop_column('duplicates_detected')

    with op.batch_alter_table('job_listings', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_job_listings_dedup_fingerprint'))
        batch_op.drop_index(batch_op.f('ix_job_listings_canonical_job_id'))
        batch_op.drop_index(batch_op.f('ix_job_listings_canonical_url'))
        batch_op.drop_column('source_provenance')
        batch_op.drop_column('dedup_fingerprint')
        batch_op.drop_column('canonical_job_id')
        batch_op.drop_column('canonical_url')

    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        for stmt in (_FTS_AI_SQL, _FTS_AU_SQL, _FTS_AD_SQL, _TRI_AI_SQL, _TRI_AU_SQL, _TRI_AD_SQL):
            op.execute(sa.text(stmt))
        # batch_alter_table recreates `job_listings` and compacts rowids; re-sync FTS5 + trigram
        op.execute(sa.text("DELETE FROM job_listings_fts"))
        op.execute(sa.text(
            "INSERT INTO job_listings_fts("
            "rowid, job_id, job_title, company_name, required_skills, preferred_skills, "
            "location, employment_type, experience_level, industry, job_function, description"
            ") SELECT rowid, id, coalesce(job_title, ''), coalesce(company_name, ''), "
            "replace(replace(replace(replace(coalesce(required_skills, '') || ' ' || coalesce(normalized_skills, ''), '[', ' '), ']', ' '), '\"', ' '), ',', ' '), "
            "replace(replace(replace(replace(coalesce(preferred_skills, ''), '[', ' '), ']', ' '), '\"', ' '), ',', ' '), "
            "trim(coalesce(location, '') || ' ' || coalesce(city, '') || ' ' || coalesce(state, '') || ' ' || coalesce(country, '')), "
            "replace(coalesce(employment_type, ''), '_', ' '), "
            "replace(coalesce(experience_level, ''), '_', ' '), "
            "trim(coalesce(department, '') || ' ' || replace(replace(replace(replace(coalesce(industries, ''), '[', ' '), ']', ' '), '\"', ' '), ',', ' ')), "
            "trim(coalesce(department, '') || ' ' || replace(replace(replace(replace(coalesce(functions, ''), '[', ' '), ']', ' '), '\"', ' '), ',', ' ')), "
            "coalesce(description, '') FROM job_listings WHERE is_active = 1"
        ))
        op.execute(sa.text("DELETE FROM job_listings_trigram"))
        op.execute(sa.text(
            "INSERT INTO job_listings_trigram(rowid, job_id, job_title, company_name, skills_text) "
            "SELECT rowid, id, coalesce(job_title, ''), coalesce(company_name, ''), "
            "replace(replace(replace(replace(coalesce(required_skills, '') || ' ' || coalesce(normalized_skills, ''), '[', ' '), ']', ' '), '\"', ' '), ',', ' ') "
            "FROM job_listings WHERE is_active = 1"
        ))
        op.execute(sa.text("INSERT INTO job_listings_fts(job_listings_fts) VALUES('optimize')"))
        op.execute(sa.text("INSERT INTO job_listings_trigram(job_listings_trigram) VALUES('optimize')"))
