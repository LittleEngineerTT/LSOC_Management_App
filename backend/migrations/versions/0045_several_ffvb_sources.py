"""Plusieurs sources FFVB par équipe et par saison : une par compétition (poule).

L’unicité passe de (équipe, saison) à (équipe, saison, entité, poule). Les sources existantes la
respectent déjà.
"""

from alembic import op

revision = "0045_several_ffvb_sources"
down_revision = "0044_sms_second_factor"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("ffvb_sources_team_id_season_key", "ffvb_sources", type_="unique")
    op.create_unique_constraint(
        "ffvb_sources_team_pool_key", "ffvb_sources", ["team_id", "season", "entity", "pool"]
    )


def downgrade() -> None:
    # Échoue si une équipe a plusieurs sources la même saison : en supprimer avant.
    op.drop_constraint("ffvb_sources_team_pool_key", "ffvb_sources", type_="unique")
    op.create_unique_constraint(
        "ffvb_sources_team_id_season_key", "ffvb_sources", ["team_id", "season"]
    )
