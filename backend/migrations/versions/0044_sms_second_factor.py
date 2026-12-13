"""Vérification en deux étapes par SMS, obligatoire pour tous les comptes.

Les sessions ouvertes sont fermées : chacun se reconnecte et, s’il n’a pas encore de numéro
vérifié, en ajoute un avant d’accéder à l’application.
"""

import sqlalchemy as sa
from alembic import op

revision = "0044_sms_second_factor"
down_revision = "0043_cancel_notified"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("phone", sa.String(20), nullable=True))
    op.execute("DELETE FROM sessions")
    op.add_column(
        "sessions",
        sa.Column("verified", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_table(
        "sms_challenges",
        sa.Column(
            "session_hash",
            sa.String(64),
            sa.ForeignKey("sessions.hash", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("phone", sa.String(20), nullable=False),
        sa.Column("code_hash", sa.String(64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("sends", sa.Integer(), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("sms_challenges")
    op.drop_column("sessions", "verified")
    op.drop_column("users", "phone")
