from collections.abc import Iterator
from datetime import timedelta
from typing import Annotated

from fastapi import Depends, HTTPException, Request, Response
from fastapi.security import APIKeyCookie
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import digest, now
from app.persistence.database import SessionFactory
from app.persistence.models import Assignment, LoginSession, Team, User, listed

session_cookie = APIKeyCookie(name="lsoc_session", auto_error=False)


def get_db() -> Iterator[Session]:
    with SessionFactory.begin() as db:
        yield db


DB = Annotated[Session, Depends(get_db, scope="function")]


def get[T](db: Session, model: type[T], identifier: str) -> T:
    value = db.get(model, identifier)
    if value is None:
        raise HTTPException(404, "Ressource introuvable")
    return value


# Le délai d’inactivité n’est repoussé qu’une fois par heure, pour éviter une écriture par requête.
SESSION_REFRESH = timedelta(hours=1)
# Rafraîchissements automatiques de l’interface : ils ne comptent pas comme une activité.
PASSIVE_PATHS = ("/api/v1/unread", "/api/v1/live")


def session_lifetime() -> timedelta:
    return timedelta(days=settings.session_idle_days)


def set_session_cookies(response: Response, raw: str, csrf: str) -> None:
    for name, value, httponly in (("lsoc_session", raw, True), ("lsoc_csrf", csrf, False)):
        response.set_cookie(
            name,
            value,
            httponly=httponly,
            secure=settings.cookie_secure,
            samesite="lax",
            max_age=int(session_lifetime().total_seconds()),
            path="/",
        )


def open_session(request: Request, db: Session, cookie: str | None) -> tuple[LoginSession, User]:
    """Session valide, code SMS saisi ou non ; vérifie le jeton CSRF des écritures."""
    record = db.get(LoginSession, digest(cookie)) if cookie else None
    if record is None or record.expires_at <= now():
        raise HTTPException(401, "Connexion requise")
    user = db.get(User, record.user_id)
    if user is None or not user.active:
        raise HTTPException(401, "Connexion requise")
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        supplied = request.headers.get("X-CSRF-Token", "")
        if not supplied or digest(supplied) != record.csrf_hash:
            raise HTTPException(403, "Jeton CSRF invalide")
    return record, user


def pending_session(
    request: Request, db: DB, cookie: Annotated[str | None, Depends(session_cookie)]
) -> tuple[LoginSession, User]:
    """Session dont le code SMS reste à saisir : seule la vérification lui est ouverte."""
    record, user = open_session(request, db, cookie)
    if record.verified:
        raise HTTPException(409, "Connexion déjà vérifiée")
    return record, user


Pending = Annotated[tuple[LoginSession, User], Depends(pending_session)]


def current_user(
    request: Request,
    response: Response,
    db: DB,
    cookie: Annotated[str | None, Depends(session_cookie)],
) -> User:
    record, user = open_session(request, db, cookie)
    # Mot de passe correct mais code SMS non saisi : l’application reste fermée.
    if not record.verified:
        raise HTTPException(401, "Connexion requise")
    deadline = now() + session_lifetime()
    if (
        cookie
        and request.url.path not in PASSIVE_PATHS
        and deadline - record.expires_at >= SESSION_REFRESH
    ):
        record.expires_at = deadline
        # Activité réelle : repousse aussi la purge des comptes inactifs.
        user.last_seen_at = now()
        csrf = request.cookies.get("lsoc_csrf", "")
        # Le cookie CSRF n’est renouvelé que s’il correspond bien à cette session.
        if csrf and digest(csrf) == record.csrf_hash:
            set_session_cookies(response, cookie, csrf)
    return user


Actor = Annotated[User, Depends(current_user)]


def admin_user(user: Actor) -> User:
    require_admin(user)
    return user


def require_admin(user: User) -> None:
    if "admin" not in user.roles:
        raise HTTPException(403, "Droit administrateur requis")


Admin = Annotated[User, Depends(admin_user)]


def coached_teams(db: Session, actor: User) -> set[str] | None:
    """Équipes du périmètre d’un coach ; None pour un administrateur (tout le club).

    Un coach voit, en lecture seule, les licences et les membres des équipes dont il est
    référent et de celles auxquelles il est rattaché comme coach.
    """
    if "admin" in actor.roles:
        return None
    if "coach" not in actor.roles:
        raise HTTPException(403, "Accès réservé aux administrateurs et aux coachs")
    referent = db.scalars(select(Team.id).where(listed(Team.referent_ids, actor.id)))
    coached = db.scalars(
        select(Assignment.team_id).where(Assignment.user_id == actor.id, Assignment.kind == "coach")
    )
    return set(referent) | set(coached)
