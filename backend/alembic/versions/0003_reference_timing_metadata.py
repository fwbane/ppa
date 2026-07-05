"""Add optional reference timing metadata.

Revision ID: 0003_reference_timing_metadata
Revises: 0002_reference_seed_signature
Create Date: 2026-05-31 14:00:00
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "0003_reference_timing_metadata"
down_revision = "0002_reference_seed_signature"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("reference_pieces", sa.Column("timing_metadata", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("reference_pieces", "timing_metadata")
