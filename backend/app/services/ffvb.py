import logging
from collections.abc import Iterable
from dataclasses import asdict
from datetime import UTC, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from fastapi import HTTPException
from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from app.api.common import get
from app.api.schemas import (
    FFVBResultView,
    MatchScoreView,
    SourceResultsView,
    SourceStandingsView,
    StandingView,
    TeamMatchView,
)
from app.core.config import settings
from app.core.security import now
from app.integrations.ffvb import (
    Match,
    Result,
    calendar_codes,
    fetch,
    normalize,
    page_url,
    parse_calendar,
    parse_standings,
)
from app.persistence.models import (
    ChangeRequest,
    ClubSettings,
    Event,
    EventRevision,
    FFVBConflict,
    FFVBMatchState,
    FFVBResult,
    FFVBSource,
    Follow,
    GymMapping,
    Gymnasium,
    QuestionThread,
    Registration,
    Section,
    Team,
    User,
)
from app.services.events import (
    check_capacity,
    delete_event,
    lock_gyms,
    lock_planning,
    match_occupancy,
    revision,
    snapshot,
)
from app.services.notifications import (
    active_referents,
    admins,
    email,
    event_changed,
    event_updated,
    ffvb_added,
    grouping,
)

logger = logging.getLogger(__name__)


def defaults(db: Session) -> ClubSettings:
    db.execute(text("SELECT pg_advisory_xact_lock(781012)"))
    value = db.get(ClubSettings, 1)
    if value is None:
        value = ClubSettings(
            id=1,
            before_minutes=settings.match_before_minutes,
            after_minutes=settings.match_after_minutes,
            courts=settings.match_courts,
        )
        db.add(value)
        db.flush()
    return value


class Venues:
    """Résolution du gymnase local d’un match FFVB.

    Ordre : association FFVB explicite, puis gymnase local de même nom lorsque l’équipe qui
    reçoit est du club (préfixe configuré). Les noms sont comparés sans accents ni casse.
    """

    def __init__(self, db: Session) -> None:
        self.mapped = {
            normalize(m.official_name): m.gymnasium_id for m in db.scalars(select(GymMapping))
        }
        self.local = {normalize(g.name): g.id for g in db.scalars(select(Gymnasium))}
        self.prefix = normalize(settings.ffvb_home_prefix)

    def club_hosts(self, home_team: str) -> bool:
        return bool(self.prefix) and normalize(home_team).startswith(self.prefix)

    def resolve(self, location: str, home_team: str, team_name: str) -> tuple[bool, str | None]:
        club_hosts = self.club_hosts(home_team)
        home = club_hosts or normalize(home_team) == normalize(team_name)
        if not home:
            return False, None
        key = normalize(location)
        gym = self.mapped.get(key)
        if gym is None and club_hosts:
            gym = self.local.get(key)
        return True, gym


def match_settings(db: Session, source: FFVBSource) -> tuple[int, int, int]:
    """Marges avant/après et terrains effectifs d’une source : les siens, sinon ceux du club."""
    config = defaults(db)
    return (
        config.before_minutes if source.before_minutes is None else source.before_minutes,
        config.after_minutes if source.after_minutes is None else source.after_minutes,
        config.courts if source.courts is None else source.courts,
    )


def apply_source_settings(
    db: Session, source: FFVBSource, previous: tuple[int, int, int], actor: User
) -> int:
    """Reporte les réglages effectifs d’une source sur ses matchs à venir.

    Une valeur modifiée à la main sur un match (différente de l’ancien réglage) est conservée.
    """
    current = match_settings(db, source)
    if current == previous:
        return 0
    changed = 0
    for state, event in db.execute(
        select(FFVBMatchState, Event)
        .join(Event, Event.ffvb_match_id == FFVBMatchState.id)
        .where(FFVBMatchState.source_id == source.id, Event.kickoff_at > now())
        .order_by(Event.kickoff_at, Event.id)
    ):
        values = (event.before_minutes, event.after_minutes, event.match_courts)
        updated = tuple(
            new if value == old else value
            for value, old, new in zip(values, previous, current, strict=True)
        )
        if updated == values:
            continue
        lock_gyms(db, [event.gymnasium_id])
        before = snapshot(event)
        event.before_minutes, event.after_minutes, event.match_courts = updated
        if apply_official(
            db, event, state, state.official, actor=actor, action="source_settings", before=before
        ):
            changed += 1
    return changed


def delete_source(db: Session, source: FFVBSource, actor: User) -> None:
    """Supprime définitivement une source et tous les événements importés depuis elle.

    Chaque match est effacé comme un événement local (historique, suivis, inscriptions,
    questions) ; les personnes concernées sont prévenues.
    """
    lock_planning(db)
    identifiers = list(
        db.scalars(select(FFVBMatchState.id).where(FFVBMatchState.source_id == source.id))
    )
    if identifiers:
        events = db.scalars(select(Event).where(Event.ffvb_match_id.in_(identifiers))).all()
        for event in events:
            delete_event(db, event, actor)
        db.flush()
        db.execute(delete(FFVBConflict).where(FFVBConflict.match_id.in_(identifiers)))
        db.execute(delete(FFVBMatchState).where(FFVBMatchState.id.in_(identifiers)))
    db.delete(source)


def remap_venues(db: Session) -> int:
    """Réapplique les gymnases aux matchs déjà importés ; renvoie le nombre de matchs changés."""
    lock_planning(db)
    venues = Venues(db)
    changed = 0
    for state in db.scalars(select(FFVBMatchState).order_by(FFVBMatchState.id)):
        if state.disabled or (state.suspended_until is not None and state.suspended_until > now()):
            continue
        source = db.get(FFVBSource, state.source_id)
        event = db.scalar(select(Event).where(Event.ffvb_match_id == state.id))
        if source is None or event is None:
            continue
        official = dict(state.official)
        home, gym = venues.resolve(
            str(official.get("location", "")),
            str(official.get("home_team", "")),
            source.team_name,
        )
        if official.get("gymnasium_id") == gym and official.get("home") == home:
            continue
        official["gymnasium_id"], official["home"] = gym, home
        lock_gyms(db, [event.gymnasium_id, gym])
        state.official = official
        if apply_official(db, event, state, official):
            changed += 1
    return changed


def official_value(event: Event, key: str) -> str | None:
    value = getattr(event, key)
    return value.isoformat() if isinstance(value, datetime) else value


def apply_official(
    db: Session,
    event: Event,
    state: FFVBMatchState,
    official: dict[str, Any],
    initial: bool = False,
    actor: User | None = None,
    action: str | None = None,
    before: dict[str, Any] | None = None,
) -> bool:
    # `before` permet à l’appelant d’historiser une modification faite juste avant l’appel.
    before = snapshot(event) if before is None else before
    # Une mise à jour recalcule le conflit (indisponibilité) et la capacité dépassée ; sans mise
    # à jour, le statut reste tel quel. Une annulation, toujours décidée par le club, demeure.
    for key in ("kickoff_at", "gymnasium_id", "location"):
        local = official_value(event, key)
        remote = official.get(key)
        # Heure complétée localement alors que la FFVB n’en donne pas : rien à trancher.
        if (
            key == "kickoff_at"
            and key in state.protected
            and remote is None
            and official.get("day")
        ):
            continue
        if key in state.protected and local != remote:
            existing = db.scalar(
                select(FFVBConflict).where(
                    FFVBConflict.match_id == state.id,
                    FFVBConflict.field == key,
                    FFVBConflict.status == "open",
                )
            )
            if (
                existing is not None
                and existing.official_value == remote
                and existing.local_value == local
            ):
                continue
            if existing is not None:
                existing.status = "superseded"
            author_id = state.protected[key]
            conflict = FFVBConflict(
                match_id=state.id,
                field=key,
                official_value=remote,
                local_value=local,
                author_id=author_id,
            )
            db.add(conflict)
            db.flush()
            author = db.get(User, author_id) if author_id else None
            if author:
                # The divergence email belongs solely to its author, not the admin group.
                email(
                    db,
                    author,
                    f"ffvb-conflict:{conflict.id}",
                    "Conflit avec le calendrier FFVB",
                    f"Une valeur locale de {event.title} diffère de la FFVB. Consultez le conflit dans l’application.",
                    "ffvb_conflict",
                    link="/app/administration?tab=conflicts",
                )
            continue
        if key in state.protected:
            continue
        if key == "kickoff_at":
            event.kickoff_at = datetime.fromisoformat(remote) if remote else None
        else:
            setattr(event, key, remote)
    teams = official.get("teams")
    event.title = (
        " vs ".join(teams) if teams else f"{official['home_team']} / {official['away_team']}"
    )[:200]
    home = official["home"]
    # Local reservations follow the mapped location; unknown venues never select an arbitrary gym.
    event.occupancy_unknown = bool(home and event.gymnasium_id is None)
    event.courts = match_occupancy(db, event)
    # Sans heure connue ni complétée : le match occupe sa journée, sans réserver de terrain.
    event.time_unknown = event.kickoff_at is None and bool(official.get("day"))
    if event.time_unknown:
        day = datetime.fromisoformat(str(official["day"]))
        event.starts_at, event.ends_at, event.courts = day, day + timedelta(days=1), 0
    elif event.kickoff_at:
        if home or event.gymnasium_id is not None:
            event.starts_at = event.kickoff_at - timedelta(minutes=event.before_minutes)
            event.ends_at = event.kickoff_at + timedelta(minutes=event.after_minutes)
        else:
            event.starts_at = event.kickoff_at
            event.ends_at = event.kickoff_at + timedelta(minutes=event.after_minutes)
    after = snapshot(event)
    status = {"conflict", "conflict_note"}
    kept_before = {k: v for k, v in before.items() if k not in status}
    kept_after = {k: v for k, v in after.items() if k not in status}
    changed = initial or kept_before != kept_after
    if changed:
        if not initial:
            event.version += 1
        state.last_changed_at = now()
        forced = check_capacity(db, event, None, True)
        revision(
            db,
            event,
            actor,
            {} if initial else before,
            action or ("import" if initial else ("ffvb_accept" if actor else "sync")),
            forced,
            origin="human" if actor else "ffvb",
        )
        if not initial:
            event_updated(db, event, actor.id if actor else None, before)
        if event.occupancy_unknown:
            admins(
                db,
                f"ffvb-unmapped:{event.id}:{event.version}",
                "ffvb_unmapped",
                f"Gymnase FFVB à associer : {event.location}",
                event.id,
                link="/app/administration?tab=ffvb&vue=mappings",
                actor_id=actor.id if actor else None,
            )
    return changed


def record_result(db: Session, source: FFVBSource, match: Match, result: Result) -> None:
    """Enregistre ou met à jour le résultat d’un match joué, même jamais importé."""
    value = db.scalar(
        select(FFVBResult).where(
            FFVBResult.source_id == source.id, FFVBResult.match_code == match.code
        )
    )
    if value is None:
        value = FFVBResult(source_id=source.id, match_code=match.code)
        db.add(value)
    value.kickoff_at = match.kickoff_at
    value.home_team, value.away_team = match.home_team, match.away_team
    value.home_sets, value.away_sets = result.home_sets, result.away_sets
    value.set_scores = list(result.sets)
    value.points = result.points
    value.recorded_at = now()


def record_calendar(db: Session, source: FFVBSource, matches: list[Match]) -> None:
    """Remplace le calendrier de l’équipe par celui de la page FFVB.

    Un match joué n’a plus de lieu sur la FFVB : il garde celui du relevé précédent, sinon
    celui de son import.
    """
    known = {
        state.match_code: str(state.official.get("location") or "")
        for state in db.scalars(
            select(FFVBMatchState).where(
                FFVBMatchState.season == source.season,
                FFVBMatchState.entity == source.entity,
                FFVBMatchState.match_code.in_([match.code for match in matches]),
            )
        )
    }
    known |= {
        str(item["match_code"]): str(item["location"])
        for item in source.calendar or []
        if item.get("location")
    }
    source.calendar = [
        {
            "match_code": match.code,
            "kickoff_at": match.kickoff_at.isoformat(),
            "time_unknown": match.time_unknown,
            "home_team": match.home_team,
            "away_team": match.away_team,
            "location": match.location or known.get(match.code) or None,
            "score": {
                "home_sets": match.result.home_sets,
                "away_sets": match.result.away_sets,
                "set_scores": list(match.result.sets),
                "points": match.result.points,
            }
            if match.result
            else None,
        }
        for match in sorted(matches, key=lambda item: (item.kickoff_at, item.code))
    ]


def record_standings(source: FFVBSource, html: bytes) -> None:
    """Remplace le classement de la source par celui de la page FFVB.

    Un classement absent ou illisible garde le précédent sans bloquer la synchronisation du
    calendrier.
    """
    try:
        title, standings = parse_standings(html, source.pool)
    except ValueError:
        logger.warning("Classement FFVB illisible, source %s ; précédent conservé", source.id)
        return
    if not standings:
        return
    source.standings = [asdict(row) for row in standings]
    source.standings_title = title[:200] if title else None
    source.standings_at = now()


def official_of(match: Match, location: str, home: bool, gym: str | None) -> dict[str, Any]:
    """Valeurs officielles d’un match : sans heure (même pour le plateau), la FFVB ne fixe que
    la journée."""
    return {
        "kickoff_at": None if match.time_unknown else match.kickoff_at.isoformat(),
        "day": match.kickoff_at.isoformat() if match.time_unknown else None,
        "gymnasium_id": gym,
        "location": location,
        "home_team": match.home_team,
        "away_team": match.away_team,
        "home": home,
    }


def merge_event(db: Session, merged: Event, into: Event) -> None:
    """Réunit l’événement d’un match dans celui de son plateau, sans prévenir personne : les
    inscriptions, favoris et questions passent au plateau ; le reste disparaît avec lui."""
    for registration in db.scalars(select(Registration).where(Registration.event_id == merged.id)):
        if db.scalar(
            select(Registration.id).where(
                Registration.event_id == into.id, Registration.user_id == registration.user_id
            )
        ):
            db.delete(registration)
        else:
            registration.event_id = into.id
    for follow in db.scalars(select(Follow).where(Follow.event_id == merged.id)):
        if db.scalar(
            select(Follow.id).where(Follow.event_id == into.id, Follow.user_id == follow.user_id)
        ):
            db.delete(follow)
        else:
            follow.event_id = into.id
    for thread in db.scalars(select(QuestionThread).where(QuestionThread.event_id == merged.id)):
        thread.event_id = into.id
    db.execute(delete(EventRevision).where(EventRevision.event_id == merged.id))
    db.execute(delete(ChangeRequest).where(ChangeRequest.event_id == merged.id))
    db.flush()
    db.delete(merged)
    db.flush()


def sync_plateau(
    db: Session,
    source: FFVBSource,
    team: Team,
    venues: Venues,
    items: list[tuple[Match, FFVBMatchState | None, str]],
    settings_: tuple[int, int, int],
) -> None:
    """Un match seul, ou un plateau : ses matchs gardent chacun leur état FFVB (résultat,
    absence), mais un seul événement, celui du premier match, les réunit. Le gymnase, et donc
    l’alerte d’un gymnase FFVB à associer, se déduit du premier match uniquement."""
    before, after, courts = settings_
    first, _, location = items[0]
    home, gym = venues.resolve(location, first.home_team, source.team_name)
    states: list[FFVBMatchState] = []
    for match, state, item_location in items:
        official = official_of(match, item_location, home, gym)
        if state is None:
            state = FFVBMatchState(
                source_id=source.id,
                season=source.season,
                entity=source.entity,
                match_code=match.code,
                official=official,
            )
            db.add(state)
            db.flush()
        states.append(state)
    leader = states[0]
    if leader.disabled or (leader.suspended_until is not None and leader.suspended_until > now()):
        return
    official = official_of(first, location, home, gym)
    if len(items) > 1:
        # « ÉQUIPE 1 vs ÉQUIPE 2 vs ÉQUIPE 3 » : chaque équipe du plateau, une fois.
        official["teams"] = list(
            dict.fromkeys(
                team for match, _, _ in items for team in (match.home_team, match.away_team)
            )
        )
    owned = {
        state.id: db.scalar(select(Event).where(Event.ffvb_match_id == state.id))
        for state in states
    }
    # L’événement du plateau : celui du premier match, sinon celui d’un match déjà importé.
    event = owned[leader.id] or next((item for item in owned.values() if item is not None), None)
    if event is not None and event.ffvb_match_id != leader.id:
        event.ffvb_match_id = leader.id
        db.flush()
    for state, (match, _, item_location) in zip(states[1:], items[1:], strict=True):
        merged = owned[state.id]
        if merged is not None and event is not None and merged.id != event.id:
            merge_event(db, merged, event)
        state.plateau_id = leader.id
        state.official = official_of(match, item_location, home, gym)
        state.last_verified_at = now()
        state.missing = False
    leader.plateau_id = None
    initial = event is None
    if event is None:
        event = Event(
            title=f"{first.home_team} / {first.away_team}"[:200],
            kind="match",
            section_ids=[team.section_id],
            team_ids=[team.id],
            gymnasium_id=gym,
            location=location,
            starts_at=first.kickoff_at,
            ends_at=first.kickoff_at
            + (timedelta(days=1) if first.time_unknown else timedelta(minutes=after)),
            courts=courts if gym and not first.time_unknown else 0,
            time_unknown=first.time_unknown,
            referent_ids=list(team.referent_ids),
            ffvb_match_id=leader.id,
            kickoff_at=None if first.time_unknown else first.kickoff_at,
            before_minutes=before,
            after_minutes=after,
            match_courts=courts,
        )
        db.add(event)
        db.flush()
    lock_gyms(db, [event.gymnasium_id, official["gymnasium_id"]])
    leader.official = official
    leader.last_verified_at = now()
    leader.missing = False
    leader.suspended_until = None
    apply_official(db, event, leader, official, initial)
    if initial:
        ffvb_added(db, event)


def sync_source(db: Session, source: FFVBSource, client: httpx.Client) -> bool:
    fetch_started = now()
    identity = (source.team_id, source.season, source.entity, source.pool, source.team_name)
    if not source.enabled:
        return False
    team = get(db, Team, source.team_id)
    if not active_referents(db, team.referent_ids):
        lock_planning(db)
        source.next_check_at = now() + timedelta(minutes=source.interval_minutes)
        source.last_error = "Un référent actif doit être configuré sur l’équipe"
        return False
    try:
        html = fetch(client, source.season, source.entity, source.pool)
        matches = parse_calendar(html, source.season, source.entity, source.pool, source.team_name)
        # Matchs listés mais pas encore programmés : présents, donc jamais signalés absents.
        listed = calendar_codes(html, source.pool, source.team_name)
    except (httpx.HTTPError, ValueError):
        lock_planning(db)
        db.refresh(source)
        if source.last_success_at is not None and source.last_success_at > fetch_started:
            return False
        source.next_check_at = now() + timedelta(minutes=source.interval_minutes)
        source.last_error = "La source FFVB est indisponible ou inexploitable"
        return False
    lock_planning(db)
    db.refresh(source)
    if not source.enabled or (
        source.last_success_at is not None and source.last_success_at > fetch_started
    ):
        return False
    source.next_check_at = now() + timedelta(minutes=source.interval_minutes)
    if identity != (source.team_id, source.season, source.entity, source.pool, source.team_name):
        source.last_error = (
            "Configuration modifiée pendant la récupération ; nouvelle vérification nécessaire"
        )
        return False
    db.refresh(team)
    if not active_referents(db, team.referent_ids):
        source.last_error = "Un référent actif doit être configuré sur l’équipe"
        return False
    # Une notification par compte pour la synchronisation : matchs ajoutés, gymnases à associer…
    with grouping(db, f"ffvb:{source.id}", f"Calendrier FFVB {team.name}"):
        venues = Venues(db)
        seen: set[str] = set(listed)
        before, after, courts = match_settings(db, source)
        # Les matchs de l’équipe le même jour au même lieu forment un plateau : un seul
        # événement, à l’heure du premier match.
        plateaus: dict[tuple[str, str], list[tuple[Match, FFVBMatchState | None, str]]] = {}
        for match in matches:
            seen.add(match.code)
            if match.result is not None:
                record_result(db, source, match, match.result)
            state = db.scalar(
                select(FFVBMatchState).where(
                    FFVBMatchState.season == source.season,
                    FFVBMatchState.entity == source.entity,
                    FFVBMatchState.match_code == match.code,
                )
            )
            if match.location is None and state is None:
                # Match déjà joué jamais importé : passé et sans lieu connu, il n’est pas créé.
                continue
            location = (
                match.location
                if match.location is not None
                else str(state.official.get("location", ""))
                if state is not None
                else ""
            )
            day = match.kickoff_at.astimezone(PARIS).date().isoformat()
            plateaus.setdefault((day, normalize(location)), []).append((match, state, location))
        for items in plateaus.values():
            items.sort(key=lambda item: (item[0].kickoff_at, item[0].code))
            sync_plateau(db, source, team, venues, items, (before, after, courts))
        for state in db.scalars(
            select(FFVBMatchState).where(FFVBMatchState.source_id == source.id)
        ):
            if (
                state.match_code not in seen
                and not state.disabled
                and not (state.suspended_until and state.suspended_until > now())
            ):
                if not state.missing:
                    admins(
                        db,
                        f"ffvb-missing:{state.id}:{now().isoformat()}",
                        "ffvb_missing",
                        f"Match FFVB absent : {state.match_code}",
                        link="/app/administration?tab=conflicts",
                    )
                state.missing = True
    record_calendar(db, source, matches)
    record_standings(source, html)
    source.last_success_at = now()
    source.last_error = None
    return True


def resolve(db: Session, conflict: FFVBConflict, action: str, actor: User) -> FFVBMatchState:
    lock_planning(db)
    if conflict.status != "open":
        raise HTTPException(409, "Conflit déjà résolu")
    state = get(db, FFVBMatchState, conflict.match_id)
    event = db.scalar(select(Event).where(Event.ffvb_match_id == state.id))
    if event is None:
        raise HTTPException(404, "Événement FFVB introuvable")
    before = snapshot(event) | {
        "ffvb_disabled": state.disabled,
        "ffvb_suspended_until": state.suspended_until.isoformat()
        if state.suspended_until
        else None,
    }
    conflict.resolved_by = actor.id
    conflict.resolver_name = actor.first_name
    conflict.resolved_at = now()
    if action == "accept_ffvb":
        protected = dict(state.protected)
        protected.pop(conflict.field, None)
        state.protected = protected
        lock_gyms(db, [event.gymnasium_id, state.official.get("gymnasium_id")])
        conflict.status = "accepted"
        changed = apply_official(db, event, state, state.official, actor=actor)
        if not changed:
            revision(db, event, actor, snapshot(event), "ffvb_accept")
    elif action == "suspend_48h":
        state.suspended_until = now() + timedelta(hours=48)
    elif action == "disable":
        state.disabled = True
    if action != "accept_ffvb":
        for other in db.scalars(
            select(FFVBConflict).where(
                FFVBConflict.match_id == state.id, FFVBConflict.status == "open"
            )
        ):
            other.status = "suspended" if action == "suspend_48h" else "disabled"
            other.resolved_by = actor.id
            other.resolver_name = actor.first_name
            other.resolved_at = now()
        event.version += 1
        from app.persistence.models import EventRevision

        after = snapshot(event) | {
            "ffvb_disabled": state.disabled,
            "ffvb_suspended_until": state.suspended_until.isoformat()
            if state.suspended_until
            else None,
        }
        db.add(
            EventRevision(
                event_id=event.id,
                actor_id=actor.id,
                actor_name=actor.first_name,
                origin="human",
                action=action,
                before=before,
                after=after,
            )
        )
        event_changed(db, event, actor.id)
    return state


def recent_results(db: Session, days: int, limit: int) -> list[SourceResultsView]:
    """Résultats des `days` derniers jours de chaque source, avec l’équipe et sa section.

    Données publiées par la FFVB : lisibles par les adhérents comme par les invités.
    """
    since = now() - timedelta(days=days)
    result: list[SourceResultsView] = []
    for source, team, section in db.execute(
        select(FFVBSource, Team, Section)
        .join(Team, Team.id == FFVBSource.team_id)
        .join(Section, Section.id == Team.section_id)
        .order_by(Section.name, Team.name, FFVBSource.season.desc())
    ).tuples():
        played = db.scalars(
            select(FFVBResult)
            .where(FFVBResult.source_id == source.id, FFVBResult.kickoff_at >= since)
            .order_by(FFVBResult.kickoff_at.desc(), FFVBResult.match_code)
            .limit(limit)
        )
        result.append(
            SourceResultsView(
                source_id=source.id,
                season=source.season,
                pool=source.pool,
                club_team=source.team_name,
                team_id=team.id,
                team_name=team.name,
                section_id=section.id,
                section_name=section.name,
                results=[FFVBResultView.model_validate(item) for item in played],
            )
        )
    return result


def team_matches(db: Session, source: FFVBSource) -> list[TeamMatchView]:
    """Matchs d’une source, à venir et joués, du plus ancien au plus récent.

    Calendrier relevé à la dernière synchronisation ; avant le premier relevé, les matchs
    importés donnent date, équipes et lieu ; les résultats y ajoutent le score, et
    un match joué avant le premier import vient de son seul résultat, sans lieu. Un match
    retiré du calendrier FFVB n’est pas repris.
    """
    if source.calendar is not None:
        return [TeamMatchView.model_validate(item) for item in source.calendar]
    scores = {
        item.match_code: item
        for item in db.scalars(select(FFVBResult).where(FFVBResult.source_id == source.id))
    }
    matches: dict[str, TeamMatchView] = {}
    withdrawn: set[str] = set()
    for state in db.scalars(select(FFVBMatchState).where(FFVBMatchState.source_id == source.id)):
        official = state.official
        if state.missing or not official.get("kickoff_at"):
            withdrawn.add(state.match_code)
            continue
        played = scores.get(state.match_code)
        matches[state.match_code] = TeamMatchView(
            match_code=state.match_code,
            kickoff_at=datetime.fromisoformat(str(official["kickoff_at"])),
            home_team=str(official.get("home_team", "")),
            away_team=str(official.get("away_team", "")),
            location=str(official.get("location") or "") or None,
            score=MatchScoreView.model_validate(played) if played else None,
        )
    for code, played in scores.items():
        if code not in matches and code not in withdrawn:
            matches[code] = TeamMatchView(
                match_code=code,
                kickoff_at=played.kickoff_at,
                home_team=played.home_team,
                away_team=played.away_team,
                location=None,
                score=MatchScoreView.model_validate(played),
            )
    return sorted(matches.values(), key=lambda item: (item.kickoff_at, item.match_code))


def team_standings(db: Session) -> list[SourceStandingsView]:
    """Classement et matchs de chaque compétition des équipes dotées d’une source FFVB, pour la
    saison la plus récente de chaque équipe : une équipe engagée dans plusieurs compétitions en
    a autant.

    Données publiées par la FFVB : lisibles par les adhérents comme par les invités.
    """
    latest: dict[str, str] = {}
    result: list[SourceStandingsView] = []
    for source, team, section in db.execute(
        select(FFVBSource, Team, Section)
        .join(Team, Team.id == FFVBSource.team_id)
        .join(Section, Section.id == Team.section_id)
        .order_by(
            Section.name,
            Team.name,
            FFVBSource.season.desc(),
            FFVBSource.entity,
            FFVBSource.pool,
        )
    ).tuples():
        if latest.setdefault(team.id, source.season) != source.season:
            continue
        result.append(
            SourceStandingsView(
                source_id=source.id,
                season=source.season,
                pool=source.pool,
                title=source.standings_title,
                club_team=source.team_name,
                team_id=team.id,
                team_name=team.name,
                section_id=section.id,
                section_name=section.name,
                updated_at=source.standings_at,
                rows=[StandingView.model_validate(row) for row in source.standings or []],
                matches=team_matches(db, source),
                source_url=page_url(source.season, source.entity, source.pool),
            )
        )
    return result


PARIS = ZoneInfo("Europe/Paris")
# Relevé des résultats d’un jour de match, à 23 h 59 heure de Paris, quel que soit l’intervalle
# de la source ; les autres jours, la synchronisation régulière de la source les met à jour.
RESULT_CHECKS = ((0, time(23, 59)),)


def result_checkpoints(kickoffs: Iterable[datetime]) -> list[datetime]:
    """Horaires de relevé des résultats pour des coups d’envoi, du plus ancien au plus récent."""
    days = {kickoff.astimezone(PARIS).date() for kickoff in kickoffs}
    return sorted(
        datetime.combine(day + timedelta(days=offset), at, tzinfo=PARIS).astimezone(UTC)
        for day in days
        for offset, at in RESULT_CHECKS
    )


def due_checkpoint(
    kickoffs: Iterable[datetime], checked_at: datetime | None, at: datetime
) -> datetime | None:
    """Dernier horaire de relevé passé et pas encore traité ; un seul rattrape les manqués."""
    passed = [moment for moment in result_checkpoints(kickoffs) if moment <= at]
    if not passed or (checked_at is not None and checked_at >= passed[-1]):
        return None
    return passed[-1]


def results_due(db: Session, source: FFVBSource, at: datetime) -> bool:
    kickoffs = [
        datetime.fromisoformat(str(state.official["kickoff_at"]))
        for state in db.scalars(
            select(FFVBMatchState).where(
                FFVBMatchState.source_id == source.id, FFVBMatchState.disabled.is_(False)
            )
        )
        if state.official.get("kickoff_at")
    ]
    return due_checkpoint(kickoffs, source.results_checked_at, at) is not None
