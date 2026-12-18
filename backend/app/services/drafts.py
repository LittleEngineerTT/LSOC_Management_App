"""Brouillons de planning : modifications d’administrateur gardées à part du vrai planning.

Un brouillon ne copie pas le planning. Il garde, pour chaque événement touché, une seule
modification cumulée (`DraftChange`), appliquée par-dessus le vrai planning à chaque lecture :
le brouillon voit donc aussi ce qui change entre-temps dans le vrai planning. Rien n’est
historisé ni notifié tant que le brouillon n’est pas fusionné. La fusion applique chaque
événement une seule fois, avec les règles du vrai planning, en tout ou rien.
"""

from datetime import date, datetime, timedelta
from typing import Any

from fastapi import HTTPException
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app.api.schemas import EventInput, EventPatch, EventView
from app.core.security import now
from app.domain.capacity import capacity_segments
from app.persistence.models import (
    AvailabilityBlock,
    Draft,
    DraftChange,
    Event,
    EventRevision,
    EventSeries,
    Gymnasium,
    Team,
    User,
    uid,
)
from app.services.events import (
    PARIS,
    change_event,
    check_capacity,
    delete_event,
    lock_gyms,
    lock_planning,
    revision,
    validate_event,
)

DRAFT_PREFIX = "draft-"
SERIES_PREFIX = "draft-series-"
# Champs officiels d’un match FFVB, modifiables seulement après confirmation.
OFFICIAL_FIELDS = {"gymnasium_id", "location", "kickoff_at", "starts_at", "ends_at"}


def draft_id_of(change: DraftChange) -> str:
    """Identifiant, dans le brouillon, d’un événement qui n’existe pas encore."""
    return DRAFT_PREFIX + change.id


def editable(draft: Draft) -> None:
    if draft.merged_at is not None:
        raise HTTPException(409, "Brouillon déjà fusionné : il est en lecture seule")


def changes_of(db: Session, draft: Draft) -> list[DraftChange]:
    return list(
        db.scalars(
            select(DraftChange)
            .where(DraftChange.draft_id == draft.id)
            .order_by(DraftChange.created_at, DraftChange.id)
        )
    )


def paris_day(value: datetime | str) -> date:
    moment = datetime.fromisoformat(value) if isinstance(value, str) else value
    return moment.astimezone(PARIS).date()


def in_period(draft: Draft, value: datetime | str) -> bool:
    return draft.starts_on <= paris_day(value) <= draft.ends_on


def team_sections(db: Session) -> dict[str, str]:
    return {team.id: team.section_id for team in db.scalars(select(Team))}


def with_team_sections(view: dict[str, Any], sections: dict[str, str]) -> dict[str, Any]:
    """Comme à l’enregistrement : les sections des équipes organisatrices sont concernées."""
    result = list(view.get("section_ids") or [])
    for team in view.get("team_ids") or []:
        section = sections.get(team)
        if section and section not in result:
            result.append(section)
    view["section_ids"] = result
    return view


def quotas_with_ids(values: dict[str, Any]) -> dict[str, Any]:
    if values.get("registration_quotas"):
        values["registration_quotas"] = [
            quota | {"id": quota.get("id") or uid()} for quota in values["registration_quotas"]
        ]
    return values


def created_view(change: DraftChange, sections: dict[str, str]) -> dict[str, Any]:
    values = change.values
    view: dict[str, Any] = {
        "description": "",
        "section_ids": [],
        "team_ids": [],
        "gymnasium_id": None,
        "location": "",
        "direct_edit": False,
        "registration_section_ids": [],
        "registration_team_ids": [],
        "registration_limit": None,
        "registration_quotas": [],
        **{key: value for key, value in values.items() if key != "cancelled"},
        "id": draft_id_of(change),
        "cancelled": bool(values.get("cancelled")),
        "version": 1,
        "series_id": SERIES_PREFIX + change.series_key if change.series_key else None,
        "exception": False,
        "ffvb_match_id": None,
        "kickoff_at": None,
        "before_minutes": 75,
        "after_minutes": 150,
        "occupancy_unknown": False,
        "match_courts": 3,
        "registration_count": 0,
    }
    return with_team_sections(view, sections)


def updated_view(
    event: Event, values: dict[str, Any], sections: dict[str, str], capacity: dict[str, int]
) -> dict[str, Any]:
    view = EventView.model_validate(event).model_dump(mode="json")
    view.update(values)
    if event.ffvb_match_id:
        # Match FFVB : l’heure de match et les marges fixent la réservation, comme à la fusion.
        if values.keys() & {"kickoff_at", "before_minutes", "after_minutes"} and view["kickoff_at"]:
            kickoff = datetime.fromisoformat(view["kickoff_at"])
            view["starts_at"] = (kickoff - timedelta(minutes=view["before_minutes"])).isoformat()
            view["ends_at"] = (kickoff + timedelta(minutes=view["after_minutes"])).isoformat()
        if values.keys() & {"match_courts", "gymnasium_id"} and view["gymnasium_id"]:
            whole = view["match_courts"] == 0
            view["courts"] = (
                capacity.get(view["gymnasium_id"], 0) if whole else view["match_courts"]
            )
    if view.get("cancelled"):
        view["conflict"], view["overbooked"] = False, False
    return with_team_sections(view, sections)


def draft_events(
    db: Session, draft: Draft, start: datetime | None = None, end: datetime | None = None
) -> list[dict[str, Any]]:
    """Le planning tel que le brouillon le voit : le vrai planning, puis ses modifications."""
    changes = {change.event_id: change for change in changes_of(db, draft) if change.event_id}
    query = select(Event)
    window = []
    if start is not None:
        window.append(Event.ends_at > start)
    if end is not None:
        window.append(Event.starts_at < end)
    # Un événement réel déplacé dans la fenêtre par le brouillon en fait aussi partie.
    if window:
        query = query.where(or_(and_(*window), Event.id.in_(list(changes))))
    sections = team_sections(db)
    capacity = {gym.id: gym.capacity for gym in db.scalars(select(Gymnasium))}
    result = []
    for event in db.scalars(query):
        change = changes.get(event.id)
        if change is not None and change.action == "delete":
            continue
        values = change.values if change is not None else {}
        result.append(updated_view(event, values, sections, capacity))
    for change in changes_of(db, draft):
        if change.action == "create":
            result.append(created_view(change, sections))

    def visible(view: dict[str, Any]) -> bool:
        starts = (
            datetime.fromisoformat(view["starts_at"])
            if isinstance(view["starts_at"], str)
            else view["starts_at"]
        )
        ends = (
            datetime.fromisoformat(view["ends_at"])
            if isinstance(view["ends_at"], str)
            else view["ends_at"]
        )
        return (start is None or ends > start) and (end is None or starts < end)

    result = [view for view in result if visible(view)]
    result.sort(key=lambda view: (str(view["starts_at"]), view["id"]))
    return result


def draft_event(db: Session, draft: Draft, event_id: str) -> dict[str, Any]:
    for view in draft_events_by_id(db, draft, event_id):
        return view
    raise HTTPException(404, "Événement introuvable dans ce brouillon")


def draft_events_by_id(db: Session, draft: Draft, event_id: str) -> list[dict[str, Any]]:
    sections = team_sections(db)
    if event_id.startswith(DRAFT_PREFIX):
        change = db.get(DraftChange, event_id.removeprefix(DRAFT_PREFIX))
        if change is None or change.draft_id != draft.id or change.action != "create":
            return []
        return [created_view(change, sections)]
    event = db.get(Event, event_id)
    if event is None:
        return []
    change = change_for(db, draft, event_id)
    if change is not None and change.action == "delete":
        return []
    capacity = {gym.id: gym.capacity for gym in db.scalars(select(Gymnasium))}
    return [updated_view(event, change.values if change else {}, sections, capacity)]


def change_for(db: Session, draft: Draft, event_id: str) -> DraftChange | None:
    return db.scalar(
        select(DraftChange).where(
            DraftChange.draft_id == draft.id, DraftChange.event_id == event_id
        )
    )


def created_change(db: Session, draft: Draft, event_id: str) -> DraftChange:
    change = db.get(DraftChange, event_id.removeprefix(DRAFT_PREFIX))
    if change is None or change.draft_id != draft.id or change.action != "create":
        raise HTTPException(404, "Événement introuvable dans ce brouillon")
    return change


def require_period(draft: Draft, view: dict[str, Any]) -> None:
    if not in_period(draft, view["starts_at"]):
        day = draft.starts_on.strftime("%d/%m/%Y"), draft.ends_on.strftime("%d/%m/%Y")
        raise HTTPException(422, f"Hors de la période du brouillon (du {day[0]} au {day[1]})")


def add_event(
    db: Session, draft: Draft, body: EventInput, series_key: str | None = None
) -> DraftChange:
    editable(draft)
    values = quotas_with_ids(body.model_dump(mode="json"))
    require_period(draft, values)
    change = DraftChange(draft_id=draft.id, action="create", values=values, series_key=series_key)
    db.add(change)
    db.flush()
    return change


def update_event(
    db: Session,
    draft: Draft,
    event_id: str,
    patch: EventPatch,
    acknowledge_ffvb: bool = False,
    from_series: bool = False,
) -> None:
    """Cumule la modification ; revenir aux valeurs du vrai planning efface le changement."""
    editable(draft)
    values = quotas_with_ids(patch.model_dump(mode="json", exclude_unset=True))
    if event_id.startswith(DRAFT_PREFIX):
        created = created_change(db, draft, event_id)
        merged = created.values | values
        if merged.get("cancelled"):
            raise HTTPException(
                409, "Un événement créé dans le brouillon se supprime, il ne s’annule pas"
            )
        require_period(draft, merged)
        created.values = merged
        return
    event = db.get(Event, event_id)
    if event is None:
        raise HTTPException(404, "Événement introuvable")
    require_period(draft, draft_event(db, draft, event_id))
    if event.ffvb_match_id and values.keys() & OFFICIAL_FIELDS:
        if not acknowledge_ffvb:
            raise HTTPException(
                409,
                {
                    "code": "ffvb_confirmation_required",
                    "message": "Ces champs sont normalement synchronisés depuis la FFVB",
                },
            )
        if values.keys() & {"starts_at", "ends_at"}:
            raise HTTPException(
                422, "Pour un match FFVB, modifier kickoff_at ou les marges de réservation"
            )
    change = change_for(db, draft, event_id)
    if change is None:
        change = DraftChange(
            draft_id=draft.id,
            event_id=event_id,
            action="update",
            values={},
            base_version=event.version,
            from_series=from_series,
        )
        db.add(change)
    elif change.action == "delete":
        raise HTTPException(409, "Événement supprimé dans ce brouillon")
    current = EventView.model_validate(event).model_dump(mode="json")
    merged = change.values | values
    # Valeurs revenues à celles du vrai planning : ce champ ne change plus.
    merged = {key: value for key, value in merged.items() if current.get(key) != value}
    change.from_series = change.from_series and from_series
    if merged:
        change.values = merged
    else:
        db.delete(change)
    db.flush()


def remove_event(db: Session, draft: Draft, event_id: str) -> None:
    editable(draft)
    if event_id.startswith(DRAFT_PREFIX):
        db.delete(created_change(db, draft, event_id))
        return
    event = db.get(Event, event_id)
    if event is None:
        raise HTTPException(404, "Événement introuvable")
    if event.ffvb_match_id:
        raise HTTPException(409, "Un match FFVB se supprime avec sa source ; vous pouvez l’annuler")
    require_period(draft, draft_event(db, draft, event_id))
    change = change_for(db, draft, event_id)
    if change is None:
        change = DraftChange(draft_id=draft.id, event_id=event_id, base_version=event.version)
        db.add(change)
    change.action, change.values = "delete", {}
    db.flush()


def revert_event(db: Session, draft: Draft, event_id: str) -> None:
    """Oublie les modifications du brouillon sur un événement réel."""
    editable(draft)
    change = change_for(db, draft, event_id)
    if change is not None:
        db.delete(change)


def draft_availability(
    db: Session, draft: Draft, gym_id: str, start: datetime, end: datetime
) -> tuple[int, list[Any]]:
    gym = db.get(Gymnasium, gym_id)
    if gym is None:
        raise HTTPException(404, "Gymnase introuvable")
    reservations = [
        (_moment(view["starts_at"]), _moment(view["ends_at"]), view["courts"])
        for view in draft_events(db, draft, start, end)
        if view["gymnasium_id"] == gym_id and not view["cancelled"] and not view.get("conflict")
    ]
    reservations += [
        (block.starts_at, block.ends_at, block.courts)
        for block in db.scalars(
            select(AvailabilityBlock).where(
                AvailabilityBlock.gymnasium_id == gym_id,
                AvailabilityBlock.starts_at < end,
                AvailabilityBlock.ends_at > start,
            )
        )
    ]
    return gym.capacity, capacity_segments(gym.capacity, start, end, reservations)


def _moment(value: datetime | str) -> datetime:
    return datetime.fromisoformat(value) if isinstance(value, str) else value


def describe_changes(db: Session, draft: Draft) -> list[dict[str, Any]]:
    """Ce que la fusion appliquera : un élément par événement, et ceux devenus obsolètes."""
    result = []
    sections = team_sections(db)
    capacity = {gym.id: gym.capacity for gym in db.scalars(select(Gymnasium))}
    for change in changes_of(db, draft):
        if change.action == "create":
            view = created_view(change, sections)
            result.append(
                {
                    "id": change.id,
                    "action": "create",
                    "event_id": view["id"],
                    "title": view["title"],
                    "starts_at": view["starts_at"],
                    "fields": [],
                    "stale": False,
                }
            )
            continue
        event = db.get(Event, change.event_id) if change.event_id else None
        if event is None:
            result.append(
                {
                    "id": change.id,
                    "action": change.action,
                    "event_id": change.event_id,
                    "title": "Événement supprimé du vrai planning",
                    "starts_at": None,
                    "fields": sorted(change.values),
                    "stale": True,
                }
            )
            continue
        view = updated_view(event, change.values, sections, capacity)
        result.append(
            {
                "id": change.id,
                "action": change.action,
                "event_id": event.id,
                "title": view["title"],
                "starts_at": view["starts_at"],
                "fields": sorted(change.values),
                "stale": event.version != change.base_version,
            }
        )
    result.sort(key=lambda item: (str(item["starts_at"] or ""), item["title"]))
    return result


def merge(db: Session, draft: Draft, actor: User, force: bool) -> list[dict[str, Any]]:
    """Applique le brouillon au vrai planning, en tout ou rien.

    Chaque événement n’est appliqué qu’une fois : une seule révision et une seule notification,
    quel que soit le nombre de retouches dans le brouillon. Un événement réel modifié depuis, ou
    un dépassement de capacité non forcé, refusent la fusion entière avec la liste à revoir.
    """
    editable(draft)
    lock_planning(db)
    changes = changes_of(db, draft)
    if not changes:
        raise HTTPException(422, "Brouillon vide : aucune modification à fusionner")
    problems: list[dict[str, Any]] = []
    events: dict[str, Event] = {}
    for change in changes:
        if change.action == "create":
            continue
        event = db.get(Event, change.event_id) if change.event_id else None
        if event is None:
            problems.append(
                {
                    "event_id": change.event_id,
                    "title": "Événement introuvable",
                    "message": "Supprimé du vrai planning depuis : retirez-le du brouillon",
                }
            )
        elif event.version != change.base_version:
            problems.append(
                {
                    "event_id": event.id,
                    "title": event.title,
                    "message": "Modifié dans le vrai planning depuis : revoyez-le, puis annulez ou refaites la modification du brouillon",
                }
            )
        else:
            events[event.id] = event
    if problems:
        raise HTTPException(409, {"code": "draft_conflicts", "problems": problems})
    lock_gyms(
        db,
        sorted(
            {
                g
                for g in [
                    *(e.gymnasium_id for e in events.values()),
                    *(c.values.get("gymnasium_id") for c in changes),
                ]
                if g
            }
        ),
    )
    summary: list[dict[str, Any]] = []
    touched: list[Event] = []
    savepoint = db.begin_nested()
    try:
        # Suppressions d’abord : les terrains qu’elles libèrent servent aux autres.
        for change in [c for c in changes if c.action == "delete"]:
            event = events[change.event_id or ""]
            summary.append({"event_id": event.id, "title": event.title, "action": "delete"})
            series_id = event.series_id
            delete_event(db, event, actor)
            db.flush()
            if series_id and not db.scalar(select(Event.id).where(Event.series_id == series_id)):
                emptied = db.get(EventSeries, series_id)
                if emptied is not None:
                    db.delete(emptied)
        for change in [c for c in changes if c.action == "update"]:
            event = events[change.event_id or ""]
            try:
                patch = EventPatch.model_validate(change.values)
            except ValueError as error:
                raise HTTPException(422, f"{event.title} : {error}") from error
            change_event(
                db,
                event,
                patch,
                actor,
                event.version,
                force,
                acknowledge_ffvb=True,
                exception=not change.from_series,
                defer_capacity=True,
            )
            touched.append(event)
            summary.append(
                {
                    "event_id": event.id,
                    "title": event.title,
                    "action": "update",
                    "fields": sorted(change.values),
                }
            )
        series: dict[str, str] = {}
        for change in [c for c in changes if c.action == "create"]:
            series_id = None
            if change.series_key:
                if change.series_key not in series:
                    created_series = EventSeries()
                    db.add(created_series)
                    db.flush()
                    series[change.series_key] = created_series.id
                series_id = series[change.series_key]
            values = {key: value for key, value in change.values.items() if key != "cancelled"}
            try:
                body = EventInput.model_validate(values)
            except ValueError as error:
                raise HTTPException(422, f"{values.get('title', 'Événement')} : {error}") from error
            event = Event(**body.model_dump(), series_id=series_id)
            db.add(event)
            db.flush()
            validate_event(db, event)
            revision(db, event, actor, {}, "create")
            touched.append(event)
            summary.append({"event_id": event.id, "title": event.title, "action": "create"})
        db.flush()
        # Capacité vérifiée sur le planning final : un échange de créneaux entre deux
        # événements ne bute pas sur un état intermédiaire.
        overruns = []
        for event in touched:
            try:
                check_capacity(db, event, actor, False)
            except HTTPException as error:
                overruns.append((event, error))
        if overruns and not force:
            raise HTTPException(
                409,
                {
                    "code": "draft_conflicts",
                    "problems": [
                        {
                            "event_id": event.id,
                            "title": event.title,
                            "message": "Capacité du gymnase dépassée : forcez le dépassement ou revoyez le brouillon",
                        }
                        for event, _ in overruns
                    ],
                },
            )
        for event, _ in overruns:
            if check_capacity(db, event, actor, True):
                audit = db.scalar(
                    select(EventRevision)
                    .where(EventRevision.event_id == event.id)
                    .order_by(EventRevision.created_at.desc())
                    .limit(1)
                )
                if audit is not None:
                    audit.forced = True
        db.flush()
    except HTTPException as error:
        savepoint.rollback()
        detail = error.detail
        if isinstance(detail, dict) and detail.get("code") == "draft_conflicts":
            raise
        message = detail.get("message") if isinstance(detail, dict) else str(detail)
        raise HTTPException(
            409,
            {
                "code": "draft_conflicts",
                "problems": [
                    {
                        "event_id": None,
                        "title": "Fusion impossible",
                        "message": message or "Modification refusée",
                    }
                ],
            },
        ) from error
    savepoint.commit()
    for change in changes:
        db.delete(change)
    draft.merged_at = now()
    draft.merged_by_name = actor.first_name
    draft.merge_summary = summary
    return summary
