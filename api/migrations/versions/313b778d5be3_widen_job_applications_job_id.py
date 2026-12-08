"""widen_job_applications_job_id

Revision ID: 313b778d5be3
Revises: 31cd2d08a62a
Create Date: 2026-12-09 01:28:02.080567

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '313b778d5be3'
down_revision: Union[str, None] = '31cd2d08a62a'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('cover_letters', schema=None) as batch_op:
        batch_op.alter_column(
            'job_id',
            existing_type=sa.VARCHAR(length=64),
            type_=sa.String(length=512),
            existing_nullable=True,
        )
    with op.batch_alter_table('job_applications', schema=None) as batch_op:
        batch_op.alter_column(
            'job_id',
            existing_type=sa.VARCHAR(length=64),
            type_=sa.String(length=512),
            existing_nullable=True,
        )
    with op.batch_alter_table('tailored_resumes', schema=None) as batch_op:
        batch_op.alter_column(
            'job_id',
            existing_type=sa.VARCHAR(length=64),
            type_=sa.String(length=512),
            existing_nullable=True,
        )


def downgrade() -> None:
    with op.batch_alter_table('tailored_resumes', schema=None) as batch_op:
        batch_op.alter_column(
            'job_id',
            existing_type=sa.String(length=512),
            type_=sa.VARCHAR(length=64),
            existing_nullable=True,
        )
    with op.batch_alter_table('job_applications', schema=None) as batch_op:
        batch_op.alter_column(
            'job_id',
            existing_type=sa.String(length=512),
            type_=sa.VARCHAR(length=64),
            existing_nullable=True,
        )
    with op.batch_alter_table('cover_letters', schema=None) as batch_op:
        batch_op.alter_column(
            'job_id',
            existing_type=sa.String(length=512),
            type_=sa.VARCHAR(length=64),
            existing_nullable=True,
        )
