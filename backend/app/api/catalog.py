from typing import TYPE_CHECKING

from fastapi import APIRouter, HTTPException
from sqlalchemy import select

from app.api.common import DB, Actor, Admin, get
from app.api.schemas import (
    DeletionView,
    GymInput,
    GymView,
    NameInput,
    SectionView,
    TeamInput,
    TeamView,
    TeamWarningInput,
)
from app.persistence.models import Gymnasium, Position, Section, Team

if TYPE_CHECKING:
    from app.services.catalog import Plan

router = APIRouter(tags=["Catalogue"])


def deletion_view(value: "Plan") -> DeletionView:
    return DeletionView(
        teams=[team.name for team in value.teams],
        events=len(value.removed),
        matches=sum(1 for event in value.removed if event.ffvb_match_id),
        sources=len(value.sources),
        detached=len(value.detached),
        assignments=value.assignments,
        requests=value.requests,
    )


@router.get("/sections", response_model=list[SectionView])
def sections(db: DB, actor: Actor) -> list[Section]:
    return list(db.scalars(select(Section).order_by(Section.name)))


@router.post("/sections", response_model=SectionView, status_code=201)
def create_section(body: NameInput, db: DB, actor: Admin) -> Section:
    value = Section(**body.model_dump())
    db.add(value)
    db.flush()
    return value


@router.put("/sections/{identifier}", response_model=SectionView)
def update_section(identifier: str, body: NameInput, db: DB, actor: Admin) -> Section:
    value = get(db, Section, identifier)
    value.name = body.name
    return value


@router.get("/sections/{identifier}/deletion", response_model=DeletionView)
def section_deletion(identifier: str, db: DB, actor: Admin) -> DeletionView:
    """Ce que supprimerait la suppression de la section, à confirmer."""
    from app.services.catalog import plan

    return deletion_view(plan(db, section=get(db, Section, identifier)))


@router.delete("/sections/{identifier}", status_code=204)
def delete_section(identifier: str, db: DB, actor: Admin) -> None:
    """Supprime la section, ses équipes et tout ce qui en dépend (app.services.catalog)."""
    from app.services.catalog import remove

    remove(db, actor, section=get(db, Section, identifier))


@router.get("/teams", response_model=list[TeamView])
def teams(db: DB, actor: Actor) -> list[Team]:
    return list(db.scalars(select(Team).order_by(Team.name)))


@router.post("/teams", response_model=TeamView, status_code=201)
def create_team(body: TeamInput, db: DB, actor: Admin) -> Team:
    from app.services.events import check_referents

    get(db, Section, body.section_id)
    check_referents(db, body.referent_ids)
    value = Team(**body.model_dump())
    db.add(value)
    db.flush()
    return value


@router.put("/teams/{identifier}", response_model=TeamView)
def update_team(identifier: str, body: TeamInput, db: DB, actor: Admin) -> Team:
    from app.services.events import check_referents, lock_planning, reassign_team_events

    get(db, Section, body.section_id)
    lock_planning(db)
    value = get(db, Team, identifier)
    previous = list(value.referent_ids)
    check_referents(db, body.referent_ids, previous)
    for key, item in body.model_dump().items():
        setattr(value, key, item)
    if body.referent_ids and body.referent_ids != previous:
        reassign_team_events(db, value, previous, actor)
    return value


@router.get("/teams/{identifier}/deletion", response_model=DeletionView)
def team_deletion(identifier: str, db: DB, actor: Admin) -> DeletionView:
    """Ce que supprimerait la suppression de l’équipe, à confirmer."""
    from app.services.catalog import plan

    return deletion_view(plan(db, team=get(db, Team, identifier)))


@router.delete("/teams/{identifier}", status_code=204)
def delete_team(identifier: str, db: DB, actor: Admin) -> None:
    """Supprime l’équipe et tout ce qui en dépend (app.services.catalog)."""
    from app.services.catalog import remove

    remove(db, actor, team=get(db, Team, identifier))


@router.put("/teams/{identifier}/ffvb-warning", response_model=TeamView)
def team_warning(identifier: str, body: TeamWarningInput, db: DB, actor: Admin) -> Team:
    value = get(db, Team, identifier)
    value.ffvb_source_warning_ignored = body.ignored
    return value


@router.get("/gymnasiums", response_model=list[GymView])
def gyms(db: DB, actor: Actor) -> list[Gymnasium]:
    return list(db.scalars(select(Gymnasium).order_by(Gymnasium.name)))


@router.post("/gymnasiums", response_model=GymView, status_code=201)
def create_gym(body: GymInput, db: DB, actor: Admin) -> Gymnasium:
    from app.services.ffvb import remap_venues

    value = Gymnasium(**body.model_dump())
    db.add(value)
    db.flush()
    # Un nouveau gymnase peut porter le nom d’un lieu FFVB de matchs à domicile.
    remap_venues(db)
    return value


@router.put("/gymnasiums/{identifier}", response_model=GymView)
def update_gym(identifier: str, body: GymInput, db: DB, actor: Admin) -> Gymnasium:
    from app.services.events import alert_capacity, follow_capacity, lock_gyms

    lock_gyms(db, [identifier])
    value = get(db, Gymnasium, identifier)
    renamed = value.name != body.name
    value.name, value.capacity = body.name, body.capacity
    follow_capacity(db, value)
    db.flush()
    if renamed:
        from app.services.ffvb import remap_venues

        # Le rattachement automatique des matchs à domicile dépend du nom du gymnase.
        remap_venues(db)
    alert_capacity(db, identifier, actor)
    return value


@router.delete("/gymnasiums/{identifier}", status_code=204)
def delete_gym(identifier: str, db: DB, actor: Admin) -> None:
    db.delete(get(db, Gymnasium, identifier))


@router.get("/positions", response_model=list[SectionView])
def positions(db: DB, actor: Actor) -> list[Position]:
    return list(db.scalars(select(Position).order_by(Position.name)))


@router.post("/positions", response_model=SectionView, status_code=201)
def create_position(body: NameInput, db: DB, actor: Admin) -> Position:
    value = Position(**body.model_dump())
    db.add(value)
    db.flush()
    return value


@router.put("/positions/{identifier}", response_model=SectionView)
def update_position(identifier: str, body: NameInput, db: DB, actor: Admin) -> Position:
    value = get(db, Position, identifier)
    value.name = body.name
    return value


@router.delete("/positions/{identifier}", status_code=204)
def delete_position(identifier: str, db: DB, actor: Admin) -> None:
    """Supprime un poste ; les joueurs qui l’occupaient n’ont plus de poste."""
    from app.persistence.models import Event
    from app.services.events import lock_planning

    lock_planning(db)
    if any(
        identifier in quota["position_ids"]
        for e in db.scalars(select(Event))
        for quota in e.registration_quotas
    ):
        raise HTTPException(409, "Poste utilisé par des places réservées d’événements")
    db.delete(get(db, Position, identifier))
