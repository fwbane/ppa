"""Initial persistence schema.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-05-25 07:40:00
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "0001_initial_schema"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "practice_sessions",
        sa.Column("id", sa.String(length=36), primary_key=True, nullable=False),
        sa.Column("performed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("duration_ms", sa.Float(), nullable=False),
        sa.Column("audio_url", sa.String(length=1024), nullable=True),
    )
    op.create_table(
        "reference_pieces",
        sa.Column("id", sa.String(length=36), primary_key=True, nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("composer", sa.String(length=255), nullable=False),
        sa.Column("filename", sa.String(length=255), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "reference_notes",
        sa.Column("id", sa.String(length=36), primary_key=True, nullable=False),
        sa.Column("reference_id", sa.String(length=36), nullable=False),
        sa.Column("note_index", sa.Integer(), nullable=False),
        sa.Column("pitch", sa.Integer(), nullable=False),
        sa.Column("onset", sa.Float(), nullable=False),
        sa.Column("duration", sa.Float(), nullable=False),
        sa.Column("velocity", sa.Integer(), nullable=False),
        sa.Column("cluster_id", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(["reference_id"], ["reference_pieces.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("reference_id", "note_index", name="uq_reference_notes_reference_note_index"),
    )
    op.create_table(
        "segments",
        sa.Column("id", sa.String(length=36), primary_key=True, nullable=False),
        sa.Column("practice_id", sa.String(length=36), nullable=False),
        sa.Column("reference_id", sa.String(length=36), nullable=False),
        sa.Column("start_time", sa.Float(), nullable=False),
        sa.Column("end_time", sa.Float(), nullable=False),
        sa.Column("confidence_score", sa.Float(), nullable=True),
        sa.ForeignKeyConstraint(["practice_id"], ["practice_sessions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["reference_id"], ["reference_pieces.id"], ondelete="RESTRICT"),
    )
    op.create_table(
        "performance_notes",
        sa.Column("id", sa.String(length=36), primary_key=True, nullable=False),
        sa.Column("segment_id", sa.String(length=36), nullable=False),
        sa.Column("pitch", sa.Integer(), nullable=False),
        sa.Column("onset", sa.Float(), nullable=False),
        sa.Column("duration", sa.Float(), nullable=False),
        sa.Column("velocity", sa.Integer(), nullable=False),
        sa.Column("mapped_ref_note_index", sa.Integer(), nullable=True),
        sa.Column("expected_start_time", sa.Float(), nullable=True),
        sa.Column("cluster_id", sa.Integer(), nullable=True),
        sa.Column("signed_timing_error", sa.Float(), nullable=True),
        sa.Column("pitch_mismatch_error", sa.Float(), nullable=True),
        sa.Column("duration_error", sa.Float(), nullable=True),
        sa.Column("dynamic_jerkiness", sa.Float(), nullable=True),
        sa.Column("tempo_evenness", sa.Float(), nullable=True),
        sa.Column("error_cost", sa.Float(), nullable=True),
        sa.ForeignKeyConstraint(["segment_id"], ["segments.id"], ondelete="CASCADE"),
    )
    op.create_index(
        "ix_performance_notes_segment_onset",
        "performance_notes",
        ["segment_id", "onset"],
    )
    op.create_index(
        "ix_performance_notes_segment_id",
        "performance_notes",
        ["segment_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_performance_notes_segment_id", table_name="performance_notes")
    op.drop_index("ix_performance_notes_segment_onset", table_name="performance_notes")
    op.drop_table("performance_notes")
    op.drop_table("segments")
    op.drop_table("reference_notes")
    op.drop_table("reference_pieces")
    op.drop_table("practice_sessions")
