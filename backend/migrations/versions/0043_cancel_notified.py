"""Équipe prévenue de l’annulation d’un événement : une alerte par annulation."""

import sqlalchemy as sa
from alembic import op

revision = "0043_cancel_notified"
down_revision = "0042_admin_email_topics"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "events",
        sa.Column("cancel_notified", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    # Annulations déjà proches ou passées : pas d’envoi en masse au déploiement. Les plus
    # lointaines seront annoncées deux semaines avant leur date.
    op.execute(
        "UPDATE events SET cancel_notified = true"
        " WHERE cancelled AND starts_at <= now() + interval '14 days'"
    )


def downgrade() -> None:
    op.drop_column("events", "cancel_notified")
