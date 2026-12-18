"""Dépassement de capacité forcé : l’événement passe en conflit jusqu’à ce qu’il soit ignoré.

Les dépassements forcés avant cette version ne sont pas repérés : ils restent listés dans
l’onglet Conflits de l’administration, sans statut « Conflit » dans le planning.
"""

import sqlalchemy as sa
from alembic import op

revision = "0047_overbooked_events"
down_revision = "0046_availability_block_groups"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "events",
        sa.Column("overbooked", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("events", "overbooked")
