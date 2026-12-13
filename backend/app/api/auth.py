import logging
import secrets
from datetime import timedelta
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy import case, delete, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.api.common import (
    DB,
    Actor,
    Pending,
    open_session,
    session_cookie,
    session_lifetime,
    set_session_cookies,
)
from app.api.schemas import (
    ActivateInput,
    CodeInput,
    LoginInput,
    LoginView,
    MeView,
    PhoneInput,
    ResetInput,
    SecondFactorView,
    Status,
)
from app.core.config import settings
from app.core.security import digest, hash_password, mask_phone, now, token, verify_password
from app.integrations import sms
from app.persistence.database import SessionFactory
from app.persistence.models import AuthToken, LoginSession, RateBucket, SmsChallenge, User

log = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["Authentification"])


def rate_limit(request: Request) -> None:
    key = digest(
        settings.secret_key
        + request.url.path
        + (request.client.host if request.client else "unknown")
    )
    current = now()
    with SessionFactory.begin() as db:
        statement = insert(RateBucket).values(
            key=key, count=1, expires_at=current + timedelta(minutes=15)
        )
        count_statement = statement.on_conflict_do_update(
            index_elements=[RateBucket.key],
            set_={
                "count": case((RateBucket.expires_at <= current, 1), else_=RateBucket.count + 1),
                "expires_at": case(
                    (RateBucket.expires_at <= current, current + timedelta(minutes=15)),
                    else_=RateBucket.expires_at,
                ),
            },
        ).returning(RateBucket.count)
        count = db.scalar(count_statement)
    if count is not None and count > 30:
        raise HTTPException(
            429, "Trop de tentatives, réessayez plus tard", headers={"Retry-After": "900"}
        )


def lock_auth(db: Session) -> None:
    db.execute(text("SELECT pg_advisory_xact_lock(781013)"))


def issue_token(db: Session, user: User, purpose: str, hours: int) -> str:
    lock_auth(db)
    db.execute(delete(AuthToken).where(AuthToken.user_id == user.id, AuthToken.purpose == purpose))
    value = token()
    db.add(
        AuthToken(
            hash=digest(value),
            user_id=user.id,
            purpose=purpose,
            expires_at=now() + timedelta(hours=hours),
        )
    )
    return value


def consume(db: Session, raw: str, purpose: str) -> User:
    lock_auth(db)
    item = db.scalar(
        select(AuthToken)
        .where(AuthToken.hash == digest(raw), AuthToken.purpose == purpose)
        .with_for_update()
    )
    if item is None or item.expires_at <= now():
        raise HTTPException(400, "Lien invalide ou expiré")
    user = db.get(User, item.user_id)
    if user is None:
        raise HTTPException(400, "Lien invalide ou expiré")
    db.delete(item)
    db.flush()
    return user


@router.post("/activate", response_model=Status, dependencies=[Depends(rate_limit)])
def activate(body: ActivateInput, db: DB) -> Status:
    user = consume(db, body.token, "invitation")
    if user.active:
        raise HTTPException(400, "Compte déjà actif")
    if db.scalar(select(User.id).where(User.username == body.username, User.id != user.id)):
        raise HTTPException(409, "Cet identifiant est déjà utilisé")
    user.username = body.username
    user.password_hash = hash_password(body.password)
    user.active = True
    return Status(message="Compte activé")


# Code SMS de connexion : 6 chiffres, valable 10 minutes, 5 essais. Un nouveau code (30 s
# d’attente entre deux) remplace le précédent ; 5 envois au plus par connexion et 10 SMS par
# heure et par compte, pour ménager le modem de la passerelle.
CODE_MINUTES = 10
CODE_ATTEMPTS = 5
CODE_SENDS = 5
RESEND_SECONDS = 30
SMS_PER_HOUR = 10
# Session dont le code reste à saisir : elle expire vite.
PENDING_MINUTES = 15


def sms_quota(db: Session, user: User) -> None:
    key = digest(settings.secret_key + "sms" + user.id)
    current = now()
    statement = insert(RateBucket).values(key=key, count=1, expires_at=current + timedelta(hours=1))
    count = db.scalar(
        statement.on_conflict_do_update(
            index_elements=[RateBucket.key],
            set_={
                "count": case((RateBucket.expires_at <= current, 1), else_=RateBucket.count + 1),
                "expires_at": case(
                    (RateBucket.expires_at <= current, current + timedelta(hours=1)),
                    else_=RateBucket.expires_at,
                ),
            },
        ).returning(RateBucket.count)
    )
    if count is not None and count > SMS_PER_HOUR:
        raise HTTPException(
            429,
            "Trop de SMS envoyés pour ce compte : réessayez dans une heure",
            headers={"Retry-After": "3600"},
        )


def code_hash(session_hash: str, code: str) -> str:
    return digest(f"{settings.secret_key}:{session_hash}:{code}")


def issue_code(db: Session, record: LoginSession, user: User, phone: str) -> str:
    """Nouveau code pour la session, adressé à `phone` ; remplace le précédent."""
    sms_quota(db, user)
    code = f"{secrets.randbelow(1_000_000):06d}"
    challenge = db.get(SmsChallenge, record.hash, with_for_update=True)
    if challenge is None:
        challenge = SmsChallenge(session_hash=record.hash, sends=0)
        db.add(challenge)
    elif challenge.sends >= CODE_SENDS:
        raise HTTPException(429, "Trop de codes demandés : reconnectez-vous")
    elif now() - challenge.sent_at < timedelta(seconds=RESEND_SECONDS):
        raise HTTPException(
            429,
            "Patientez quelques secondes avant de demander un nouveau code",
            headers={"Retry-After": str(RESEND_SECONDS)},
        )
    challenge.phone = phone
    challenge.code_hash = code_hash(record.hash, code)
    challenge.expires_at = now() + timedelta(minutes=CODE_MINUTES)
    challenge.attempts = 0
    challenge.sends += 1
    challenge.sent_at = now()
    return code


def sms_text(code: str) -> str:
    return (
        f"LSO Colombes Volley : votre code de connexion est {code}. "
        f"Valable {CODE_MINUTES} minutes. Ne le communiquez à personne."
    )


def deliver(phone: str, code: str) -> None:
    sms.send(phone, sms_text(code), str(uuid4()))


def deliver_later(phone: str, code: str) -> None:
    """Envoi après la réponse ; un échec se rattrape avec « Renvoyer le code »."""
    try:
        deliver(phone, code)
    except sms.SmsError as error:
        log.warning("Code de connexion non envoyé : %s", error)


def send_now(phone: str, code: str) -> None:
    try:
        deliver(phone, code)
    except sms.InvalidNumber as error:
        raise HTTPException(422, str(error)) from error
    except sms.SmsError as error:
        raise HTTPException(503, "Envoi du SMS impossible pour le moment, réessayez") from error


def open_login_session(
    db: Session, user: User, response: Response, verified: bool
) -> tuple[LoginSession, str]:
    """Nouvelle session et son jeton CSRF."""
    raw, csrf = token(), token()
    lifetime = session_lifetime() if verified else timedelta(minutes=PENDING_MINUTES)
    record = LoginSession(
        hash=digest(raw),
        user_id=user.id,
        csrf_hash=digest(csrf),
        expires_at=now() + lifetime,
        verified=verified,
    )
    db.add(record)
    set_session_cookies(response, raw, csrf)
    return record, csrf


@router.post("/login", response_model=LoginView, dependencies=[Depends(rate_limit)])
def login(body: LoginInput, response: Response, background: BackgroundTasks, db: DB) -> LoginView:
    # Argon2 est volontairement lent : le mot de passe est vérifié hors du verrou global, sinon
    # toutes les connexions du site passeraient une par une.
    user = db.scalar(select(User).where(User.username == body.username))
    verified = user.password_hash if user else None
    valid = verify_password(body.password, verified)
    if not valid or user is None or not user.active:
        raise HTTPException(401, "Identifiants invalides")
    # Verrou bref, puis relecture : une réinitialisation, un changement d’identifiant ou un
    # effacement concurrent ne doit pas laisser naître une session avec l’ancien mot de passe.
    lock_auth(db)
    db.refresh(user)
    if not user.active or user.password_hash != verified or user.username != body.username:
        raise HTTPException(401, "Identifiants invalides")
    # Le mot de passe ne suffit pas : la session attend le code SMS. Une connexion précédente
    # restée à cette étape est abandonnée.
    db.execute(
        delete(LoginSession).where(
            LoginSession.user_id == user.id, LoginSession.verified.is_(False)
        )
    )
    record, csrf = open_login_session(db, user, response, verified=False)
    second = SecondFactorView(mode="enroll")
    if user.phone:
        db.flush()
        code = issue_code(db, record, user, user.phone)
        background.add_task(deliver_later, user.phone, code)
        second = SecondFactorView(mode="verify", phone_hint=mask_phone(user.phone))
    return LoginView(user=MeView.model_validate(user), csrf_token=csrf, second_factor=second)


@router.post(
    "/second-factor/phone", response_model=SecondFactorView, dependencies=[Depends(rate_limit)]
)
def enroll_phone(body: PhoneInput, session: Pending, db: DB) -> SecondFactorView:
    """Premier numéro du compte : un code lui est envoyé ; il est enregistré une fois saisi."""
    record, user = session
    if user.phone:
        raise HTTPException(409, "Ce compte a déjà un numéro : saisissez le code reçu")
    try:
        phone = sms.normalize(body.phone)
    except sms.InvalidNumber as error:
        raise HTTPException(422, str(error)) from error
    send_now(phone, issue_code(db, record, user, phone))
    return SecondFactorView(mode="enroll", phone_hint=mask_phone(phone))


@router.post(
    "/second-factor/resend", response_model=SecondFactorView, dependencies=[Depends(rate_limit)]
)
def resend_code(session: Pending, db: DB) -> SecondFactorView:
    record, user = session
    challenge = db.get(SmsChallenge, record.hash)
    phone = user.phone or (challenge.phone if challenge else None)
    if phone is None:
        raise HTTPException(409, "Saisissez d’abord votre numéro de téléphone")
    send_now(phone, issue_code(db, record, user, phone))
    return SecondFactorView(mode="verify" if user.phone else "enroll", phone_hint=mask_phone(phone))


@router.post(
    "/second-factor/verify",
    response_model=LoginView,
    responses={400: {"description": "Code incorrect ou expiré"}},
    dependencies=[Depends(rate_limit)],
)
def verify_code(
    body: CodeInput, session: Pending, response: Response, db: DB
) -> LoginView | JSONResponse:
    record, user = session
    # Sérialisé avec la réinitialisation du numéro par un administrateur, qui ferme les sessions.
    lock_auth(db)
    challenge = db.get(SmsChallenge, record.hash, with_for_update=True, populate_existing=True)
    if challenge is None or db.get(LoginSession, record.hash, populate_existing=True) is None:
        raise HTTPException(400, "Aucun code en attente : demandez-en un nouveau")
    if challenge.expires_at <= now():
        raise HTTPException(400, "Ce code a expiré : demandez-en un nouveau")
    if challenge.attempts >= CODE_ATTEMPTS:
        raise HTTPException(400, "Trop d’essais : demandez un nouveau code")
    if not secrets.compare_digest(challenge.code_hash, code_hash(record.hash, body.code)):
        # Réponse et non exception : l’essai compté doit être enregistré.
        challenge.attempts += 1
        left = CODE_ATTEMPTS - challenge.attempts
        message = (
            f"Code incorrect : encore {left} essai{'s' if left > 1 else ''}"
            if left
            else "Code incorrect. Trop d’essais : demandez un nouveau code"
        )
        return JSONResponse(status_code=400, content={"detail": message})
    # Numéro ajouté : il devient celui du compte.
    user.phone = challenge.phone
    user.last_seen_at = now()
    # Nouvelle session vérifiée : le jeton connu avant le code ne sert plus.
    db.delete(challenge)
    db.delete(record)
    db.flush()
    _, csrf = open_login_session(db, user, response, verified=True)
    return LoginView(user=MeView.model_validate(user), csrf_token=csrf)


@router.get("/me", response_model=MeView)
def me(user: Actor) -> User:
    return user


@router.post("/logout", status_code=204)
def logout(
    request: Request,
    db: DB,
    response: Response,
    cookie: Annotated[str | None, Depends(session_cookie)],
) -> None:
    # Possible aussi avant la saisie du code SMS.
    open_session(request, db, cookie)
    if cookie:
        db.execute(delete(LoginSession).where(LoginSession.hash == digest(cookie)))
    response.delete_cookie("lsoc_session", path="/")
    response.delete_cookie("lsoc_csrf", path="/")


@router.post("/reset-password", response_model=Status, dependencies=[Depends(rate_limit)])
def reset_password(body: ResetInput, db: DB) -> Status:
    user = consume(db, body.token, "recovery")
    if not user.active:
        raise HTTPException(400, "Compte inactif")
    user.password_hash = hash_password(body.password)
    db.execute(delete(LoginSession).where(LoginSession.user_id == user.id))
    return Status(message="Mot de passe modifié")
