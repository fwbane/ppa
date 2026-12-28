"""Add score fields to reference_notes and ornament link to performance_notes.

Revision ID: 0005_score_references
Revises: 0004_practice_status
Create Date: 2026-12-28 15:00:00.000000
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0005_score_references'
down_revision: Union[str, None] = '0004_practice_status'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('reference_notes') as batch_op:
        batch_op.add_column(sa.Column('onset_beat', sa.Float(), nullable=True))
        batch_op.add_column(sa.Column('duration_beat', sa.Float(), nullable=True))
        batch_op.add_column(sa.Column('voice', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('ornament', sa.String(length=32), nullable=True))
        batch_op.add_column(sa.Column('arpeggiated', sa.Boolean(), nullable=True))
    with op.batch_alter_table('performance_notes') as batch_op:
        batch_op.add_column(sa.Column('ornament_ref_note_index', sa.Integer(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('performance_notes') as batch_op:
        batch_op.drop_column('ornament_ref_note_index')
    with op.batch_alter_table('reference_notes') as batch_op:
        batch_op.drop_column('arpeggiated')
        batch_op.drop_column('ornament')
        batch_op.drop_column('voice')
        batch_op.drop_column('duration_beat')
        batch_op.drop_column('onset_beat')
