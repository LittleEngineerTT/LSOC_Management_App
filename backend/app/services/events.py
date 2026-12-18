import hashlib
import json
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import ColumnElement, and_, delete, func, or_, select, text
from sqlalchemy.orm import Session

from app.api.common import get, require_admin
from app.api.schemas import (
    CapacitySegment,
    CapacityView,
    ConflictView,
    EventConflictView,
    EventInput,
    EventPatch,
    EventProblem,
    EventProblemCode,
    EventView,
    OccurrenceConflict,
    SlotSearchInput,
    SlotView,
)
from app.core.security import now, token
from app.domain.capacity import capacity_segments
from app.persistence.models import (
    AvailabilityBlock,
    ChangeRequest,
    CoachEventRequest,
    ConflictIgnore,
    Event,
    EventRevision,
    EventSeries,
    FFVBConflict,
    FFVBMatchState,
    FFVBSource,
    Gymnasium,
    Position,
    QuestionThread,
    Registration,
    Section,
    Team,
    User,
    uid,
)
from app.services.notifications import (
    admins,
    cancellation_notice,
    conflict_lifted,
    event_conflicted,
    event_deleted,
    event_updated,
    near_cutoff,
)

PARIS = ZoneInfo("Europe/Paris")
# Terrains d’un match FFVB (`match_courts`, réglages du club et des sources) : zéro signifie
# « tout le gymnase », qui suit la capacité du gymnase au lieu d’un nombre fixe.
WHOLE_GYM = 0


def match_occupancy(db: Session, event: Event) -> int:
    """Terrains réellement réservés par un match : aucun hors du club, tout le gymnase ou N."""
    if event.gymnasium_id is None:
        return 0
    if event.match_courts == WHOLE_GYM:
        return get(db, Gymnasium, event.gymnasium_id).capacity
    return event.match_courts


def follow_capacity(db: Session, gym: Gymnasium) -> None:
    """Les matchs « tout le gymnase » suivent un changement de capacité du gymnase."""
    for event in db.scalars(
        select(Event).where(
            Event.gymnasium_id == gym.id,
            Event.ffvb_match_id.is_not(None),
            Event.match_courts == WHOLE_GYM,
            Event.courts != gym.capacity,
        )
    ):
        event.courts = gym.capacity
        event.version += 1
    # Indisponibilités « tout le gymnase » : la fermeture reste totale.
    for block in db.scalars(
        select(AvailabilityBlock).where(
            AvailabilityBlock.gymnasium_id == gym.id,
            AvailabilityBlock.whole_gym.is_(True),
            AvailabilityBlock.courts != gym.capacity,
        )
    ):
        block.courts = gym.capacity


def lock_planning(db: Session) -> None:
    # Club-level lock keeps series/import/move lock acquisition ordered in V1.
    db.execute(text("SELECT pg_advisory_xact_lock(781011)"))


def lock_gyms(db: Session, identifiers: list[str | None]) -> None:
    lock_planning(db)
    for identifier in sorted({item for item in identifiers if item is not None}):
        value = db.scalar(select(Gymnasium).where(Gymnasium.id == identifier).with_for_update())
        if value is None:
            raise HTTPException(404, "Gymnase introuvable")


def availability(db: Session, gym_id: str, start: datetime, end: datetime) -> CapacityView:
    gym = get(db, Gymnasium, gym_id)
    events = db.scalars(
        select(Event).where(
            Event.gymnasium_id == gym_id,
            occupying(),
            Event.starts_at < end,
            Event.ends_at > start,
        )
    )
    blocks = db.scalars(
        select(AvailabilityBlock).where(
            AvailabilityBlock.gymnasium_id == gym_id,
            AvailabilityBlock.starts_at < end,
            AvailabilityBlock.ends_at > start,
        )
    )
    reservations = [(e.starts_at, e.ends_at, e.courts) for e in events] + [
        (b.starts_at, b.ends_at, b.courts) for b in blocks
    ]
    return CapacityView(
        gymnasium_id=gym_id,
        capacity=gym.capacity,
        segments=capacity_segments(gym.capacity, start, end, reservations),
    )


def blocking(db: Session, event: Event) -> AvailabilityBlock | None:
    """Indisponibilité qui ne laisse pas assez de terrains à l’événement.

    Seules les indisponibilités comptent : un conflit entre événements reste une alerte de
    capacité, tandis que l’indisponibilité met l’événement en conflit.
    """
    if event.cancelled or not event.gymnasium_id or event.courts <= 0:
        return None
    gym = get(db, Gymnasium, event.gymnasium_id)
    blocks = list(
        db.scalars(
            select(AvailabilityBlock)
            .where(
                AvailabilityBlock.gymnasium_id == event.gymnasium_id,
                AvailabilityBlock.starts_at < event.ends_at,
                AvailabilityBlock.ends_at > event.starts_at,
            )
            .order_by(AvailabilityBlock.starts_at, AvailabilityBlock.id)
        )
    )
    reservations = [(b.starts_at, b.ends_at, b.courts) for b in blocks]
    reservations.append((event.starts_at, event.ends_at, event.courts))
    segments = capacity_segments(gym.capacity, event.starts_at, event.ends_at, reservations)
    return blocks[0] if blocks and any(s.excess for s in segments) else None


def occupying() -> ColumnElement[bool]:
    """Événements qui occupent leurs terrains : ni annulés, ni en conflit (l’indisponibilité
    qui les prive de terrains occupe déjà la place)."""
    return and_(Event.cancelled.is_(False), Event.conflict.is_(False))


def clear_cancellation(event: Event) -> None:
    event.cancelled = False
    event.cancel_reason = event.cancel_note = ""


def clear_conflict(event: Event) -> None:
    event.conflict = False
    event.conflict_note = ""


def manual_reason(event: Event, actor: User) -> str:
    return "admin" if "admin" in actor.roles else "referent"


def set_cancellation(
    db: Session, event: Event, actor: User, base_version: int, cancelled: bool, reason: str | None
) -> Event:
    """Annule ou rétablit un événement : le référent et les administrateurs, sans passer par
    une modification complète. L’annulation, réelle, prévient les membres et lève le conflit ;
    un événement rétabli sur une indisponibilité repasse en conflit."""
    lock_gyms(db, [event.gymnasium_id])
    db.refresh(event)
    if event.version != base_version:
        raise HTTPException(409, {"code": "stale_version", "current_version": event.version})
    if "admin" not in actor.roles and actor.id not in event.referent_ids:
        raise HTTPException(403, "Annulation réservée au référent ou aux administrateurs")
    if event.cancelled == cancelled:
        raise HTTPException(409, "L’événement est déjà " + ("annulé" if cancelled else "actif"))
    before = snapshot(event)
    if cancelled:
        event.cancelled = True
        event.cancel_reason = reason or manual_reason(event, actor)
        event.cancel_note = ""
        clear_conflict(event)
        event.overbooked = False
    else:
        clear_cancellation(event)
    event.version += 1
    db.flush()
    if not cancelled:
        sync_conflict(db, event, actor, record=False)
    revision(db, event, actor, before, "cancel" if cancelled else "reopen")
    db.flush()
    event_updated(db, event, actor.id, before)
    return event


def announce_cancellations(db: Session) -> int:
    """Annonce à leur équipe les événements annulés longtemps à l’avance, dès qu’ils ont lieu
    dans les deux semaines ; renvoie leur nombre."""
    lock_planning(db)
    events = db.scalars(
        select(Event)
        .where(
            Event.cancelled.is_(True),
            Event.cancel_notified.is_(False),
            Event.ends_at > now(),
            Event.starts_at <= near_cutoff(),
        )
        .order_by(Event.starts_at, Event.id)
    ).all()
    return sum(cancellation_notice(db, event, None) for event in events)


def sync_conflict(db: Session, event: Event, actor: User | None, record: bool = True) -> bool:
    """Met en conflit l’événement qu’une indisponibilité prive de terrains, ou lève son conflit
    quand elle le libère ; vrai si l’événement reste en conflit.

    Seuls les administrateurs et les référents sont prévenus : l’événement n’est pas annulé, les
    membres ne le seront que d’une annulation réelle. `record=False` laisse l’appelant
    historiser le changement avec sa propre révision.
    """
    if event.cancelled:
        # Annulé pour de bon : le conflit n’a plus lieu d’être, sans autre notification.
        clear_conflict(event)
        return False
    block = blocking(db, event)
    note = block.title[:200] if block is not None else ""
    if event.conflict == (block is not None) and event.conflict_note == note:
        return block is not None
    raised = block is not None and not event.conflict
    lifted = block is None
    before = snapshot(event)
    event.conflict, event.conflict_note = block is not None, note
    if record:
        event.version += 1
        action = "conflict_lifted" if lifted else "unavailability_conflict"
        revision(db, event, actor, before, action, origin="unavailability")
    db.flush()
    if raised and block is not None:
        event_conflicted(db, event, block, actor.id if actor else None)
    elif lifted:
        conflict_lifted(db, event, actor.id if actor else None)
        if record:
            # Événement rétabli pendant le conflit : l’équipe apprend enfin qu’il a lieu.
            cancellation_notice(db, event, actor.id if actor else None)
    return block is not None


def refresh_conflicts(
    db: Session,
    gym_ids: list[str],
    actor: User,
    start: datetime,
    end: datetime,
    alert: bool = True,
) -> None:
    """Après le changement d’une indisponibilité : les événements qu’elle couvre (`start` à
    `end`) passent en conflit s’ils manquent de terrains, ceux déjà en conflit dans ces gymnases
    sont réexaminés, puis, avec `alert`, les dépassements de capacité restants sont signalés."""
    for event in list(
        db.scalars(
            select(Event)
            .where(
                Event.gymnasium_id.in_(gym_ids),
                Event.cancelled.is_(False),
                or_(Event.conflict.is_(True), and_(Event.starts_at < end, Event.ends_at > start)),
            )
            .order_by(Event.starts_at, Event.id)
        )
    ):
        sync_conflict(db, event, actor)
    for gym_id in gym_ids if alert else []:
        alert_capacity(db, gym_id, actor)


def check_capacity(db: Session, event: Event, actor: User | None, force: bool) -> bool:
    db.flush()
    # L’indisponibilité l’emporte : l’événement passe en conflit plutôt que d’être refusé ; un
    # événement déplacé hors de l’indisponibilité en sort.
    if sync_conflict(db, event, actor, record=False):
        event.overbooked = False
        return False
    if event.cancelled or not event.gymnasium_id:
        event.overbooked = False
        return False
    segments = availability(db, event.gymnasium_id, event.starts_at, event.ends_at).segments
    conflicts = [s.model_dump(mode="json") for s in segments if s.excess > 0]
    # Il tient dans le gymnase : un conflit de capacité passé se lève.
    event.overbooked = bool(conflicts) and event.overbooked
    if conflicts:
        # Un match FFVB passe toujours : le dépassement est signalé aux administrateurs.
        if not event.ffvb_match_id and (
            not force or (actor is not None and "admin" not in actor.roles)
        ):
            raise HTTPException(409, {"code": "capacity_exceeded", "segments": conflicts})
        # Dépassement confirmé par un administrateur : l’événement passe en conflit, visible dans
        # le planning et dans l’onglet Conflits, d’où il peut être ignoré.
        if not event.ffvb_match_id:
            event.overbooked = True
            return True
        admins(
            db,
            f"capacity:{event.id}:{event.version}",
            "capacity_conflict",
            f"Capacité dépassée : {event.title}",
            event.id,
            actor_id=actor.id if actor else None,
        )
        # Les matchs pris dans le dépassement sont signalés eux aussi, sans être annulés.
        for match in db.scalars(
            select(Event).where(
                Event.gymnasium_id == event.gymnasium_id,
                Event.id != event.id,
                Event.ffvb_match_id.is_not(None),
                occupying(),
                Event.starts_at < event.ends_at,
                Event.ends_at > event.starts_at,
            )
        ):
            admins(
                db,
                f"capacity:{match.id}:{event.id}:{event.version}",
                "capacity_conflict",
                f"Capacité dépassée : {match.title}",
                match.id,
                actor_id=actor.id if actor else None,
            )
    return bool(conflicts)


def alert_capacity(db: Session, gym_id: str, actor: User | None = None) -> None:
    for event in db.scalars(select(Event).where(Event.gymnasium_id == gym_id, occupying())):
        if any(s.excess for s in availability(db, gym_id, event.starts_at, event.ends_at).segments):
            admins(
                db,
                f"capacity-block:{event.id}:{token()}",
                "capacity_conflict",
                f"Capacité dépassée : {event.title}",
                event.id,
                actor_id=actor.id if actor else None,
            )


PROBLEM_MESSAGES: dict[EventProblemCode, str] = {
    "missing_gymnasium": "Match à domicile sans gymnase associé : occupation des terrains inconnue",
    "no_referent": "Aucun référent : événement à réattribuer",
    "ffvb_divergence": "Divergence avec le calendrier officiel FFVB à traiter",
    "ffvb_missing": "Match absent du calendrier officiel FFVB",
    "ffvb_disabled": "Vérification FFVB désactivée pour ce match",
    "time_unknown": "Heure du match à compléter : la FFVB n’indique que la journée",
    "unavailability_conflict": "Conflit : gymnase indisponible",
}


def overlapping_excess(segments: list[CapacitySegment], event: Event) -> int:
    """Plus fort dépassement de capacité pendant l’événement, zéro sans dépassement."""
    overlaps = [s for s in segments if s.starts_at < event.ends_at and s.ends_at > event.starts_at]
    return max((s.excess for s in overlaps), default=0)


def conflict_signature(problems: list[EventProblem], divergences: list[FFVBConflict]) -> str:
    """Empreinte des problèmes d’un événement : elle change dès qu’un problème apparaît,
    disparaît ou évolue (dépassement plus grand, autre valeur officielle…)."""
    content = {
        "problems": sorted([problem.code, problem.message] for problem in problems),
        "divergences": sorted(
            [item.field, item.official_value or "", item.local_value or ""] for item in divergences
        ),
    }
    return hashlib.sha256(json.dumps(content, ensure_ascii=False).encode()).hexdigest()


def event_conflicts(
    db: Session, since: datetime, include_ignored: bool = False
) -> list[EventConflictView]:
    """Événements à venir, non annulés, qui demandent l’attention d’un administrateur.

    Un événement ressort quand il est en conflit (une indisponibilité de son gymnase le prive
    de terrains : à déplacer, reporter ou annuler), quand la capacité de son gymnase est dépassée
    pendant sa durée, quand un match à domicile n’a pas de gymnase (occupation inconnue), quand
    il n’a plus de référent, ou quand son match FFVB diverge du calendrier officiel, en a
    disparu, ou n’est plus vérifié (désactivé ou suspendu) : divergences et réactivation se
    traitent depuis cette liste. Un événement terminé n’y figure plus. Un conflit ignoré est
    masqué, sauf avec `include_ignored`, tant que ses problèmes restent ceux vus au moment de
    l’ignorer.
    """
    events = list(
        db.scalars(
            select(Event)
            .where(Event.cancelled.is_(False), Event.ends_at > since)
            .order_by(Event.starts_at, Event.id)
        )
    )
    problems: dict[str, list[EventProblem]] = {event.id: [] for event in events}
    # Capacité : une seule lecture par gymnase, sur la période couverte par ses événements. Un
    # événement en conflit n’occupe pas ses terrains : son conflit suffit.
    by_gym: dict[str, list[Event]] = {}
    for event in events:
        if event.gymnasium_id is not None and not event.conflict:
            by_gym.setdefault(event.gymnasium_id, []).append(event)
    for gym_id, items in by_gym.items():
        start = min(event.starts_at for event in items)
        end = max(event.ends_at for event in items)
        excesses = [s for s in availability(db, gym_id, start, end).segments if s.excess > 0]
        for event in items:
            excess = overlapping_excess(excesses, event)
            if excess:
                plural = "s" if excess > 1 else ""
                problems[event.id].append(
                    EventProblem(
                        code="capacity_exceeded",
                        message=f"Capacité du gymnase dépassée de {excess} terrain{plural}",
                    )
                )
    matches = [event.ffvb_match_id for event in events if event.ffvb_match_id is not None]
    divergences: dict[str, list[FFVBConflict]] = {}
    for item in db.scalars(
        select(FFVBConflict)
        .where(FFVBConflict.match_id.in_(matches), FFVBConflict.status == "open")
        .order_by(FFVBConflict.created_at, FFVBConflict.id)
    ):
        divergences.setdefault(item.match_id, []).append(item)
    divergent = set(divergences)
    states = {
        state.id: state
        for state in db.scalars(select(FFVBMatchState).where(FFVBMatchState.id.in_(matches)))
    }
    for event in events:
        if event.conflict:
            message = PROBLEM_MESSAGES["unavailability_conflict"]
            note = f" ({event.conflict_note})" if event.conflict_note else ""
            problems[event.id].append(
                EventProblem(
                    code="unavailability_conflict",
                    message=f"{message}{note} : à déplacer, reporter ou annuler",
                )
            )
        state = states.get(event.ffvb_match_id or "")
        checks: list[tuple[EventProblemCode, bool]] = [
            ("missing_gymnasium", event.occupancy_unknown),
            ("time_unknown", event.time_unknown),
            ("no_referent", not event.referent_ids),
            ("ffvb_divergence", event.ffvb_match_id in divergent),
            ("ffvb_missing", state is not None and state.missing),
            ("ffvb_disabled", state is not None and state.disabled),
        ]
        problems[event.id].extend(
            EventProblem(code=code, message=PROBLEM_MESSAGES[code])
            for code, found in checks
            if found
        )
        # Une suspension échue ne compte plus : la vérification a déjà repris.
        if state is None or state.disabled or state.suspended_until is None:
            continue
        until = state.suspended_until
        if until > since:
            problems[event.id].append(
                EventProblem(
                    code="ffvb_suspended",
                    message=f"Vérification FFVB suspendue jusqu’au {until.astimezone(PARIS):%d/%m à %H:%M}",
                )
            )
    ignores = {
        item.event_id: item
        for item in db.scalars(
            select(ConflictIgnore).where(ConflictIgnore.event_id.in_(list(problems)))
        )
    }
    result: list[EventConflictView] = []
    for event in events:
        if not problems[event.id]:
            continue
        found = divergences.get(event.ffvb_match_id or "", [])
        signature = conflict_signature(problems[event.id], found)
        ignore = ignores.get(event.id)
        # Une signature différente : le conflit a changé depuis, il réapparaît.
        ignored = ignore is not None and ignore.signature == signature
        result.append(
            EventConflictView(
                event=EventView.model_validate(event),
                problems=problems[event.id],
                divergences=[ConflictView.model_validate(item) for item in found],
                signature=signature,
                ignored=ignored,
                ignorer_name=ignore.ignorer_name if ignored and ignore else None,
                ignored_at=ignore.ignored_at if ignored and ignore else None,
                group_id=event.id,
            )
        )
    group_conflicts(result)
    if include_ignored:
        return result
    # Un groupe n’est ignoré que si tous ses événements le sont : un seul qui change le rouvre.
    open_groups = {item.group_id for item in result if not item.ignored}
    return [item for item in result if item.group_id in open_groups]


# Problèmes propres au gymnase, partagés par les événements qui s’y disputent les terrains.
GYM_PROBLEMS = {"capacity_exceeded", "unavailability_conflict"}
# Écart maximal entre deux événements d’un même conflit de gymnase.
GROUP_GAP = timedelta(hours=2)


def group_conflicts(items: list[EventConflictView]) -> None:
    """Regroupe les conflits de gymnase : par gymnase et dans l’ordre chronologique, un
    événement commençant au plus 2 h après la fin du groupe en cours le rejoint. Le groupe
    prend l’identifiant de son premier événement ; les autres conflits restent seuls."""
    by_gym: dict[str, list[EventConflictView]] = {}
    for item in items:
        if item.event.gymnasium_id and GYM_PROBLEMS & {problem.code for problem in item.problems}:
            by_gym.setdefault(item.event.gymnasium_id, []).append(item)
    for members in by_gym.values():
        members.sort(key=lambda item: (item.event.starts_at, item.event.id))
        group = ""
        end: datetime | None = None
        for item in members:
            if end is None or item.event.starts_at > end + GROUP_GAP:
                group, end = item.event.id, item.event.ends_at
            else:
                end = max(end, item.event.ends_at)
            item.group_id = group


REFERENT_ROLES = {"coach", "admin"}


def check_referents(db: Session, identifiers: list[str], previous: list[str] | None = None) -> None:
    """Référents distincts et actifs ; seuls les coachs et les administrateurs peuvent le devenir.

    Un référent déjà en place (`previous`) le reste, même sans ce rôle, jusqu’à son retrait.
    """
    if len(set(identifiers)) != len(identifiers):
        raise HTTPException(422, "Référent en double")
    for identifier in identifiers:
        user = get(db, User, identifier)
        if not user.active:
            raise HTTPException(422, "Chaque référent doit avoir un compte actif")
        if identifier not in (previous or []) and not REFERENT_ROLES & set(user.roles):
            raise HTTPException(
                422, "Seuls les coachs et les administrateurs peuvent être référents"
            )


def accepted_registrations(db: Session, event_id: str, quota_id: str | None) -> int:
    """Inscrits acceptés sur des places réservées, ou sur l’ouverture classique (None)."""
    slot = (
        Registration.quota_id.is_(None) if quota_id is None else Registration.quota_id == quota_id
    )
    return (
        db.scalar(
            select(func.count(Registration.id)).where(
                Registration.event_id == event_id, Registration.status == "accepted", slot
            )
        )
        or 0
    )


def validate_quotas(db: Session, event: Event, previous: list[dict[str, Any]]) -> None:
    """Places réservées : sections et postes existants ; les places conservées gardent leur
    identifiant, les autres en reçoivent un. Des places retirées ou réduites ne laissent aucun
    inscrit sans place."""
    known = {quota["id"]: quota for quota in previous if quota.get("id")}
    quotas: list[dict[str, Any]] = []
    for quota in event.registration_quotas:
        get(db, Section, quota["section_id"])
        positions = list(quota["position_ids"])
        if len(set(positions)) != len(positions):
            raise HTTPException(422, "Poste en double dans des places réservées")
        for identifier in positions:
            get(db, Position, identifier)
        identifier = quota.get("id")
        # Un identifiant inconnu (autre occurrence d’une série…) vaut de nouvelles places.
        if identifier not in known or any(identifier == item["id"] for item in quotas):
            identifier = uid()
        quotas.append(
            {
                "id": identifier,
                "section_id": quota["section_id"],
                "position_ids": positions,
                "limit": int(quota["limit"]),
            }
        )
    if quotas != event.registration_quotas:
        event.registration_quotas = quotas
    kept = {quota["id"]: quota for quota in quotas}
    for identifier in known.keys() - kept.keys():
        waiting = db.scalar(
            select(func.count(Registration.id)).where(
                Registration.event_id == event.id,
                Registration.quota_id == identifier,
                Registration.status != "rejected",
            )
        )
        if waiting:
            raise HTTPException(
                422, "Des places réservées retirées ont encore des inscrits ou des demandes"
            )
    for identifier, quota in kept.items():
        if accepted_registrations(db, event.id, identifier) > quota["limit"]:
            raise HTTPException(
                422, "Des places réservées ne peuvent pas être moins nombreuses que leurs inscrits"
            )


def validate_event(
    db: Session,
    event: Event,
    previous_referents: list[str] | None = None,
    previous_quotas: list[dict[str, Any]] | None = None,
) -> None:
    if event.ends_at <= event.starts_at:
        raise HTTPException(422, "La fin doit suivre le début")
    if len(set(event.team_ids)) != len(event.team_ids):
        raise HTTPException(422, "Équipe organisatrice en double")
    # Les sections des équipes organisatrices sont toujours concernées.
    sections = list(event.section_ids)
    for identifier in event.team_ids:
        section = get(db, Team, identifier).section_id
        if section not in sections:
            sections.append(section)
    if sections != event.section_ids:
        event.section_ids = sections
    # Sans section organisatrice, l’événement n’existe que par ses inscriptions libres.
    if not event.section_ids and not (
        event.registration_section_ids or event.registration_team_ids or event.registration_quotas
    ):
        raise HTTPException(
            422,
            "Sans section organisatrice, ouvrez les inscriptions à au moins une section ou équipe",
        )
    for identifier in event.section_ids:
        get(db, Section, identifier)
    check_referents(db, event.referent_ids, previous_referents)
    if event.gymnasium_id is None and event.courts != 0:
        raise HTTPException(422, "Un événement sans gymnase local doit occuper zéro terrain")
    if event.gymnasium_id is not None:
        get(db, Gymnasium, event.gymnasium_id)
        if event.courts <= 0:
            raise HTTPException(422, "Une réservation locale doit occuper au moins un terrain")
    if len(set(event.registration_section_ids)) != len(event.registration_section_ids):
        raise HTTPException(422, "Section d’inscription en double")
    for identifier in event.registration_section_ids:
        get(db, Section, identifier)
    if len(set(event.registration_team_ids)) != len(event.registration_team_ids):
        raise HTTPException(422, "Équipe d’inscription en double")
    for identifier in event.registration_team_ids:
        get(db, Team, identifier)
    if (
        event.registration_section_ids or event.registration_team_ids
    ) and event.registration_limit is None:
        raise HTTPException(422, "Une séance ouverte exige une limite d’inscrits")
    if event.registration_limit is not None:
        # Les places réservées ont leur propre compte.
        if accepted_registrations(db, event.id, None) > event.registration_limit:
            raise HTTPException(422, "La limite ne peut pas être inférieure au nombre d’inscrits")
    validate_quotas(db, event, previous_quotas or [])


def snapshot(event: Event) -> dict[str, Any]:
    # Le nombre d’inscrits n’est pas un champ modifiable : il reste hors de l’historique.
    return EventView.model_validate(event).model_dump(mode="json", exclude={"registration_count"})


def revision(
    db: Session,
    event: Event,
    actor: User | None,
    before: dict[str, Any],
    action: str,
    forced: bool = False,
    origin: str = "human",
) -> None:
    db.add(
        EventRevision(
            event_id=event.id,
            actor_id=actor.id if actor else None,
            actor_name=actor.first_name if actor else "FFVB",
            origin=origin,
            action=action,
            before=before,
            after=snapshot(event),
            forced=forced,
        )
    )


def team_events(db: Session, team: Team) -> list[Event]:
    """Événements d’une équipe : ses matchs FFVB et ceux nés de ses demandes de coach."""
    ffvb = (
        select(Event.id)
        .join(FFVBMatchState, FFVBMatchState.id == Event.ffvb_match_id)
        .join(FFVBSource, FFVBSource.id == FFVBMatchState.source_id)
        .where(FFVBSource.team_id == team.id)
    )
    requested = select(CoachEventRequest.event_id).where(
        CoachEventRequest.team_id == team.id, CoachEventRequest.event_id.is_not(None)
    )
    return list(
        db.scalars(
            select(Event)
            .where(Event.id.in_(ffvb.union(requested)))
            .order_by(Event.starts_at, Event.id)
        )
    )


def reassign_team_events(db: Session, team: Team, previous: list[str], actor: User) -> None:
    """Reporte les nouveaux référents d’équipe sur ses événements, passés compris.

    Un événement confié par un admin à d’autres référents que ceux de l’équipe garde
    ce choix explicite. Un changement de coach (ou de référent d’équipe) ne compte pas comme
    une modification des événements : il est historisé, sans notification ni e-mail.
    """
    for event in team_events(db, team):
        if event.referent_ids not in (previous, []) or event.referent_ids == team.referent_ids:
            continue
        before = snapshot(event)
        event.referent_ids = list(team.referent_ids)
        event.direct_edit = False
        event.version += 1
        db.flush()
        revision(db, event, actor, before, "update")


def series_days(start: datetime, until: date, weekdays: list[int] | None) -> list[date]:
    """Jours des occurrences d’une série hebdomadaire, du premier événement à `until`."""
    first = start.astimezone(PARIS).date()
    if until < first or (until - first).days > 730:
        raise HTTPException(422, "La série doit durer de zéro à deux ans")
    chosen = sorted(weekdays or [first.weekday()])
    week = first - timedelta(days=first.weekday())
    days: list[date] = []
    while week <= until:
        days += [
            day
            for day in (week + timedelta(days=weekday) for weekday in chosen)
            if first <= day <= until
        ]
        week += timedelta(days=7)
    if not days:
        raise HTTPException(422, "Aucune occurrence entre le début et la fin de la série")
    return days


def occurrences(
    starts_at: datetime, ends_at: datetime, until: date | None, weekdays: list[int] | None
) -> list[tuple[datetime, datetime]]:
    """Créneaux d’un événement, ou de chaque occurrence de sa série (heure de Paris conservée)."""
    if until is None:
        return [(starts_at, ends_at)]
    start = starts_at.astimezone(PARIS)
    end = ends_at.astimezone(PARIS)
    span = (end.date() - start.date()).days
    result = []
    for day in series_days(start, until, weekdays):
        cursor = datetime.combine(day, time(), tzinfo=PARIS)
        result.append((wall_time(start, cursor), wall_time(end, cursor + timedelta(days=span))))
    return result


def capacity_conflicts(
    db: Session, gym_id: str, courts: int, slots: list[tuple[datetime, datetime]]
) -> list[OccurrenceConflict]:
    """Créneaux où `courts` terrains de plus dépasseraient la capacité du gymnase, avec le
    nombre de terrains manquants. Seuls les événements comptent : une indisponibilité met
    l’événement en conflit au lieu de le refuser."""
    gym = get(db, Gymnasium, gym_id)
    result: list[OccurrenceConflict] = []
    for start, end in slots:
        events = db.scalars(
            select(Event).where(
                Event.gymnasium_id == gym_id,
                occupying(),
                Event.starts_at < end,
                Event.ends_at > start,
            )
        )
        reservations = [(e.starts_at, e.ends_at, e.courts) for e in events]
        segments = capacity_segments(gym.capacity, start, end, reservations)
        missing = max((s.occupied + courts - gym.capacity for s in segments), default=0)
        if missing > 0:
            result.append(OccurrenceConflict(starts_at=start, ends_at=end, missing=missing))
    return result


# Pas des heures de début essayées dans une plage horaire.
SLOT_STEP = timedelta(minutes=15)


def season_end(day: date) -> date:
    """Prochain 31 juillet : fin de la saison et de la recherche de créneau."""
    return date(day.year if day <= date(day.year, 7, 31) else day.year + 1, 7, 31)


def search_slots(db: Session, query: SlotSearchInput, current: datetime) -> list[SlotView]:
    """Jours de la période (par défaut d’aujourd’hui au 31 juillet) où un événement de la durée
    et du nombre de terrains demandés tient dans un gymnase sans conflit : événements non
    annulés et indisponibilités comptent. Dans une plage horaire, les débuts sont essayés tous
    les quarts d’heure."""
    today = current.astimezone(PARIS).date()
    # Période choisie, jamais avant aujourd’hui ; sans fin, jusqu’au 31 juillet.
    first_day = max(today, query.from_date or today)
    last_day = query.to_date or season_end(first_day)
    if last_day > first_day + timedelta(days=366):
        last_day = first_day + timedelta(days=366)
    if last_day < first_day:
        return []
    duration = timedelta(minutes=query.duration_minutes)
    chosen = select(Gymnasium).order_by(Gymnasium.name)
    if query.gymnasium_ids:
        chosen = chosen.where(Gymnasium.id.in_(query.gymnasium_ids))
    gyms = list(db.scalars(chosen))
    window_start = datetime.combine(first_day, time(), tzinfo=PARIS)
    window_end = datetime.combine(last_day + timedelta(days=1), time(), tzinfo=PARIS)
    result: list[SlotView] = []
    for gym in gyms:
        # Réservations de la saison, rangées par jour (heure de Paris) pour les essais.
        by_day: dict[date, list[tuple[datetime, datetime, int]]] = {}
        events = db.scalars(
            select(Event).where(
                Event.gymnasium_id == gym.id,
                occupying(),
                Event.courts > 0,
                Event.starts_at < window_end,
                Event.ends_at > window_start,
            )
        )
        blocks = db.scalars(
            select(AvailabilityBlock).where(
                AvailabilityBlock.gymnasium_id == gym.id,
                AvailabilityBlock.starts_at < window_end,
                AvailabilityBlock.ends_at > window_start,
            )
        )
        spans = [(item.starts_at, item.ends_at, item.courts) for item in events] + [
            (item.starts_at, item.ends_at, item.courts) for item in blocks
        ]
        for begin, finish, used in spans:
            day = begin.astimezone(PARIS).date()
            end = finish.astimezone(PARIS).date()
            while day <= end:
                by_day.setdefault(day, []).append((begin, finish, used))
                day += timedelta(days=1)
        day = first_day
        while day <= last_day:
            if not query.weekdays or day.weekday() in query.weekdays:
                start = datetime.combine(day, query.start, tzinfo=PARIS)
                latest = (
                    datetime.combine(day, query.end, tzinfo=PARIS) - duration
                    if query.end is not None
                    else start
                )
                reservations = by_day.get(day, [])
                fitting: list[datetime] = []
                candidate = start
                while candidate <= latest:
                    if candidate >= current and all(
                        segment.occupied + (gym.capacity if query.whole_gym else query.courts)
                        <= gym.capacity
                        for segment in capacity_segments(
                            gym.capacity, candidate, candidate + duration, reservations
                        )
                    ):
                        fitting.append(candidate)
                    candidate += SLOT_STEP
                if fitting:
                    result.append(
                        SlotView(
                            day=day,
                            gymnasium_id=gym.id,
                            first_start=fitting[0],
                            last_start=fitting[-1],
                        )
                    )
            day += timedelta(days=1)
    return sorted(result, key=lambda item: (item.day, item.first_start, item.gymnasium_id))


def no_court_left(db: Session, gym_id: str, start: datetime, end: datetime) -> bool:
    """Les autres événements occupent tous les terrains à un moment du créneau.

    Les indisponibilités sont exclues : elles mettent l’événement en conflit au lieu de le refuser.
    """
    gym = get(db, Gymnasium, gym_id)
    events = db.scalars(
        select(Event).where(
            Event.gymnasium_id == gym_id,
            occupying(),
            Event.starts_at < end,
            Event.ends_at > start,
        )
    )
    reservations = [(e.starts_at, e.ends_at, e.courts) for e in events]
    return any(s.available == 0 for s in capacity_segments(gym.capacity, start, end, reservations))


def create_series_events(
    db: Session,
    template: EventInput,
    until: date,
    weekdays: list[int] | None,
    actor: User,
    force: bool = False,
) -> list[Event]:
    """Matérialise une série hebdomadaire ; l’heure locale de Paris est conservée."""
    start = template.starts_at.astimezone(PARIS)
    end = template.ends_at.astimezone(PARIS)
    days = series_days(start, until, weekdays)
    series = EventSeries()
    db.add(series)
    db.flush()
    span = (end.date() - start.date()).days
    result: list[Event] = []
    for day in days:
        cursor = datetime.combine(day, time(), tzinfo=PARIS)
        values = template.model_dump()
        values["starts_at"] = wall_time(start, cursor)
        values["ends_at"] = wall_time(end, cursor + timedelta(days=span))
        result.append(create_event(db, EventInput.model_validate(values), actor, force, series.id))
    return result


def delete_event(db: Session, event: Event, actor: User) -> None:
    """Supprime définitivement un événement local et ses données attachées.

    Suivis, inscriptions et notifications disparaissent en cascade ; historique, demandes de
    modification et questions sont effacés ici. Les personnes concernées sont prévenues.
    """
    event_deleted(db, event, actor.id)
    db.execute(delete(EventRevision).where(EventRevision.event_id == event.id))
    db.execute(delete(ChangeRequest).where(ChangeRequest.event_id == event.id))
    db.execute(delete(QuestionThread).where(QuestionThread.event_id == event.id))
    db.delete(event)


def create_event(
    db: Session, body: EventInput, actor: User, force: bool = False, series_id: str | None = None
) -> Event:
    require_admin(actor)
    lock_gyms(db, [body.gymnasium_id])
    event = Event(**body.model_dump(), series_id=series_id)
    db.add(event)
    db.flush()
    validate_event(db, event)
    forced = check_capacity(db, event, actor, force)
    revision(db, event, actor, {}, "create", forced)
    return event


def permission(
    event: Event, actor: User, patch: EventPatch, direct: bool, acknowledge_ffvb: bool
) -> None:
    is_admin = "admin" in actor.roles
    if not is_admin:
        if actor.id not in event.referent_ids or (direct and not event.direct_edit):
            raise HTTPException(
                403, "Modification réservée au référent autorisé ou aux administrateurs"
            )
        if patch.model_fields_set & {
            "referent_ids",
            "direct_edit",
            "section_ids",
            "team_ids",
            "before_minutes",
            "after_minutes",
            "registration_section_ids",
            "registration_team_ids",
            "registration_limit",
            "registration_quotas",
        }:
            raise HTTPException(403, "Champ réservé aux administrateurs")
    official_fields = {"gymnasium_id", "location", "kickoff_at", "starts_at", "ends_at"}
    if event.ffvb_match_id and patch.model_fields_set & official_fields:
        if not is_admin:
            raise HTTPException(403, "Les horaires et lieux FFVB sont réservés aux administrateurs")
        if not acknowledge_ffvb:
            raise HTTPException(
                409,
                {
                    "code": "ffvb_confirmation_required",
                    "message": "Ces champs sont normalement synchronisés depuis la FFVB",
                },
            )
        if patch.model_fields_set & {"starts_at", "ends_at"}:
            raise HTTPException(
                422, "Pour un match FFVB, modifier kickoff_at ou les marges de réservation"
            )


def change_event(
    db: Session,
    event: Event,
    patch: EventPatch,
    actor: User,
    base_version: int,
    force: bool = False,
    acknowledge_ffvb: bool = False,
    exception: bool = True,
    defer_capacity: bool = False,
    notify_change: bool = True,
) -> Event:
    lock_gyms(
        db,
        [
            event.gymnasium_id,
            patch.gymnasium_id if "gymnasium_id" in patch.model_fields_set else None,
        ],
    )
    db.refresh(event)
    if event.version != base_version:
        raise HTTPException(409, {"code": "stale_version", "current_version": event.version})
    permission(event, actor, patch, True, acknowledge_ffvb)
    if force:
        require_admin(actor)
    before = snapshot(event)
    values = patch.model_dump(exclude_unset=True)
    if (
        "referent_ids" in values
        and values["referent_ids"] != event.referent_ids
        and "direct_edit" not in values
    ):
        values["direct_edit"] = False
    for key, value in values.items():
        setattr(event, key, value)
    if "cancelled" in values:
        if event.cancelled:
            event.cancel_reason, event.cancel_note = manual_reason(event, actor), ""
        else:
            clear_cancellation(event)
    if event.ffvb_match_id:
        if "courts" in values and event.courts > 0:
            event.match_courts = event.courts
        if values.keys() & {"match_courts", "gymnasium_id"}:
            event.courts = match_occupancy(db, event)
        state = get(db, FFVBMatchState, event.ffvb_match_id)
        protected = dict(state.protected)
        for key in values.keys() & {"kickoff_at", "gymnasium_id", "location"}:
            protected[key] = actor.id
        state.protected = protected
        # Heure complétée d’un match qui n’en avait pas : il quitte sa journée et réserve ses
        # terrains comme un match ordinaire.
        if "kickoff_at" in values and event.kickoff_at and event.time_unknown:
            event.time_unknown = False
            event.courts = match_occupancy(db, event)
        if values.keys() & {"kickoff_at", "before_minutes", "after_minutes"} and event.kickoff_at:
            event.starts_at = event.kickoff_at - timedelta(minutes=event.before_minutes)
            event.ends_at = event.kickoff_at + timedelta(minutes=event.after_minutes)
    event.version += 1
    if event.series_id and exception:
        event.exception = True
    validate_event(
        db,
        event,
        list(before.get("referent_ids") or []),
        list(before.get("registration_quotas") or []),
    )
    db.flush()
    forced = False if defer_capacity else check_capacity(db, event, actor, force)
    revision(db, event, actor, before, "update", forced)
    if notify_change:
        event_updated(db, event, actor.id, before)
    return event


def local_datetime(value: datetime) -> datetime:
    local = value.astimezone(PARIS)
    # Reject nonexistent local times instead of silently shifting a recurring occurrence.
    if local.replace(tzinfo=UTC).replace(tzinfo=PARIS).astimezone(UTC).astimezone(PARIS).replace(
        tzinfo=None
    ) != local.replace(tzinfo=None):
        raise HTTPException(422, "Heure locale inexistante au changement d’heure")
    return local


def wall_time(value: datetime, target_date: datetime) -> datetime:
    source = value.astimezone(PARIS)
    result = datetime.combine(target_date.date(), source.timetz(), tzinfo=PARIS)
    if result.astimezone(UTC).astimezone(PARIS).replace(tzinfo=None) != result.replace(tzinfo=None):
        raise HTTPException(422, "Heure locale inexistante au changement d’heure")
    return result.astimezone(UTC)
