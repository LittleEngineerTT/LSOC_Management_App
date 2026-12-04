"""Suppression d’une section ou d’une équipe avec tout ce qui en dépend.

Une section emporte ses équipes. Sont supprimés : les sources FFVB de ces équipes et leurs
matchs, les événements qu’elles seules organisent (ou que ces seules sections concernent, sans
équipe organisatrice), les rattachements de membres et les demandes de coach des équipes. Un
événement partagé avec une autre équipe ou section est conservé, sans elles ; les ouvertures
aux inscriptions et places réservées qui les visent sont retirées, avec les inscriptions
faites sur ces places.
"""

from dataclasses import dataclass, field

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.persistence.models import (
    Assignment,
    CoachEventRequest,
    ContactRequest,
    Event,
    FFVBMatchState,
    FFVBSource,
    Registration,
    Section,
    Team,
    User,
)
from app.services.events import delete_event, lock_planning, revision, snapshot


@dataclass
class Plan:
    sections: list[Section]
    teams: list[Team]
    sources: list[FFVBSource]
    # Événements supprimés, matchs FFVB des sources compris.
    removed: list[Event] = field(default_factory=list)
    # Événements conservés dont on retire les sections ou équipes supprimées.
    detached: list[Event] = field(default_factory=list)
    assignments: int = 0
    requests: int = 0


def owned(event: Event, sections: set[str], teams: set[str]) -> bool:
    """L’événement n’appartient qu’aux sections ou équipes supprimées."""
    if event.team_ids:
        return set(event.team_ids) <= teams
    return bool(event.section_ids) and set(event.section_ids) <= sections


def mentions(event: Event, sections: set[str], teams: set[str]) -> bool:
    return bool(
        sections & set(event.section_ids)
        or teams & set(event.team_ids)
        or sections & set(event.registration_section_ids)
        or teams & set(event.registration_team_ids)
        or any(quota.get("section_id") in sections for quota in event.registration_quotas)
    )


def plan(db: Session, section: Section | None = None, team: Team | None = None) -> Plan:
    """Ce que supprime la suppression d’une section (avec ses équipes) ou d’une équipe."""
    sections = [section] if section else []
    teams = [team] if team else []
    if section:
        teams = list(
            db.scalars(select(Team).where(Team.section_id == section.id).order_by(Team.name))
        )
    section_ids = {item.id for item in sections}
    team_ids = {item.id for item in teams}
    sources = list(db.scalars(select(FFVBSource).where(FFVBSource.team_id.in_(team_ids))))
    matches = set(
        db.scalars(
            select(FFVBMatchState.id).where(
                FFVBMatchState.source_id.in_([source.id for source in sources])
            )
        )
    )
    result = Plan(sections, teams, sources)
    for event in db.scalars(select(Event).order_by(Event.starts_at, Event.id)):
        # Un match FFVB part avec sa source ; celui d’une autre source reste importé.
        if event.ffvb_match_id in matches or (
            event.ffvb_match_id is None and owned(event, section_ids, team_ids)
        ):
            result.removed.append(event)
        elif mentions(event, section_ids, team_ids):
            result.detached.append(event)
    result.assignments = len(
        db.scalars(select(Assignment.id).where(Assignment.team_id.in_(team_ids))).all()
    )
    result.requests = len(
        db.scalars(
            select(CoachEventRequest.id).where(CoachEventRequest.team_id.in_(team_ids))
        ).all()
    )
    return result


def detach(db: Session, event: Event, sections: set[str], teams: set[str]) -> None:
    event.section_ids = [value for value in event.section_ids if value not in sections]
    event.team_ids = [value for value in event.team_ids if value not in teams]
    event.registration_section_ids = [
        value for value in event.registration_section_ids if value not in sections
    ]
    event.registration_team_ids = [
        value for value in event.registration_team_ids if value not in teams
    ]
    dropped = [
        quota["id"] for quota in event.registration_quotas if quota.get("section_id") in sections
    ]
    event.registration_quotas = [
        quota for quota in event.registration_quotas if quota["id"] not in dropped
    ]
    if dropped:
        db.execute(
            delete(Registration).where(
                Registration.event_id == event.id, Registration.quota_id.in_(dropped)
            )
        )


def remove(
    db: Session, actor: User, section: Section | None = None, team: Team | None = None
) -> None:
    """Supprime la section ou l’équipe et tout ce qui en dépend (voir le module)."""
    from app.services.ffvb import delete_source

    lock_planning(db)
    target = plan(db, section, team)
    section_ids = {item.id for item in target.sections}
    team_ids = {item.id for item in target.teams}
    # Les sources emportent leurs matchs, leurs conflits et leurs résultats.
    for source in target.sources:
        delete_source(db, source, actor)
    db.flush()
    # Les matchs des sources sont déjà partis avec elles.
    for event in target.removed:
        if event.ffvb_match_id is None:
            delete_event(db, event, actor)
    db.flush()
    for event in target.detached:
        before = snapshot(event)
        detach(db, event, section_ids, team_ids)
        event.version += 1
        db.flush()
        revision(db, event, actor, before, "update")
    db.execute(delete(CoachEventRequest).where(CoachEventRequest.team_id.in_(team_ids)))
    db.execute(delete(Assignment).where(Assignment.team_id.in_(team_ids)))
    for contact in db.scalars(select(ContactRequest)):
        if team_ids & set(contact.team_ids):
            contact.team_ids = [value for value in contact.team_ids if value not in team_ids]
    for team_item in target.teams:
        db.delete(team_item)
    db.flush()
    for section_item in target.sections:
        db.delete(section_item)
