"""Indisponibilités groupées sur plusieurs gymnases, et « tout le gymnase ».

Chaque indisponibilité existante forme son propre groupe et garde son nombre de terrains.
"""

import sqlalchemy as sa
from alembic import op

revision = "0046_availability_block_groups"
down_revision = "0045_several_ffvb_sources"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("availability_blocks", sa.Column("group_id", sa.String(36), nullable=True))
    op.execute("UPDATE availability_blocks SET group_id = id")
    op.alter_column("availability_blocks", "group_id", nullable=False)
    op.create_index(
        op.f("ix_availability_blocks_group_id"), "availability_blocks", ["group_id"], unique=False
    )
    op.add_column(
        "availability_blocks",
        sa.Column("whole_gym", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("availability_blocks", "whole_gym")
    op.drop_index(op.f("ix_availability_blocks_group_id"), table_name="availability_blocks")
    op.drop_column("availability_blocks", "group_id")
