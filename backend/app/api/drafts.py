"""Brouillons de planning, réservés aux administrateurs.

Les routes d’un brouillon reprennent celles du planning (`/drafts/{id}/events`…) : l’écran du
planning s’y branche tel quel. Rien n’y est historisé ni notifié avant la fusion.
"""

from datetime import UTC, datetime, time
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import AwareDatetime
from sqlalchemy import select

from app.api.common import DB, Admin, get
from app.api.schemas import (
    CancelInput,
    CapacityView,
    ChangeInput,
    DraftChangeView,
    DraftInput,
    DraftMergeInput,
    DraftView,
    EventInput,
    EventPatch,
    EventView,
    SeriesChange,
    SeriesInput,
)
from app.persistence.models import Draft, User, uid
from app.services import drafts as service
from app.services.events import PARIS, series_days, wall_time

router = APIRouter(prefix="/drafts", tags=["Planning"])


def view(db: DB, draft: Draft) -> DraftView:
    changes = service.describe_changes(db, draft) if draft.merged_at is None else []
    creator = db.get(User, draft.created_by) if draft.created_by else None
    return DraftView.model_validate(draft).model_copy(
        update={
            "creator_name": creator.first_name if creator else None,
            "changes": len(changes),
            "stale": sum(1 for item in changes if item["stale"]),
        }
    )


def open_draft(db: DB, draft_id: str) -> Draft:
    return get(db, Draft, draft_id)


def events_view(items: list[dict[str, Any]]) -> list[EventView]:
    return [EventView.model_validate(item) for item in items]


@router.get("", response_model=list[DraftView])
def drafts(db: DB, actor: Admin) -> list[DraftView]:
    """Brouillons en cours d’abord, puis les fusionnés, les plus récents en tête."""
    items = list(db.scalars(select(Draft).order_by(Draft.created_at.desc(), Draft.id)))
    items.sort(key=lambda draft: draft.merged_at is not None)
    return [view(db, draft) for draft in items]


@router.post("", response_model=DraftView, status_code=201)
def create_draft(body: DraftInput, db: DB, actor: Admin) -> DraftView:
    draft = Draft(**body.model_dump(), created_by=actor.id)
    db.add(draft)
    db.flush()
    return view(db, draft)


@router.get("/{draft_id}", response_model=DraftView)
def draft_detail(draft_id: str, db: DB, actor: Admin) -> DraftView:
    return view(db, open_draft(db, draft_id))


@router.put("/{draft_id}", response_model=DraftView)
def update_draft(draft_id: str, body: DraftInput, db: DB, actor: Admin) -> DraftView:
    draft = open_draft(db, draft_id)
    service.editable(draft)
    for key, value in body.model_dump().items():
        setattr(draft, key, value)
    return view(db, draft)


@router.delete("/{draft_id}", status_code=204)
def delete_draft(draft_id: str, db: DB, actor: Admin) -> None:
    """Abandonne le brouillon : le vrai planning n’est pas touché."""
    db.delete(open_draft(db, draft_id))


@router.get("/{draft_id}/changes", response_model=list[DraftChangeView])
def draft_changes(draft_id: str, db: DB, actor: Admin) -> list[dict[str, Any]]:
    return service.describe_changes(db, open_draft(db, draft_id))


@router.post("/{draft_id}/merge", response_model=DraftView)
def merge_draft(draft_id: str, body: DraftMergeInput, db: DB, actor: Admin) -> DraftView:
    """Fusionne le brouillon dans le vrai planning, en une fois, puis l’archive."""
    draft = open_draft(db, draft_id)
    service.merge(db, draft, actor, body.force)
    return view(db, draft)


@router.get("/{draft_id}/events", response_model=list[EventView])
def draft_events(
    draft_id: str,
    db: DB,
    actor: Admin,
    starts_at: AwareDatetime | None = None,
    ends_at: AwareDatetime | None = None,
    gymnasium_id: str | None = None,
    section_id: str | None = None,
    include_cancelled: bool = False,
    away: bool = False,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> list[EventView]:
    """Le planning du brouillon, avec les filtres de `/events`."""
    items = service.draft_events(db, open_draft(db, draft_id), starts_at, ends_at)
    if gymnasium_id:
        items = [item for item in items if item["gymnasium_id"] == gymnasium_id]
    if away:
        items = [i for i in items if i["gymnasium_id"] is None and not i["occupancy_unknown"]]
    if not include_cancelled:
        items = [item for item in items if not item["cancelled"]]
    if section_id:
        items = [item for item in items if section_id in item["section_ids"]]
    return events_view(items[offset : offset + limit])


@router.get("/{draft_id}/events/{event_id}", response_model=EventView)
def draft_event(draft_id: str, event_id: str, db: DB, actor: Admin) -> EventView:
    return EventView.model_validate(service.draft_event(db, open_draft(db, draft_id), event_id))


@router.post("/{draft_id}/events", response_model=EventView, status_code=201)
def draft_create(draft_id: str, body: EventInput, db: DB, actor: Admin) -> EventView:
    draft = open_draft(db, draft_id)
    change = service.add_event(db, draft, body)
    return EventView.model_validate(service.draft_event(db, draft, service.draft_id_of(change)))


@router.patch("/{draft_id}/events/{event_id}", response_model=EventView)
def draft_update(
    draft_id: str, event_id: str, body: ChangeInput, db: DB, actor: Admin
) -> EventView:
    draft = open_draft(db, draft_id)
    service.update_event(db, draft, event_id, body.changes, body.acknowledge_ffvb)
    return EventView.model_validate(service.draft_event(db, draft, event_id))


@router.post("/{draft_id}/events/{event_id}/cancellation", response_model=EventView)
def draft_cancel(
    draft_id: str, event_id: str, body: CancelInput, db: DB, actor: Admin
) -> EventView:
    draft = open_draft(db, draft_id)
    service.update_event(db, draft, event_id, EventPatch(cancelled=True))
    return EventView.model_validate(service.draft_event(db, draft, event_id))


@router.delete("/{draft_id}/events/{event_id}/cancellation", response_model=EventView)
def draft_reopen(draft_id: str, event_id: str, db: DB, actor: Admin) -> EventView:
    draft = open_draft(db, draft_id)
    service.update_event(db, draft, event_id, EventPatch(cancelled=False))
    return EventView.model_validate(service.draft_event(db, draft, event_id))


@router.delete("/{draft_id}/events/{event_id}", status_code=204)
def draft_delete(
    draft_id: str,
    event_id: str,
    db: DB,
    actor: Admin,
    scope: Literal["event", "following"] = "event",
) -> None:
    """Retire l’événement du brouillon, ou celui-ci et les suivants de sa série sur la période."""
    draft = open_draft(db, draft_id)
    targets = [event_id]
    if scope == "following":
        target = service.draft_event(db, draft, event_id)
        if not target["series_id"]:
            raise HTTPException(422, "Cet événement n’appartient à aucune série")
        targets = [item["id"] for item in series_occurrences(db, draft, target)]
    for identifier in targets:
        service.remove_event(db, draft, identifier)


@router.post("/{draft_id}/events/{event_id}/revert", status_code=204)
def draft_revert(draft_id: str, event_id: str, db: DB, actor: Admin) -> None:
    """Rend à l’événement ses valeurs du vrai planning, dans ce brouillon."""
    service.revert_event(db, open_draft(db, draft_id), event_id)


@router.post("/{draft_id}/series", response_model=list[EventView], status_code=201)
def draft_series(draft_id: str, body: SeriesInput, db: DB, actor: Admin) -> list[EventView]:
    """Série créée dans le brouillon : ses occurrences de la période, fusionnées en une série."""
    draft = open_draft(db, draft_id)
    service.editable(draft)
    start = body.event.starts_at.astimezone(PARIS)
    end = body.event.ends_at.astimezone(PARIS)
    span = end.date() - start.date()
    key = uid()
    created = []
    for day in series_days(start, min(body.until, draft.ends_on), body.weekdays):
        cursor = datetime.combine(day, time(), tzinfo=PARIS)
        values = body.event.model_dump()
        values["starts_at"] = wall_time(start, cursor)
        values["ends_at"] = wall_time(end, cursor + span)
        change = service.add_event(db, draft, EventInput.model_validate(values), key)
        created.append(service.draft_event(db, draft, service.draft_id_of(change)))
    if not created:
        raise HTTPException(422, "Aucune occurrence dans la période du brouillon")
    return events_view(created)


def series_occurrences(db: DB, draft: Draft, first: dict[str, Any]) -> list[dict[str, Any]]:
    """Occurrences de la série, de `first` à la fin de la période du brouillon."""
    start = datetime.fromisoformat(str(first["starts_at"]))
    end = datetime.combine(draft.ends_on, time.max, tzinfo=PARIS).astimezone(UTC)
    return [
        item
        for item in service.draft_events(db, draft, start, end)
        if item["series_id"] == first["series_id"]
        and datetime.fromisoformat(str(item["starts_at"])) >= start
    ]


@router.patch("/{draft_id}/series/{series_id}", response_model=list[EventView])
def draft_update_series(
    draft_id: str, series_id: str, body: SeriesChange, db: DB, actor: Admin
) -> list[EventView]:
    """Modifie l’occurrence choisie et les suivantes de la période, horaires décalés d’autant."""
    draft = open_draft(db, draft_id)
    first = service.draft_event(db, draft, body.from_event_id)
    if first["series_id"] != series_id:
        raise HTTPException(422, "Occurrence étrangère à la série")
    changes = body.changes.model_dump(exclude_unset=True)
    baselines = {
        field: datetime.fromisoformat(str(first[field])).astimezone(PARIS)
        for field in ("starts_at", "ends_at")
    }
    result = []
    for item in series_occurrences(db, draft, first):
        if item.get("exception") and not body.include_exceptions:
            continue
        values = dict(changes)
        for field in ("starts_at", "ends_at"):
            if field in values:
                delta = values[field].astimezone(PARIS).replace(tzinfo=None) - baselines[
                    field
                ].replace(tzinfo=None)
                local = datetime.fromisoformat(str(item[field])).astimezone(PARIS)
                shifted = (local.replace(tzinfo=None) + delta).replace(tzinfo=PARIS)
                values[field] = shifted.astimezone(UTC)
        service.update_event(
            db,
            draft,
            item["id"],
            EventPatch.model_validate(values),
            body.acknowledge_ffvb,
            from_series=True,
        )
        result.append(service.draft_event(db, draft, item["id"]))
    return events_view(result)


@router.get("/{draft_id}/gymnasiums/{gymnasium_id}/availability", response_model=CapacityView)
def draft_availability(
    draft_id: str,
    gymnasium_id: str,
    db: DB,
    actor: Admin,
    starts_at: Annotated[AwareDatetime, Query()],
    ends_at: Annotated[AwareDatetime, Query()],
) -> CapacityView:
    """Occupation d’un gymnase dans le brouillon, indisponibilités réelles comprises."""
    if ends_at <= starts_at:
        raise HTTPException(422, "Intervalle invalide")
    capacity, segments = service.draft_availability(
        db, open_draft(db, draft_id), gymnasium_id, starts_at, ends_at
    )
    return CapacityView(gymnasium_id=gymnasium_id, capacity=capacity, segments=segments)
