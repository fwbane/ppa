"""Add practice_sessions.file_sha256 (unique) for duplicate-upload detection.

Revision ID: 0003_practice_file_sha256
Revises: 0002_reference_pattern_params
Create Date: 2026-11-11 12:00:00.000000
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0003_practice_file_sha256'
down_revision: Union[str, None] = '0002_reference_pattern_params'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('practice_sessions') as batch_op:
        batch_op.add_column(sa.Column('file_sha256', sa.String(length=64), nullable=True))
        batch_op.create_index('ix_practice_sessions_file_sha256', ['file_sha256'], unique=True)


def downgrade() -> None:
    with op.batch_alter_table('practice_sessions') as batch_op:
        batch_op.drop_index('ix_practice_sessions_file_sha256')
        batch_op.drop_column('file_sha256')
