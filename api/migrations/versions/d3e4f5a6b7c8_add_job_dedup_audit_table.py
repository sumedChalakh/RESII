"""add_job_dedup_audit_table

Revision ID: d3e4f5a6b7c8
Revises: c2d3e4f5a6b7
Create Date: 2026-12-18 20:45:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd3e4f5a6b7c8'
down_revision: Union[str, None] = 'c2d3e4f5a6b7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    if 'job_dedup_audit' not in existing_tables:
        op.create_table(
            'job_dedup_audit',
            sa.Column('id', sa.String(length=64), nullable=False),
            sa.Column('merge_batch_id', sa.String(length=64), nullable=False),
            sa.Column('winner_id', sa.String(length=64), nullable=False),
            sa.Column('loser_id', sa.String(length=64), nullable=False),
            sa.Column('reason', sa.String(length=64), nullable=False),
            sa.Column('confidence', sa.Float(), nullable=False),
            sa.Column('loser_prev_is_active', sa.Boolean(), nullable=False),
            sa.Column('loser_prev_verification_status', sa.String(length=32), nullable=False),
            sa.Column('loser_prev_canonical_job_id', sa.String(length=64), nullable=True),
            sa.Column('loser_prev_updated_at', sa.String(length=64), nullable=False),
            sa.Column('winner_prev_snapshot', sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
            sa.Column('winner_post_snapshot', sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
            sa.Column('status', sa.String(length=32), server_default=sa.text("'applied'"), nullable=False),
            sa.Column('merged_at', sa.String(length=64), nullable=False),
            sa.Column('reverted_at', sa.String(length=64), nullable=True),
            sa.PrimaryKeyConstraint('id'),
        )
        op.create_index(op.f('ix_job_dedup_audit_merge_batch_id'), 'job_dedup_audit', ['merge_batch_id'], unique=False)
        op.create_index(op.f('ix_job_dedup_audit_winner_id'), 'job_dedup_audit', ['winner_id'], unique=False)
        op.create_index(op.f('ix_job_dedup_audit_loser_id'), 'job_dedup_audit', ['loser_id'], unique=False)
        op.create_index(op.f('ix_job_dedup_audit_status'), 'job_dedup_audit', ['status'], unique=False)
        return

    # Reconcile an already-existing compatible `job_dedup_audit` table (e.g., created by metadata.create_all)
    existing_cols = {c['name']: c for c in inspector.get_columns('job_dedup_audit')}
    expected_cols = {
        'id', 'merge_batch_id', 'winner_id', 'loser_id', 'reason', 'confidence',
        'loser_prev_is_active', 'loser_prev_verification_status',
        'loser_prev_canonical_job_id', 'loser_prev_updated_at',
        'winner_prev_snapshot', 'winner_post_snapshot', 'status',
        'merged_at', 'reverted_at',
    }
    missing_cols = expected_cols - set(existing_cols.keys())
    if missing_cols:
        raise RuntimeError(f"Existing job_dedup_audit table is incompatible; missing columns: {sorted(missing_cols)}")

    existing_indexes = {idx['name'] for idx in inspector.get_indexes('job_dedup_audit')}
    for idx_name, col_name in (
        (op.f('ix_job_dedup_audit_merge_batch_id'), 'merge_batch_id'),
        (op.f('ix_job_dedup_audit_winner_id'), 'winner_id'),
        (op.f('ix_job_dedup_audit_loser_id'), 'loser_id'),
        (op.f('ix_job_dedup_audit_status'), 'status'),
    ):
        if idx_name not in existing_indexes:
            op.create_index(idx_name, 'job_dedup_audit', [col_name], unique=False)

    default_specs = (
        ('winner_prev_snapshot', sa.JSON(), "'{}'"),
        ('winner_post_snapshot', sa.JSON(), "'{}'"),
        ('status', sa.String(length=32), "'applied'"),
    )
    missing_defaults = [
        (col_name, col_type, default_expr)
        for col_name, col_type, default_expr in default_specs
        if existing_cols[col_name].get('default') is None
    ]
    if missing_defaults:
        if bind.dialect.name == "sqlite":
            with op.batch_alter_table('job_dedup_audit', schema=None) as batch_op:
                for col_name, col_type, default_expr in missing_defaults:
                    batch_op.alter_column(
                        col_name,
                        existing_type=col_type,
                        existing_nullable=False,
                        server_default=sa.text(default_expr),
                    )
        else:
            for col_name, col_type, default_expr in missing_defaults:
                op.alter_column(
                    'job_dedup_audit',
                    col_name,
                    existing_type=col_type,
                    existing_nullable=False,
                    server_default=sa.text(default_expr),
                )


def downgrade() -> None:
    # Restore any applied dedup merges cleanly before dropping audit history
    bind = op.get_bind()
    try:
        rows = bind.execute(
            sa.text(
                "SELECT loser_id, winner_id, loser_prev_is_active, loser_prev_verification_status, "
                "loser_prev_canonical_job_id, loser_prev_updated_at "
                "FROM job_dedup_audit WHERE status = 'applied'"
            )
        ).fetchall()
        for loser_id, winner_id, prev_active, prev_ver, prev_canon, prev_upd in rows:
            bind.execute(
                sa.text(
                    "UPDATE job_listings SET is_active = :pa, verification_status = :pv, "
                    "canonical_job_id = :pc, updated_at = :pu "
                    "WHERE id = :lid AND verification_status = 'duplicate_merged' AND canonical_job_id = :wid"
                ),
                {
                    "pa": prev_active,
                    "pv": prev_ver,
                    "pc": prev_canon,
                    "pu": prev_upd,
                    "lid": loser_id,
                    "wid": winner_id,
                },
            )
    except Exception:
        pass

    op.drop_index(op.f('ix_job_dedup_audit_status'), table_name='job_dedup_audit')
    op.drop_index(op.f('ix_job_dedup_audit_loser_id'), table_name='job_dedup_audit')
    op.drop_index(op.f('ix_job_dedup_audit_winner_id'), table_name='job_dedup_audit')
    op.drop_index(op.f('ix_job_dedup_audit_merge_batch_id'), table_name='job_dedup_audit')
    op.drop_table('job_dedup_audit')
