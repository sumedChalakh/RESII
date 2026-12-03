"""add_business_data_tables_and_align_schema

Revision ID: 3808f90d8109
Revises: 87ebdf484586
Create Date: 2026-12-03 14:40:13.640764

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '3808f90d8109'
down_revision: Union[str, None] = '87ebdf484586'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    # 1. Align pre-existing schema drift (e.g. SQLite databases created prior to baseline Alembic tracking)
    if 'managed_files' in existing_tables:
        mf_cols = {c['name']: c for c in inspector.get_columns('managed_files')}
        if mf_cols.get('is_immutable', {}).get('nullable', True):
            op.execute(sa.text("UPDATE managed_files SET is_immutable = 0 WHERE is_immutable IS NULL"))
            with op.batch_alter_table('managed_files', schema=None) as batch_op:
                batch_op.alter_column(
                    'is_immutable',
                    existing_type=sa.Boolean(),
                    nullable=False,
                    existing_server_default=sa.text('0'),
                )

    if 'resumes' in existing_tables:
        res_cols = {c['name']: c for c in inspector.get_columns('resumes')}
        if res_cols.get('original_page_count', {}).get('nullable', True):
            op.execute(sa.text("UPDATE resumes SET original_page_count = 1 WHERE original_page_count IS NULL"))
            with op.batch_alter_table('resumes', schema=None) as batch_op:
                batch_op.alter_column(
                    'original_page_count',
                    existing_type=sa.Integer(),
                    nullable=False,
                    existing_server_default=sa.text('1'),
                )

    if 'sessions' in existing_tables:
        sess_indexes = {idx['name'] for idx in inspector.get_indexes('sessions')}
        if 'ix_sessions_revoked_last_active' not in sess_indexes:
            with op.batch_alter_table('sessions', schema=None) as batch_op:
                batch_op.create_index('ix_sessions_revoked_last_active', ['revoked', 'last_active'], unique=False)

    # 2. Create DB-backed business data tables (idempotent if pre-created by metadata)
    if 'badge_definitions' not in existing_tables:
        op.create_table('badge_definitions',
        sa.Column('id', sa.String(length=64), nullable=False),
        sa.Column('name', sa.String(length=128), nullable=False),
        sa.Column('description', sa.Text(), nullable=False),
        sa.Column('icon', sa.String(length=64), nullable=False),
        sa.Column('criteria_metric', sa.String(length=64), nullable=False),
        sa.Column('criteria_threshold', sa.Integer(), nullable=False),
        sa.Column('sort_order', sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint('id')
        )
    if 'plans' not in existing_tables:
        op.create_table('plans',
        sa.Column('id', sa.String(length=32), nullable=False),
        sa.Column('name', sa.String(length=64), nullable=False),
        sa.Column('description', sa.Text(), nullable=False),
        sa.Column('stripe_price_env_key', sa.String(length=64), nullable=True),
        sa.Column('features', sa.JSON(), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False),
        sa.Column('sort_order', sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint('id')
        )
    if 'season_rules' not in existing_tables:
        op.create_table('season_rules',
        sa.Column('id', sa.String(length=32), nullable=False),
        sa.Column('season_number', sa.Integer(), nullable=False),
        sa.Column('title', sa.String(length=128), nullable=False),
        sa.Column('xp_per_application', sa.Integer(), nullable=False),
        sa.Column('xp_per_interview', sa.Integer(), nullable=False),
        sa.Column('xp_per_offer', sa.Integer(), nullable=False),
        sa.Column('xp_per_tailored_resume', sa.Integer(), nullable=False),
        sa.Column('xp_per_resume', sa.Integer(), nullable=False),
        sa.Column('level_xp_divisor', sa.Integer(), nullable=False),
        sa.Column('tier_names', sa.JSON(), nullable=False),
        sa.Column('max_streak_days', sa.Integer(), nullable=False),
        sa.Column('default_target_applications', sa.Integer(), nullable=False),
        sa.Column('default_target_tailored_resumes', sa.Integer(), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint('id')
        )
    if 'seed_versions' not in existing_tables:
        op.create_table('seed_versions',
        sa.Column('seed_name', sa.String(length=64), nullable=False),
        sa.Column('version', sa.String(length=32), nullable=False),
        sa.Column('applied_at', sa.String(length=64), nullable=False),
        sa.PrimaryKeyConstraint('seed_name')
        )
    if 'template_catalog' not in existing_tables:
        op.create_table('template_catalog',
        sa.Column('id', sa.String(length=64), nullable=False),
        sa.Column('name', sa.String(length=128), nullable=False),
        sa.Column('description', sa.Text(), nullable=False),
        sa.Column('category', sa.String(length=64), nullable=False),
        sa.Column('thumbnail', sa.String(length=255), nullable=False),
        sa.Column('accent_color', sa.String(length=16), nullable=False),
        sa.Column('font_family', sa.String(length=128), nullable=False),
        sa.Column('page_budget_margin_mm', sa.Integer(), nullable=False),
        sa.Column('is_ats_grade_a', sa.Boolean(), nullable=False),
        sa.Column('pdf_accent_rgb', sa.JSON(), nullable=False),
        sa.Column('pdf_font_reg', sa.String(length=32), nullable=False),
        sa.Column('pdf_font_bold', sa.String(length=32), nullable=False),
        sa.Column('pdf_font_italic', sa.String(length=32), nullable=False),
        sa.Column('pdf_margin_mm', sa.Float(), nullable=False),
        sa.Column('docx_accent_rgb', sa.JSON(), nullable=False),
        sa.Column('docx_margin_mm', sa.Integer(), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False),
        sa.Column('sort_order', sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint('id')
        )
    if 'plan_quotas' not in existing_tables:
        op.create_table('plan_quotas',
        sa.Column('id', sa.String(length=64), nullable=False),
        sa.Column('plan_id', sa.String(length=32), nullable=False),
        sa.Column('quota_key', sa.String(length=64), nullable=False),
        sa.Column('int_value', sa.Integer(), nullable=True),
        sa.Column('is_unlimited', sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(['plan_id'], ['plans.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('plan_id', 'quota_key', name='uq_plan_quota_key')
        )
        with op.batch_alter_table('plan_quotas', schema=None) as batch_op:
            batch_op.create_index(batch_op.f('ix_plan_quotas_plan_id'), ['plan_id'], unique=False)


def downgrade() -> None:
    # ### commands auto generated by Alembic - please adjust! ###
    with op.batch_alter_table('plan_quotas', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_plan_quotas_plan_id'))

    op.drop_table('plan_quotas')
    op.drop_table('template_catalog')
    op.drop_table('seed_versions')
    op.drop_table('season_rules')
    op.drop_table('plans')
    op.drop_table('badge_definitions')
    # ### end Alembic commands ###
