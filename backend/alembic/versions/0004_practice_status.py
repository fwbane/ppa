"""Add practice_sessions.status and error_message for background analysis.

Revision ID: 0004_practice_status
Revises: 0003_practice_file_sha256
Create Date: 2026-11-11 15:00:00.000000
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0004_practice_status'
down_revision: Union[str, None] = '0003_practice_file_sha256'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('practice_sessions') as batch_op:
        batch_op.add_column(
            sa.Column('status', sa.String(length=16), nullable=False, server_default='ready')
        )
        batch_op.add_column(sa.Column('error_message', sa.String(length=1024), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('practice_sessions') as batch_op:
        batch_op.drop_column('error_message')
        batch_op.drop_column('status')
