"""Add reference seed signature and upload hash.

Revision ID: 0002_reference_seed_signature
Revises: 0001_initial_schema
Create Date: 2026-05-25 10:00:00
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "0002_reference_seed_signature"
down_revision = "0001_initial_schema"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "reference_pieces",
        sa.Column("file_sha256", sa.String(length=64), nullable=False, server_default=""),
    )
    op.add_column(
        "reference_pieces",
        sa.Column("coarse_seed_signature", sa.JSON(), nullable=False, server_default="[]"),
    )
    op.add_column(
        "reference_pieces",
        sa.Column("seed_version", sa.Integer(), nullable=False, server_default="1"),
    )
    op.create_index(
        "uq_reference_pieces_file_sha256",
        "reference_pieces",
        ["file_sha256"],
        unique=True,
    )
    op.create_index("ix_reference_pieces_seed_version", "reference_pieces", ["seed_version"])


def downgrade() -> None:
    op.drop_index("ix_reference_pieces_seed_version", table_name="reference_pieces")
    op.drop_index("uq_reference_pieces_file_sha256", table_name="reference_pieces")
    op.drop_column("reference_pieces", "seed_version")
    op.drop_column("reference_pieces", "coarse_seed_signature")
    op.drop_column("reference_pieces", "file_sha256")
