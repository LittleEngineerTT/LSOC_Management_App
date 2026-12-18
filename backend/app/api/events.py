from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import AwareDatetime
from sqlalchemy import cast, delete, select
from sqlalchemy.dialects.postgresql import JSONB, insert

from app.api.common import DB, Actor, Admin, get
from app.api.schemas import (
    BlockGroupInput,
    BlockInput,
    BlockView,
    CancelInput,
    CapacityView,
    ChangeInput,
    ChangeView,
    DecisionInput,
    EventConflictView,
    EventInput,
    EventPatch,
    EventView,
    IgnoreInput,
    RestoreInput,
    RevisionView,
    SeriesChange,
    SeriesInput,
    SlotSearchInput,
    SlotView,
)
from app.persistence.models import (
    AvailabilityBlock,
    ChangeRequest,
    ConflictIgnore,
    Event,
    EventRevision,
    EventSeries,
    Gymnasium,
    uid,
)
from app.services.events import (
    PARIS,
    availability,
    change_event,
    check_capacity,
    create_event,
    create_series_events,
    delete_event,
    event_conflicts,
    lock_gyms,
    lock_planning,
    permission,
    refresh_conflicts,
    revision,
    search_slots,
    set_cancellation,
    snapshot,
    sync_conflict,
)
from app.services.mails import event_card, state
from app.services.notifications import (
    admins,
    decision_message,
    resolve_admin_alerts,
    series_changed,
)

router = APIRouter(tags=["Planning"])


@router.get("/events", response_model=list[EventView])
def events(
    db: DB,
    actor: Actor,
    starts_at: AwareDatetime | None = None,
    ends_at: AwareDatetime | None = None,
    gymnasium_id: str | None = None,
    section_id: str | None = None,
    series_id: str | None = None,
    include_cancelled: bool = False,
    away: bool = False,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> list[Event]:
    """Événements de la période ; `away` : seulement ceux à l’extérieur, hors des gymnases du
    club (un match à domicile au gymnase non associé n’en fait pas partie)."""
    if starts_at and ends_at and ends_at <= starts_at:
        raise HTTPException(422, "Intervalle invalide")
    query = select(Event)
    if starts_at:
        query = query.where(Event.ends_at > starts_at)
    if ends_at:
        query = query.where(Event.starts_at < ends_at)
    if gymnasium_id:
        query = query.where(Event.gymnasium_id == gymnasium_id)
    if away:
        query = query.where(Event.gymnasium_id.is_(None), Event.occupancy_unknown.is_(False))
    if series_id:
        query = query.where(Event.series_id == series_id)
    if not include_cancelled:
        query = query.where(Event.cancelled.is_(False))
    if section_id:
        query = query.where(cast(Event.section_ids, JSONB).contains([section_id]))
    return list(db.scalars(query.order_by(Event.starts_at, Event.id).offset(offset).limit(limit)))


@router.post("/slot-search", response_model=list[SlotView])
def slot_search(body: SlotSearchInput, db: DB, actor: Admin) -> list[SlotView]:
    """Recherche de créneau : jours de la période où l’événement décrit tient sans conflit dans
    un des gymnases choisis. Lecture seule, réservée aux administrateurs."""
    return search_slots(db, body, datetime.now(UTC))


@router.get("/event-conflicts", response_model=list[EventConflictView])
def conflicts(db: DB, actor: Admin, include_ignored: bool = False) -> list[EventConflictView]:
    """Événements à venir en conflit de capacité ou erronés, pour l’administration ; les
    conflits ignorés n’y figurent qu’avec `include_ignored`."""
    return event_conflicts(db, datetime.now(UTC), include_ignored)


@router.post("/event-conflicts/{event_id}/ignore", response_model=EventConflictView)
def ignore_conflict(event_id: str, body: IgnoreInput, db: DB, actor: Admin) -> EventConflictView:
    """Ignore le conflit tel que l’administrateur l’a vu : s’il a changé depuis, le refus
    l’invite à le relire avant de l’ignorer."""
    get(db, Event, event_id)
    current = next(
        (
            item
            for item in event_conflicts(db, datetime.now(UTC), include_ignored=True)
            if item.event.id == event_id
        ),
        None,
    )
    if current is None:
        raise HTTPException(404, "Aucun conflit pour cet événement")
    if current.signature != body.signature:
        raise HTTPException(409, "Le conflit a changé : rechargez la liste avant de l’ignorer")
    # Dépassement forcé : ignoré, l’événement quitte le statut « Conflit ».
    get(db, Event, event_id).overbooked = False
    ignored_at = datetime.now(UTC)
    db.execute(
        insert(ConflictIgnore)
        .values(
            id=uid(),
            event_id=event_id,
            signature=body.signature,
            ignored_by=actor.id,
            ignorer_name=actor.first_name,
            ignored_at=ignored_at,
        )
        .on_conflict_do_update(
            index_elements=[ConflictIgnore.event_id],
            set_={
                "signature": body.signature,
                "ignored_by": actor.id,
                "ignorer_name": actor.first_name,
                "ignored_at": ignored_at,
            },
        )
    )
    return current.model_copy(
        update={"ignored": True, "ignorer_name": actor.first_name, "ignored_at": ignored_at}
    )


@router.delete("/event-conflicts/{event_id}/ignore", status_code=204)
def restore_conflict(event_id: str, db: DB, actor: Admin) -> None:
    """Le conflit réapparaît dans la liste ; un dépassement forcé toujours d’actualité repasse
    l’événement en conflit."""
    db.execute(delete(ConflictIgnore).where(ConflictIgnore.event_id == event_id))
    event = get(db, Event, event_id)
    if event.gymnasium_id and not (event.cancelled or event.conflict or event.ffvb_match_id):
        segments = availability(db, event.gymnasium_id, event.starts_at, event.ends_at).segments
        event.overbooked = any(segment.excess > 0 for segment in segments)


@router.post("/events", response_model=EventView, status_code=201)
def create(body: EventInput, db: DB, actor: Admin, force: bool = False) -> Event:
    return create_event(db, body, actor, force)


@router.get("/events/{event_id}", response_model=EventView)
def detail(event_id: str, db: DB, actor: Actor) -> Event:
    return get(db, Event, event_id)


@router.patch("/events/{event_id}", response_model=EventView)
def update(event_id: str, body: ChangeInput, db: DB, actor: Actor) -> Event:
    lock_planning(db)
    return change_event(
        db,
        get(db, Event, event_id),
        body.changes,
        actor,
        body.base_version,
        body.force,
        body.acknowledge_ffvb,
    )


@router.get("/events/{event_id}/history", response_model=list[RevisionView])
def history(
    event_id: str,
    db: DB,
    actor: Actor,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> list[EventRevision] | list[RevisionView]:
    """Historique d’un événement, réservé aux administrateurs et à ses référents."""
    event = get(db, Event, event_id)
    if "admin" not in actor.roles and actor.id not in event.referent_ids:
        raise HTTPException(403, "Historique réservé aux administrateurs et aux référents")
    revisions = list(
        db.scalars(
            select(EventRevision)
            .where(EventRevision.event_id == event_id)
            .order_by(EventRevision.created_at, EventRevision.id)
            .offset(offset)
            .limit(limit)
        )
    )
    if "admin" in actor.roles:
        return revisions
    # Le motif d’une décision est adressé au demandeur (GET /change-requests) : les autres
    # membres voient la décision dans l’historique, sans son motif.
    return [
        RevisionView.model_validate(revision).model_copy(update={"decision_reason": ""})
        for revision in revisions
    ]


@router.post("/events/{event_id}/history/{revision_id}/restore", response_model=EventView)
def restore(event_id: str, revision_id: str, body: RestoreInput, db: DB, actor: Admin) -> Event:
    lock_planning(db)
    revision = get(db, EventRevision, revision_id)
    if revision.event_id != event_id:
        raise HTTPException(404, "Historique introuvable")
    allowed = set(EventPatch.model_fields)
    if any(key not in allowed or key not in revision.before for key in body.fields):
        raise HTTPException(422, "Champ non restaurable")
    patch = EventPatch.model_validate({key: revision.before[key] for key in body.fields})
    return change_event(
        db,
        get(db, Event, event_id),
        patch,
        actor,
        body.base_version,
        body.force,
        body.acknowledge_ffvb,
    )


@router.post("/events/{event_id}/change-requests", response_model=ChangeView, status_code=201)
def request_change(event_id: str, body: ChangeInput, db: DB, actor: Actor) -> ChangeRequest:
    lock_planning(db)
    event = get(db, Event, event_id)
    permission(event, actor, body.changes, False, body.acknowledge_ffvb)
    if body.force:
        raise HTTPException(422, "Le forçage appartient à la décision administrateur")
    if body.base_version != event.version:
        raise HTTPException(409, "Version obsolète")
    value = ChangeRequest(
        event_id=event_id,
        actor_id=actor.id,
        actor_name=actor.first_name,
        base_version=body.base_version,
        changes=body.changes.model_dump(mode="json", exclude_unset=True),
        description=body.description,
    )
    db.add(value)
    db.flush()
    admins(
        db,
        f"request:{value.id}",
        "change_request",
        f"Modification à valider : {event.title}",
        event_id,
        link=f"/app/administration?tab=requests&demande={value.id}",
        body=body.description,
    )
    return value


@router.get("/change-requests", response_model=list[ChangeView])
def requests(
    db: DB,
    actor: Actor,
    status: str | None = "pending",
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> list[ChangeRequest]:
    query = select(ChangeRequest)
    if "admin" not in actor.roles:
        query = query.where(ChangeRequest.actor_id == actor.id)
    if status:
        query = query.where(ChangeRequest.status == status)
    return list(db.scalars(query.order_by(ChangeRequest.created_at).offset(offset).limit(limit)))


@router.post("/change-requests/{request_id}/decision", response_model=ChangeView)
def decide(request_id: str, body: DecisionInput, db: DB, actor: Admin) -> ChangeRequest:
    lock_planning(db)
    request = get(db, ChangeRequest, request_id)
    if request.status != "pending" or request.actor_id is None:
        raise HTTPException(409, "Demande non exécutable")
    event = get(db, Event, request.event_id)
    if body.accept:
        from app.persistence.models import User

        requester = get(db, User, request.actor_id)
        if not requester.active:
            raise HTTPException(409, "Demandeur inactif")
        patch = EventPatch.model_validate(request.changes)
        permission(event, requester, patch, False, body.acknowledge_ffvb)
        change_event(
            db, event, patch, actor, request.base_version, body.force, body.acknowledge_ffvb
        )
    from app.core.security import now

    revision(
        db, event, actor, snapshot(event), "request_accept" if body.accept else "request_reject"
    )
    db.flush()
    audit = db.scalar(
        select(EventRevision)
        .where(EventRevision.event_id == event.id)
        .order_by(EventRevision.created_at.desc())
        .limit(1)
    )
    if audit is not None:
        audit.decision_reason = body.reason
    request.decided_by = actor.id
    request.decider_name = actor.first_name
    request.decided_at = now()
    request.status = "accepted" if body.accept else "rejected"
    request.decision = body.reason
    resolve_admin_alerts(db, f"request:{request.id}")
    decision_message(
        db,
        {*event.referent_ids, request.actor_id},
        f"request-decided:{request.id}",
        f"Modification {'acceptée' if body.accept else 'refusée'} : {event.title}",
        body.reason,
        event.id,
        actor,
    )
    return request


@router.post("/series", response_model=list[EventView], status_code=201)
def create_series(body: SeriesInput, db: DB, actor: Admin) -> list[Event]:
    lock_planning(db)
    return create_series_events(db, body.event, body.until, body.weekdays, actor, body.force)


@router.post("/events/{event_id}/cancellation", response_model=EventView)
def cancel(event_id: str, body: CancelInput, db: DB, actor: Actor) -> Event:
    """Annule l’événement (référent, administrateur) ; le motif s’affiche dans sa fiche."""
    event = get(db, Event, event_id)
    return set_cancellation(db, event, actor, body.base_version, True, body.reason)


@router.delete("/events/{event_id}/cancellation", response_model=EventView)
def reopen(event_id: str, base_version: int, db: DB, actor: Actor) -> Event:
    """Rétablit un événement annulé."""
    return set_cancellation(db, get(db, Event, event_id), actor, base_version, False, None)


@router.delete("/events/{event_id}", status_code=204)
def remove(
    event_id: str, db: DB, actor: Actor, scope: Literal["event", "following"] = "event"
) -> None:
    """Supprime un événement, ou celui-ci et les suivants de sa série.

    Réservé aux administrateurs et aux coachs référents de chaque événement supprimé.
    """
    lock_planning(db)
    event = get(db, Event, event_id)
    targets = [event]
    if scope == "following":
        if event.series_id is None:
            raise HTTPException(422, "Cet événement n’appartient à aucune série")
        targets = list(
            db.scalars(
                select(Event)
                .where(Event.series_id == event.series_id, Event.starts_at >= event.starts_at)
                .order_by(Event.starts_at, Event.id)
            )
        )
    is_admin = "admin" in actor.roles
    if not is_admin and (
        "coach" not in actor.roles or any(actor.id not in target.referent_ids for target in targets)
    ):
        raise HTTPException(
            403, "Suppression réservée aux administrateurs et au coach référent de l’événement"
        )
    if any(target.ffvb_match_id for target in targets):
        raise HTTPException(409, "Un match FFVB se supprime avec sa source ; vous pouvez l’annuler")
    series_id = event.series_id
    for target in targets:
        if not is_admin:
            # L’historique disparaît avec l’événement : les administrateurs en gardent la trace.
            day = target.starts_at.astimezone(PARIS).strftime("%d/%m/%Y")
            admins(
                db,
                f"deleted-by-coach:{target.id}",
                "event_deleted",
                f"Événement supprimé par {actor.first_name} : {target.title} du {day}",
                link="/app/planning",
                blocks=[event_card(db, state(target))],
            )
        delete_event(db, target, actor)
    db.flush()
    if series_id and not db.scalar(select(Event.id).where(Event.series_id == series_id)):
        db.delete(get(db, EventSeries, series_id))


@router.patch("/series/{series_id}", response_model=list[EventView])
def update_series(series_id: str, body: SeriesChange, db: DB, actor: Actor) -> list[Event]:
    lock_planning(db)
    get(db, EventSeries, series_id)
    first = get(db, Event, body.from_event_id)
    if first.series_id != series_id:
        raise HTTPException(422, "Occurrence étrangère à la série")
    if first.version != body.base_version:
        raise HTTPException(409, "Version obsolète")
    values = list(
        db.scalars(
            select(Event)
            .where(Event.series_id == series_id, Event.starts_at >= first.starts_at)
            .order_by(Event.starts_at, Event.id)
        )
    )
    result: list[Event] = []
    # État d’avant de chaque occurrence, que l’e-mail compare à la modification.
    before = {event.id: snapshot(event) for event in values}
    baselines = {
        field: getattr(first, field).astimezone(PARIS) for field in ("starts_at", "ends_at")
    }
    for event in values:
        if event.exception and not body.include_exceptions:
            continue
        patch_values = body.changes.model_dump(exclude_unset=True)
        for field in ("starts_at", "ends_at"):
            if field in patch_values:
                desired = patch_values[field].astimezone(PARIS)
                baseline = baselines[field]
                local = getattr(event, field).astimezone(PARIS)
                delta = desired.replace(tzinfo=None) - baseline.replace(tzinfo=None)
                shifted = (local.replace(tzinfo=None) + delta).replace(tzinfo=PARIS)
                if shifted.astimezone(UTC).astimezone(PARIS).replace(
                    tzinfo=None
                ) != shifted.replace(tzinfo=None):
                    raise HTTPException(422, "Heure locale inexistante")
                patch_values[field] = shifted.astimezone(UTC)
        result.append(
            change_event(
                db,
                event,
                EventPatch.model_validate(patch_values),
                actor,
                event.version,
                body.force,
                body.acknowledge_ffvb,
                exception=False,
                defer_capacity=True,
                notify_change=False,
            )
        )
    db.flush()
    conflicts = []
    for event in result:
        if sync_conflict(db, event, actor) or event.cancelled or not event.gymnasium_id:
            continue
        segments = [
            segment.model_dump(mode="json")
            for segment in availability(
                db, event.gymnasium_id, event.starts_at, event.ends_at
            ).segments
            if segment.excess
        ]
        if segments:
            conflicts.append({"event_id": event.id, "segments": segments})
    if conflicts and not body.force:
        raise HTTPException(409, {"code": "capacity_exceeded", "events": conflicts})
    if conflicts:
        for event in result:
            forced = check_capacity(db, event, actor, body.force)
            if forced:
                audit = db.scalar(
                    select(EventRevision)
                    .where(EventRevision.event_id == event.id)
                    .order_by(EventRevision.created_at.desc())
                    .limit(1)
                )
                if audit is not None:
                    audit.forced = True
    # Une notification pour la série, au lieu d’une par occurrence ; après les conflits, dont
    # dépend l’annonce d’un rétablissement.
    series_changed(db, result, actor.id, before)
    return result


@router.get("/availability-blocks", response_model=list[BlockView])
def blocks(
    db: DB,
    actor: Actor,
    gymnasium_id: str | None = None,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> list[AvailabilityBlock]:
    query = select(AvailabilityBlock)
    if gymnasium_id:
        query = query.where(AvailabilityBlock.gymnasium_id == gymnasium_id)
    return list(db.scalars(query.order_by(AvailabilityBlock.starts_at).offset(offset).limit(limit)))


@router.post("/availability-blocks", response_model=BlockView, status_code=201)
def create_block(body: BlockInput, db: DB, actor: Admin) -> AvailabilityBlock:
    lock_gyms(db, [body.gymnasium_id])
    value = AvailabilityBlock(**body.model_dump())
    db.add(value)
    db.flush()
    refresh_conflicts(db, [value.gymnasium_id], actor, value.starts_at, value.ends_at)
    return value


@router.put("/availability-blocks/{block_id}", response_model=BlockView)
def update_block(block_id: str, body: BlockInput, db: DB, actor: Admin) -> AvailabilityBlock:
    lock_planning(db)
    value = get(db, AvailabilityBlock, block_id)
    lock_gyms(db, [value.gymnasium_id, body.gymnasium_id])
    # Les événements de l’ancien gymnase en conflit sont réexaminés : le conflit se lève seul.
    gyms = sorted({value.gymnasium_id, body.gymnasium_id})
    for key, item in body.model_dump().items():
        setattr(value, key, item)
    # Un nombre de terrains saisi remplace « tout le gymnase ».
    value.whole_gym = False
    db.flush()
    refresh_conflicts(db, gyms, actor, value.starts_at, value.ends_at)
    return value


@router.delete("/availability-blocks/{block_id}", status_code=204)
def remove_block(block_id: str, db: DB, actor: Admin) -> None:
    lock_planning(db)
    block = get(db, AvailabilityBlock, block_id)
    lock_gyms(db, [block.gymnasium_id])
    gym, start = block.gymnasium_id, block.starts_at
    db.delete(block)
    db.flush()
    # Les événements que l’indisponibilité mettait en conflit en sortent ; plus de terrains
    # libres ne crée aucun dépassement à signaler.
    refresh_conflicts(db, [gym], actor, start, start, alert=False)


def group_blocks(db: DB, group_id: str) -> list[AvailabilityBlock]:
    blocks = list(
        db.scalars(
            select(AvailabilityBlock)
            .where(AvailabilityBlock.group_id == group_id)
            .order_by(AvailabilityBlock.id)
        )
    )
    if not blocks:
        raise HTTPException(404, "Indisponibilité introuvable")
    return blocks


def fill_block(db: DB, block: AvailabilityBlock, body: BlockGroupInput) -> None:
    block.title, block.starts_at, block.ends_at = body.title, body.starts_at, body.ends_at
    block.whole_gym = body.whole_gym
    if body.whole_gym:
        block.courts = get(db, Gymnasium, block.gymnasium_id).capacity
    else:
        assert body.courts is not None
        block.courts = body.courts


@router.post("/availability-block-groups", response_model=list[BlockView], status_code=201)
def create_block_group(body: BlockGroupInput, db: DB, actor: Admin) -> list[AvailabilityBlock]:
    """Une indisponibilité par gymnase choisi, réunies dans un groupe."""
    lock_gyms(db, list(body.gymnasium_ids))
    group = uid()
    blocks = []
    for gym_id in body.gymnasium_ids:
        block = AvailabilityBlock(gymnasium_id=gym_id, group_id=group)
        fill_block(db, block, body)
        db.add(block)
        blocks.append(block)
    db.flush()
    refresh_conflicts(db, list(body.gymnasium_ids), actor, body.starts_at, body.ends_at)
    return blocks


@router.put("/availability-block-groups/{group_id}", response_model=list[BlockView])
def update_block_group(
    group_id: str, body: BlockGroupInput, db: DB, actor: Admin
) -> list[AvailabilityBlock]:
    """Motif, dates, terrains et gymnases du groupe ; un gymnase retiré est libéré."""
    lock_planning(db)
    current = {block.gymnasium_id: block for block in group_blocks(db, group_id)}
    lock_gyms(db, [*current, *body.gymnasium_ids])
    removed = [gym_id for gym_id in current if gym_id not in body.gymnasium_ids]
    start = min(block.starts_at for block in current.values())
    for gym_id in removed:
        db.delete(current.pop(gym_id))
    for gym_id in body.gymnasium_ids:
        block = current.get(gym_id)
        if block is None:
            block = current[gym_id] = AvailabilityBlock(gymnasium_id=gym_id, group_id=group_id)
            # Rempli avant l’ajout : lire la capacité du gymnase écrirait sinon un bloc incomplet.
            fill_block(db, block, body)
            db.add(block)
        else:
            fill_block(db, block, body)
    db.flush()
    # Comme une modification pour les gymnases gardés ou ajoutés ; comme une suppression pour
    # ceux retirés, dont les conflits se lèvent sans nouveau dépassement à signaler.
    refresh_conflicts(db, list(body.gymnasium_ids), actor, body.starts_at, body.ends_at)
    if removed:
        refresh_conflicts(db, removed, actor, start, start, alert=False)
    return [current[gym_id] for gym_id in body.gymnasium_ids]


@router.delete("/availability-block-groups/{group_id}", status_code=204)
def remove_block_group(group_id: str, db: DB, actor: Admin) -> None:
    lock_planning(db)
    blocks = group_blocks(db, group_id)
    gyms = sorted({block.gymnasium_id for block in blocks})
    lock_gyms(db, list(gyms))
    start = min(block.starts_at for block in blocks)
    for block in blocks:
        db.delete(block)
    db.flush()
    refresh_conflicts(db, gyms, actor, start, start, alert=False)


@router.get("/gymnasiums/{gymnasium_id}/availability", response_model=CapacityView)
def capacity(
    gymnasium_id: str,
    db: DB,
    actor: Actor,
    starts_at: Annotated[AwareDatetime, Query()],
    ends_at: Annotated[AwareDatetime, Query()],
) -> CapacityView:
    if ends_at <= starts_at or ends_at - starts_at > timedelta(days=366):
        raise HTTPException(422, "Intervalle invalide ou supérieur à un an")
    return availability(db, gymnasium_id, starts_at, ends_at)
