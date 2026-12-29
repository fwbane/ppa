"""Add the staff of reference notes and signed deviations of played notes.

Revision ID: 0006_hand_and_deviation_fields
Revises: 0005_score_references
Create Date: 2026-12-29 10:00:00.000000
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0006_hand_and_deviation_fields'
down_revision: Union[str, None] = '0005_score_references'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table('reference_notes') as batch_op:
        batch_op.add_column(sa.Column('staff', sa.Integer(), nullable=True))
    with op.batch_alter_table('performance_notes') as batch_op:
        batch_op.add_column(sa.Column('velocity_deviation', sa.Float(), nullable=True))
        batch_op.add_column(sa.Column('chord_offset', sa.Float(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('performance_notes') as batch_op:
        batch_op.drop_column('chord_offset')
        batch_op.drop_column('velocity_deviation')
    with op.batch_alter_table('reference_notes') as batch_op:
        batch_op.drop_column('staff')
