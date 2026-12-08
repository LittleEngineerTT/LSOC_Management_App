"""Sujets des e-mails d’administration choisis par chaque administrateur ; nul : tous."""

import sqlalchemy as sa
from alembic import op

revision = "0042_admin_email_topics"
down_revision = "0041_event_conflict"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("admin_email_topics", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "admin_email_topics")
