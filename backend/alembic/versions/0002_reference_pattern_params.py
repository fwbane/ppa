"""Add pattern_family/pattern_params to reference_pieces for materialized drills.

Revision ID: 0002_reference_pattern_params
Revises: 0001_initial_schema
Create Date: 2026-08-12 19:00:45.011821
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0002_reference_pattern_params'
down_revision: Union[str, None] = '0001_initial_schema'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('reference_pieces', sa.Column('pattern_family', sa.String(length=64), nullable=True))
    op.add_column('reference_pieces', sa.Column('pattern_params', sa.JSON(), nullable=True))
    op.create_index('ix_reference_pieces_pattern_family', 'reference_pieces', ['pattern_family'], unique=False)


def downgrade() -> None:
    op.drop_index('ix_reference_pieces_pattern_family', table_name='reference_pieces')
    op.drop_column('reference_pieces', 'pattern_params')
    op.drop_column('reference_pieces', 'pattern_family')
