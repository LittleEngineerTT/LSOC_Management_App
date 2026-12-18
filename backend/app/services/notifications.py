import json
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import delete, false, or_, select
from sqlalchemy import event as orm_event
from sqlalchemy.orm import Session, SessionTransaction

from app.core.config import settings
from app.core.security import cipher, now
from app.persistence.models import (
    Assignment,
    AvailabilityBlock,
    EmailJob,
    Event,
    Follow,
    Notification,
    QuestionMessage,
    QuestionThread,
    Registration,
    Team,
    User,
)
from app.services.mails import (
    Block,
    event_card,
    event_changes,
    event_path,
    heading,
    item_link,
    join,
    person,
    rule,
    state,
    text_html,
)

PARIS = ZoneInfo("Europe/Paris")
# Une annulation prévient toute l’équipe, et un conflit ses coachs, si l’événement a lieu dans ce
# délai (même durée que « Événements à risque » sur l’accueil).
RISK_NOTICE = timedelta(days=14)


# Catégorie d’e-mail de chaque type de notification. Les e-mails d’une même catégorie attendent
# quelques minutes puis partent en un seul message par compte ; le détail reste dans l’application.
EMAIL_CATEGORIES = {
    "capacity_conflict": "capacity",
    "capacity_exceeded": "capacity",
    "event_cancelled": "cancelled",
    "event_reopened": "reopened",
    "event_conflict": "conflict",
    "event_changed": "changed",
    "event_deleted": "deleted",
    "change_request": "request",
    "event_request": "request",
    "registration_request": "request",
    "staff_request": "request",
    "contact_request": "request",
    "decision": "decision",
    "request_decided": "decision",
    "registration_decision": "decision",
    "registration_removed": "registration",
    "question": "question",
    "ffvb_added": "ffvb",
    "ffvb_unmapped": "ffvb",
    "ffvb_missing": "ffvb",
    "ffvb_conflict": "ffvb",
    "grouped": "ffvb",
    "referent_missing": "referent",
    "account_changed": "account",
    "duplicate_user": "account",
    "dossier": "dossier",
    "license": "license",
    "license_renewal": "license",
}
# Sujet choisi par les administrateurs (`AdminTopic`) pour les types réunis sous un même sujet ;
# les autres types sont leur propre sujet.
ADMIN_TOPICS = {
    "capacity_conflict": "capacity",
    "capacity_exceeded": "capacity",
    "event_reopened": "event_cancelled",
    "ffvb_added": "ffvb",
    "ffvb_unmapped": "ffvb",
    "ffvb_missing": "ffvb",
    "ffvb_conflict": "ffvb",
}
# Objet d’un e-mail groupé, selon sa catégorie ; `{n}` est le nombre de notifications réunies.
EMAIL_SUBJECTS = {
    "capacity": "{n} événements ont une capacité dépassée",
    "cancelled": "{n} événements ont été annulés",
    "reopened": "{n} événements ont été rétablis",
    "conflict": "{n} conflits d’événements à suivre",
    "changed": "{n} événements ont été modifiés",
    "deleted": "{n} événements ont été supprimés",
    "request": "{n} nouvelles demandes à traiter",
    "decision": "{n} décisions sur vos demandes",
    "registration": "{n} inscriptions retirées",
    "question": "{n} nouvelles questions",
    "ffvb": "{n} alertes du calendrier FFVB",
    "referent": "{n} référents à réattribuer",
    "account": "{n} alertes sur les comptes",
    "dossier": "{n} mises à jour de dossiers",
    "license": "{n} mises à jour de licence",
}


def admin_wants(user: User, kind: str) -> bool:
    """E-mail voulu par un administrateur pour ce type d’alerte d’administration."""
    topics = user.admin_email_topics
    return user.admin_email and (topics is None or ADMIN_TOPICS.get(kind, kind) in topics)


def email(
    db: Session,
    user: User,
    key: str,
    subject: str,
    body: str,
    kind: str | None = None,
    html: str = "",
    link: str | None = None,
) -> None:
    """Met un e-mail en file ; celui d’une notification attend d’être groupé avec ses pareils.

    `body` et `html` sont le contenu, en texte et en HTML (déduit du texte s’il manque) ;
    `link` est l’écran de l’application où l’e-mail se traite.
    """
    if not user.email or db.scalar(
        select(EmailJob.id).where(EmailJob.user_id == user.id, EmailJob.dedupe_key == key)
    ):
        return
    content = {"subject": subject, "body": body, "html": html or text_html(body), "link": link}
    payload = cipher().encrypt(json.dumps(content).encode()).decode()
    category = EMAIL_CATEGORIES.get(kind, kind) if kind else None
    db.add(
        EmailJob(
            user_id=user.id,
            dedupe_key=key,
            encrypted_payload=payload,
            category=category,
            due_at=now() + timedelta(minutes=settings.email_group_minutes) if category else now(),
        )
    )


# Alertes regroupées : (singulier, pluriel, écran du regroupement) par type, du plus urgent au
# moins urgent. Les autres types (modifications, suppressions, annulations, demandes à valider…)
# restent unitaires.
GROUPED = {
    "ffvb_unmapped": (
        "gymnase FFVB à associer",
        "gymnases FFVB à associer",
        "/app/administration?tab=ffvb&vue=mappings",
    ),
    "ffvb_missing": (
        "match FFVB absent",
        "matchs FFVB absents",
        "/app/administration?tab=conflicts",
    ),
    "capacity_conflict": (
        "dépassement de capacité",
        "dépassements de capacité",
        "/app/administration?tab=conflicts",
    ),
    "referent_missing": ("référent à réattribuer", "référents à réattribuer", "/app/planning"),
    "ffvb_added": ("match ajouté", "matchs ajoutés", "/app/planning"),
}
PENDING = "pending_notifications"
GROUP = "notification_group"
# Lignes détaillées dans le corps d’une notification groupée.
LISTED = 10


@dataclass
class Pending:
    key: str
    kind: str
    title: str
    body: str
    link: str | None
    event_id: str | None
    send_email: bool
    label: str
    # Contenu propre à l’e-mail ; à défaut, la fiche de l’événement.
    blocks: list[Block] = field(default_factory=list)
    # Alertes réunies par `summary`, détaillées une à une dans l’e-mail.
    items: list["Pending"] = field(default_factory=list)


@contextmanager
def grouping(db: Session, key: str, label: str) -> Iterator[None]:
    """Réunit les alertes d’une opération de masse en une notification par compte.

    Hors de ce bloc, les alertes de même type d’une transaction sont déjà réunies entre elles ;
    le bloc réunit aussi des types différents (matchs ajoutés, gymnases à associer…) sous
    `label`.
    """
    previous = db.info.get(GROUP)
    db.info[GROUP] = (key, label)
    try:
        yield
    finally:
        db.info[GROUP] = previous


def write(db: Session, user: User, item: Pending) -> None:
    db.add(
        Notification(
            user_id=user.id,
            dedupe_key=item.key,
            kind=item.kind,
            title=item.title[:200],
            body=item.body,
            link=item.link,
            event_id=item.event_id,
        )
    )
    if item.send_email:
        mail = item
        # Un regroupement peut mêler des sujets que le compte ne veut pas par e-mail.
        wanted = [child for child in item.items if child.send_email]
        if len(wanted) < len(item.items):
            mail = wanted[0] if len(wanted) == 1 else summary(wanted)
        content = details(db, mail)
        email(
            db, user, item.key, mail.title, content.text, mail.kind, content.html, target(db, mail)
        )


def target(db: Session, item: Pending) -> str | None:
    """Écran où l’alerte se traite : son lien, sinon son événement (comme dans l’application)."""
    if item.link:
        return item.link
    event = db.get(Event, item.event_id) if item.event_id else None
    return event_path(event) if event else None


def details(db: Session, item: Pending) -> Block:
    """Contenu de l’e-mail d’une alerte : son texte, puis la fiche de l’événement concerné."""
    blocks = [Block(item.body, text_html(item.body))] if item.body and not item.items else []
    if item.items:
        for index, child in enumerate(item.items[:LISTED]):
            path = target(db, child)
            blocks += [
                *([rule()] if index else []),
                heading(child.title, 2),
                details(db, child),
                *([item_link(path)] if path else []),
            ]
        if len(item.items) > LISTED:
            more = f"… et {len(item.items) - LISTED} autres"
            blocks.append(Block(more, text_html(more)))
        return join(blocks)
    if item.blocks:
        blocks += item.blocks
    elif item.event_id and (event := db.get(Event, item.event_id)):
        blocks.append(event_card(db, state(event)))
    return join(blocks)


def summary(items: list[Pending]) -> Pending:
    """Notification unique d’un regroupement : décompte par type et détail des premières."""
    kinds = sorted({item.kind for item in items}, key=list(GROUPED).index)
    counts = []
    for kind in kinds:
        count = sum(item.kind == kind for item in items)
        one, many, _ = GROUPED[kind]
        counts.append(f"{count} {one if count == 1 else many}")
    label = items[0].label
    title = f"{label} : {', '.join(counts)}" if label else ", ".join(counts)
    lines = [f"• {item.title}" for item in items[:LISTED]]
    if len(items) > LISTED:
        lines.append(f"… et {len(items) - LISTED} autres")
    links = {item.link for item in items}
    return Pending(
        key=f"group:{items[0].key}"[:200],
        kind=kinds[0] if len(kinds) == 1 else "grouped",
        title=title,
        body="\n".join(lines),
        # L’écran commun à toutes, sinon celui du type le plus urgent.
        link=links.pop() if len(links) == 1 and None not in links else GROUPED[kinds[0]][2],
        event_id=None,
        send_email=any(item.send_email for item in items),
        label=label,
        items=items,
    )


@orm_event.listens_for(Session, "before_commit")
def emit_pending(db: Session) -> None:
    """Écrit, juste avant la validation, les alertes mises de côté par `notify`."""
    pending: dict[tuple[str, str], list[Pending]] = db.info.pop(PENDING, {})
    for (user_id, _), items in pending.items():
        user = db.get(User, user_id)
        # Compte supprimé ou désactivé pendant la transaction.
        if user is None or not user.active:
            continue
        if len(items) > 1:
            write(db, user, summary(items))
            continue
        item = items[0]
        if item.event_id and db.get(Event, item.event_id) is None:
            # Événement supprimé depuis l’alerte : elle reste, sans lien vers lui.
            item.event_id = None
        write(db, user, item)


@orm_event.listens_for(Session, "after_soft_rollback")
def drop_pending(db: Session, previous: SessionTransaction) -> None:
    db.info.pop(PENDING, None)


def notify(
    db: Session,
    user: User,
    key: str,
    kind: str,
    title: str,
    event_id: str | None = None,
    send_email: bool = True,
    body: str = "",
    link: str | None = None,
    blocks: list[Block] | None = None,
) -> None:
    """Prévient un compte ; `blocks` remplace, dans l’e-mail, la fiche de l’événement."""
    if not user.active:
        return
    pending: dict[tuple[str, str], list[Pending]] = db.info.setdefault(PENDING, {})
    if db.scalar(
        select(Notification.id).where(
            Notification.user_id == user.id, Notification.dedupe_key == key
        )
    ) or any(
        item.key == key
        for (owner, _), items in pending.items()
        if owner == user.id
        for item in items
    ):
        return
    group, label = db.info.get(GROUP) or (kind, "")
    item = Pending(key, kind, title, body, link, event_id, bool(send_email), label, blocks or [])
    if kind not in GROUPED:
        write(db, user, item)
        return
    # Mise de côté jusqu’à la validation, pour être réunie aux alertes semblables.
    pending.setdefault((user.id, group), []).append(item)


def admins(
    db: Session,
    key: str,
    kind: str,
    title: str,
    event_id: str | None = None,
    link: str | None = None,
    body: str = "",
    blocks: list[Block] | None = None,
    actor_id: str | None = None,
) -> None:
    """Prévient chaque administrateur ; `actor_id`, l’auteur d’une action de planning, n’est pas
    prévenu de ce qu’il vient de faire."""
    for user in db.scalars(select(User).where(User.active.is_(True))):
        if "admin" in user.roles and user.id != actor_id:
            notify(
                db,
                user,
                key,
                kind,
                title,
                event_id,
                admin_wants(user, kind),
                body=body,
                link=link,
                blocks=blocks,
            )


def resolve_admin_alerts(db: Session, key: str) -> None:
    """Une demande traitée par un admin disparaît des notifications de tous les admins."""
    for notification in db.scalars(
        select(Notification).where(Notification.dedupe_key == key, Notification.read_at.is_(None))
    ):
        notification.read_at = now()


def thread_link(thread_id: str) -> str:
    return f"/app/messagerie?thread={thread_id}"


def decision_message(
    db: Session,
    recipients: set[str | None],
    key: str,
    title: str,
    reason: str,
    event_id: str | None,
    actor: User,
    subject: str = "",
    kind: str = "decision",
) -> None:
    """Écrit la décision et le message de l’admin dans la messagerie du référent.

    Le fil est celui de l’événement, ou un nouveau fil à sujet s’il n’y a pas d’événement ;
    la notification y renvoie.
    """
    text = f"{title}\n\n{reason}" if reason else title
    for identifier in recipients - {None, actor.id}:
        user = db.get(User, identifier)
        if user is None or not user.active:
            continue
        thread = (
            db.scalar(
                select(QuestionThread).where(
                    QuestionThread.user_id == user.id, QuestionThread.event_id == event_id
                )
            )
            if event_id
            else None
        )
        if thread is None:
            thread = QuestionThread(user_id=user.id, event_id=event_id, subject=subject[:200])
            db.add(thread)
            db.flush()
        db.add(QuestionMessage(thread_id=thread.id, author_id=actor.id, body=text))
        notify(
            db,
            user,
            key,
            kind,
            title,
            event_id,
            user.referent_email,
            body=reason,
            link=thread_link(thread.id),
        )


def active_referents(db: Session, ids: list[str]) -> list[User]:
    """Comptes actifs parmi des référents, dans l’ordre de la liste."""
    users = {user.id: user for user in db.scalars(select(User).where(User.id.in_(ids)))}
    return [users[i] for i in ids if i in users and users[i].active]


def registered_users(db: Session, event: Event) -> set[str]:
    """Inscrits et demandes en attente : une demande refusée ne rend plus concerné."""
    return set(
        db.scalars(
            select(Registration.user_id).where(
                Registration.event_id == event.id, Registration.status != "rejected"
            )
        )
    )


def concerned(db: Session, event: Event) -> set[str]:
    """Comptes qui suivent l’événement ou sa série, ou y sont inscrits."""
    followed = set(
        db.scalars(
            select(Follow.user_id).where(
                or_(
                    Follow.event_id == event.id,
                    Follow.series_id == event.series_id if event.series_id else false(),
                )
            )
        )
    )
    return followed | registered_users(db, event)


def near_cutoff() -> datetime:
    """Début le plus tardif d’un événement proche."""
    return now() + RISK_NOTICE


def near(event: Event) -> bool:
    """Pas encore terminé et prévu dans les deux prochaines semaines."""
    return event.ends_at > now() and event.starts_at <= near_cutoff()


def event_coaches(db: Session, event: Event) -> set[str]:
    """Référents de l’événement et, s’il est proche, coachs et référents de ses équipes."""
    coaches = set(event.referent_ids)
    if near(event):
        coaches |= {user_id for user_id, coach in event_members(db, event).items() if coach}
    return coaches


def conflict_recipients(db: Session, event: Event) -> list[tuple[User, bool, bool]]:
    """Administrateurs, référents et, si l’événement est proche, coachs de ses équipes : (compte,
    administrateur, e-mail selon ses préférences). Les membres ne sont pas prévenus d’un conflit, seulement
    d’une annulation réelle."""
    result = []
    referents = event_coaches(db, event)
    for user in db.scalars(select(User).where(User.active.is_(True))):
        is_admin = "admin" in user.roles
        is_ref = user.id in referents
        if is_admin or is_ref:
            send = (is_admin and admin_wants(user, "event_conflict")) or (
                is_ref and user.referent_email
            )
            result.append((user, is_admin, bool(send)))
    return result


def event_conflicted(
    db: Session, event: Event, block: AvailabilityBlock, actor_id: str | None = None
) -> None:
    """Événement passé en conflit : les administrateurs, renvoyés vers l’onglet Conflits, et les
    référents sont invités à le déplacer, le reporter ou l’annuler. L’auteur de l’action qui le
    met en conflit n’en est pas prévenu."""
    day = event.starts_at.astimezone(PARIS).strftime("%d/%m/%Y")
    body = (
        f"Le gymnase est indisponible sur ce créneau ({block.title}). L’événement n’est pas "
        "annulé : il est à déplacer, à reporter ou à annuler. Ses membres ne sont pas prévenus."
    )
    for user, is_admin, send in conflict_recipients(db, event):
        if user.id == actor_id:
            continue
        notify(
            db,
            user,
            f"conflict:{event.id}:{event.version}",
            "event_conflict",
            f"Événement en conflit : {event.title} du {day}",
            event.id,
            send,
            body=body,
            link="/app/administration?tab=conflicts" if is_admin else None,
        )


def by_admin(db: Session, actor_id: str | None) -> bool:
    """Opération d’un administrateur : les autres n’en sont pas prévenus à ce seul titre, sauf
    si elle laisse quelque chose à traiter."""
    actor = db.get(User, actor_id) if actor_id else None
    return actor is not None and "admin" in actor.roles


def conflict_lifted(db: Session, event: Event, actor_id: str | None) -> None:
    """Conflit levé (indisponibilité supprimée, réduite ou événement déplacé) : les mêmes
    comptes en sont prévenus, sauf les administrateurs si l’un d’eux l’a levé, et jamais son
    auteur."""
    done = by_admin(db, actor_id)
    staff = event_coaches(db, event)
    day = event.starts_at.astimezone(PARIS).strftime("%d/%m/%Y")
    for user, _, send in conflict_recipients(db, event):
        if (done and user.id not in staff) or user.id == actor_id:
            continue
        notify(
            db,
            user,
            f"conflict-lifted:{event.id}:{event.version}",
            "event_conflict",
            f"Conflit levé : {event.title} du {day}",
            event.id,
            send,
            body="Le gymnase est de nouveau disponible : l’événement a lieu comme prévu.",
        )


def ffvb_added(db: Session, event: Event) -> None:
    """Match importé d’une source FFVB : ses référents et les admins sont prévenus.

    Les matchs d’une même synchronisation sont réunis en une notification par compte.
    """
    day = event.starts_at.astimezone(PARIS).strftime("%d/%m/%Y")
    for user in db.scalars(select(User).where(User.active.is_(True))):
        is_ref = user.id in event.referent_ids
        is_admin = "admin" in user.roles
        if not is_ref and not is_admin:
            continue
        notify(
            db,
            user,
            f"ffvb-added:{event.id}",
            "ffvb_added",
            f"Match ajouté : {event.title} du {day}",
            event.id,
            (is_ref and user.referent_email) or (is_admin and admin_wants(user, "ffvb_added")),
        )


def event_deleted(db: Session, event: Event, actor_id: str | None) -> None:
    # Sans lien vers l’événement : la notification survit à sa suppression.
    recipients = concerned(db, event) | set(event.referent_ids)
    day = event.starts_at.astimezone(PARIS).strftime("%d/%m/%Y")
    # Fiche faite avant la suppression, seule trace de l’événement dans l’e-mail.
    card = [event_card(db, state(event))]
    for user in db.scalars(select(User).where(User.id.in_(recipients - {actor_id}))):
        email_wanted = user.followed_email or (
            user.id in event.referent_ids and user.referent_email
        )
        notify(
            db,
            user,
            f"deleted:{event.id}",
            "event_deleted",
            f"Événement supprimé : {event.title} du {day}",
            None,
            email_wanted,
            link="/app/planning?mon=1",
            blocks=card,
        )


def changed_recipients(
    db: Session, event: Event, actor_id: str | None, kind: str = "event_changed"
) -> dict[str, bool]:
    """Destinataires d’une modification, avec l’envoi ou non d’un e-mail à chacun ; son auteur
    n’en fait jamais partie."""
    followed = set(
        db.scalars(
            select(Follow.user_id).where(
                or_(
                    Follow.event_id == event.id,
                    Follow.series_id == event.series_id if event.series_id else false(),
                )
            )
        )
    )
    # Un inscrit est prévenu comme s’il suivait l’événement.
    followed |= registered_users(db, event)
    # Entre administrateurs, une opération courante ne se signale pas.
    tell_admins = actor_id is not None and not by_admin(db, actor_id)
    recipients: dict[str, bool] = {}
    for user in db.scalars(select(User).where(User.active.is_(True))):
        is_ref = user.id in event.referent_ids
        is_admin = "admin" in user.roles and tell_admins
        if user.id == actor_id or (user.id not in followed and not is_ref and not is_admin):
            continue
        recipients[user.id] = bool(
            (user.id in followed and user.followed_email)
            or (is_ref and user.referent_email)
            or (is_admin and admin_wants(user, kind))
        )
    return recipients


def author(db: Session, actor_id: str | None) -> str:
    """Auteur d’une modification, tel que l’e-mail le nomme."""
    actor = db.get(User, actor_id) if actor_id else None
    return person(actor) if actor else "le calendrier FFVB"


def event_changed(
    db: Session, event: Event, actor_id: str | None, before: dict[str, Any] | None = None
) -> None:
    """Prévient d’une modification ; `before`, l’état d’avant, montre ce qui a changé."""
    blocks = [event_changes(db, before, state(event), author(db, actor_id))] if before else None
    for user_id, send in changed_recipients(db, event, actor_id).items():
        notify(
            db,
            db.get_one(User, user_id),
            f"event:{event.id}:{event.version}",
            "event_changed",
            f"Événement modifié : {event.title}",
            event.id,
            send,
            blocks=blocks,
        )


def event_members(db: Session, event: Event) -> dict[str, bool]:
    """Adhérents d’un événement ; vrai pour un coach ou un référent d’équipe.

    Joueurs et coachs des équipes organisatrices ou, sans équipe, de toutes celles des
    sections concernées. Une équipe seulement invitée à s’inscrire n’en fait pas partie : ses
    inscrits sont déjà prévenus en leur nom.
    """
    scope = (
        Team.id.in_(event.team_ids) if event.team_ids else Team.section_id.in_(event.section_ids)
    )
    teams = list(db.scalars(select(Team).where(scope)))
    members: dict[str, bool] = {}
    for assignment in db.scalars(
        select(Assignment).where(Assignment.team_id.in_([team.id for team in teams]))
    ):
        coach = assignment.kind == "coach"
        members[assignment.user_id] = members.get(assignment.user_id, False) or coach
    for team in teams:
        members |= dict.fromkeys(team.referent_ids, True)
    return members


def team_notice(
    db: Session,
    event: Event,
    actor_id: str | None,
    kind: str,
    key: str,
    status: str,
    body: str,
    unsent: set[str],
) -> None:
    """Alerte adressée à toute l’équipe, en plus des personnes prévenues d’une modification ;
    sans e-mail pour les comptes de `unsent`."""
    recipients = changed_recipients(db, event, actor_id, kind)
    members = event_members(db, event)
    for user in db.scalars(select(User).where(User.id.in_(list(members)), User.active.is_(True))):
        if user.id == actor_id:
            continue
        wanted = user.followed_email or (members[user.id] and user.referent_email)
        recipients[user.id] = recipients.get(user.id, False) or bool(wanted)
    day = event.starts_at.astimezone(PARIS).strftime("%d/%m/%Y")
    label = "Match" if event.kind == "match" else "Événement"
    for user_id, send in recipients.items():
        notify(
            db,
            db.get_one(User, user_id),
            f"{key}:{event.id}:{event.version}",
            kind,
            f"{label} {status} : {event.title} du {day}",
            event.id,
            send and user_id not in unsent,
            body=body,
        )


def drop_emails(db: Session, event: Event, key: str) -> set[str]:
    """Retire les e-mails encore en attente d’une alerte devenue fausse ; renvoie leurs
    destinataires."""
    return set(
        db.scalars(
            delete(EmailJob)
            .where(EmailJob.dedupe_key.startswith(f"{key}:{event.id}:"), EmailJob.sent_at.is_(None))
            .returning(EmailJob.user_id)
        )
    )


def cancellation_notice(db: Session, event: Event, actor_id: str | None) -> bool:
    """Prévient l’équipe que l’événement est annulé ou finalement rétabli ; faux sans alerte.

    `cancel_notified` retient que l’équipe le croit annulé : une seule alerte par annulation,
    dès qu’il a lieu dans les deux semaines, et une nouvelle s’il est rétabli puis réannulé.
    """
    if event.cancelled:
        if event.cancel_notified or not near(event):
            return False
        event.cancel_notified = True
        drop_emails(db, event, "reopened")
        body = "Il n’aura pas lieu à la date prévue."
        team_notice(db, event, actor_id, "event_cancelled", "cancelled", "annulé", body, set())
        return True
    if not event.cancel_notified:
        return False
    unsent = drop_emails(db, event, "cancelled")
    # Rétabli mais en conflit : l’équipe attend la levée du conflit pour l’apprendre.
    if event.conflict:
        return False
    event.cancel_notified = False
    if event.ends_at <= now():
        return False
    body = "Il n’est plus annulé : il aura bien lieu."
    # Qui n’a pas encore reçu l’e-mail d’annulation n’a pas besoin de celui-ci.
    team_notice(db, event, actor_id, "event_reopened", "reopened", "rétabli", body, unsent)
    return True


def event_updated(db: Session, event: Event, actor_id: str | None, before: dict[str, Any]) -> None:
    """Après une modification : annulation ou rétablissement annoncé à toute l’équipe, sinon
    « Événement modifié » aux personnes qui le suivent."""
    if not cancellation_notice(db, event, actor_id):
        event_changed(db, event, actor_id, before)


def series_changed(
    db: Session,
    events: list[Event],
    actor_id: str | None,
    before: dict[str, dict[str, Any]] | None = None,
) -> None:
    """Une seule notification par compte pour une modification de série.

    Chaque compte concerné par au moins une occurrence modifiée est prévenu une fois, par
    e-mail si l’une d’elles le justifie ; la notification ouvre la première occurrence, dont
    l’e-mail montre l’avant et l’après (`before` : état d’avant de chaque occurrence).
    """
    # Une occurrence annulée ou rétablie a sa propre alerte, adressée à toute l’équipe.
    events = [event for event in events if not cancellation_notice(db, event, actor_id)]
    if not events:
        return
    recipients: dict[str, bool] = {}
    for event in events:
        for user_id, send in changed_recipients(db, event, actor_id).items():
            recipients[user_id] = recipients.get(user_id, False) or send
    first, last = events[0], events[-1]
    span = (
        f"La modification s’applique à {len(events)} occurrences, du "
        f"{first.starts_at.astimezone(PARIS):%d/%m/%Y} au {last.starts_at.astimezone(PARIS):%d/%m/%Y}. "
        "Détail sur la première :"
        if len(events) > 1
        else "La modification s’applique à une occurrence :"
    )
    previous = (before or {}).get(first.id)
    detail = (
        event_changes(db, previous, state(first), author(db, actor_id))
        if previous
        else event_card(db, state(first))
    )
    blocks = [Block(span, text_html(span)), detail]
    for user_id, send in recipients.items():
        notify(
            db,
            db.get_one(User, user_id),
            f"series:{first.series_id}:{first.id}:{first.version}",
            "event_changed",
            f"La série d’événements {first.title} a été modifiée",
            first.id,
            send,
            blocks=blocks,
        )
