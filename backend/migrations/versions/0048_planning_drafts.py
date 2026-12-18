"""Brouillons de planning des administrateurs, fusionnés en une fois dans le vrai planning."""

import sqlalchemy as sa
from alembic import op

revision = "0048_planning_drafts"
down_revision = "0047_overbooked_events"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "drafts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("starts_on", sa.Date(), nullable=False),
        sa.Column("ends_on", sa.Date(), nullable=False),
        sa.Column(
            "created_by",
            sa.String(36),
            sa.ForeignKey("users.id", ondelete="SET NULL", onupdate="CASCADE"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("merged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("merged_by_name", sa.String(80), nullable=True),
        sa.Column("merge_summary", sa.JSON(), nullable=True),
        sa.CheckConstraint("ends_on >= starts_on", name="drafts_period_check"),
    )
    op.create_table(
        "draft_changes",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "draft_id",
            sa.String(36),
            sa.ForeignKey("drafts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("event_id", sa.String(36), nullable=True),
        sa.Column("action", sa.String(10), nullable=False),
        sa.Column("values", sa.JSON(), nullable=False),
        sa.Column("base_version", sa.Integer(), nullable=True),
        sa.Column("series_key", sa.String(36), nullable=True),
        sa.Column("from_series", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("draft_id", "event_id"),
        sa.CheckConstraint(
            "action IN ('create','update','delete')", name="draft_changes_action_check"
        ),
    )
    op.create_index(op.f("ix_draft_changes_draft_id"), "draft_changes", ["draft_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_draft_changes_draft_id"), table_name="draft_changes")
    op.drop_table("draft_changes")
    op.drop_table("drafts")
