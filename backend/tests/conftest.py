import os
import re
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

os.environ.setdefault('LSOC_ENVIRONMENT', 'development')
os.environ.setdefault('LSOC_DATABASE_URL', 'postgresql+psycopg://lewis@127.0.0.1:55433/postgres')

from app.core.security import hash_password  # noqa: E402
from app.integrations import sms  # noqa: E402
from app.main import app  # noqa: E402
from app.persistence.database import SessionFactory, engine  # noqa: E402
from app.persistence.models import Base, Event, License, Team, User  # noqa: E402

PASSWORD = 'valid-password-12345'
PHONE = '+33612345678'
# SMS « envoyés » pendant le test : (destinataire, texte).
OUTBOX: list[tuple[str, str]] = []


@pytest.fixture(autouse=True)
def sms_outbox(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[tuple[str, str]]]:
    OUTBOX.clear()
    monkeypatch.setattr(sms, 'send', lambda to, text, reference: OUTBOX.append((to, text)))
    yield OUTBOX


def last_code(phone: str = PHONE) -> str:
    sent = [text for to, text in OUTBOX if to == phone]
    assert sent, f'Aucun SMS envoyé à {phone}'
    found = re.search(r'\b(\d{6})\b', sent[-1])
    assert found
    return found.group(1)


def verify_sms(c: TestClient, login_response: Any, phone: str = PHONE) -> Any:
    """Termine une connexion : saisit le code SMS (après avoir ajouté le numéro si besoin)."""
    c.headers['X-CSRF-Token'] = login_response.json()['csrf_token']
    if login_response.json()['second_factor']['mode'] == 'enroll':
        enrolled = c.post('/api/v1/auth/second-factor/phone', json={'phone': phone})
        assert enrolled.status_code == 200, enrolled.text
    response = c.post('/api/v1/auth/second-factor/verify', json={'code': last_code(phone)})
    assert response.status_code == 200, response.text
    c.headers['X-CSRF-Token'] = response.json()['csrf_token']
    return response


@pytest.fixture(autouse=True)
def database() -> Iterator[None]:
    if ':55433/' not in str(engine.url) and os.environ.get('LSOC_TEST_DATABASE_CONFIRMED') != 'yes':
        raise RuntimeError('Les tests effacent la base : utilisez une base dédiée et LSOC_TEST_DATABASE_CONFIRMED=yes')
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with SessionFactory.begin() as db:
        db.add(User(id='admin', username='admin', first_name='Admin', roles=['admin'], category='adult', email='admin@example.org', password_hash=hash_password(PASSWORD), active=True, phone=PHONE))
    yield


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(app) as value:
        yield value


@pytest.fixture
def admin(client: TestClient) -> TestClient:
    response = client.post('/api/v1/auth/login', json={'username': 'admin', 'password': PASSWORD})
    assert response.status_code == 200, response.text
    verify_sms(client, response)
    return client


def add_user(identifier: str = 'member', roles: list[str] | None = None, licensed: bool = True) -> None:
    # Directive du 11 octobre : l’identifiant d’un compte licencié est son numéro de licence.
    with SessionFactory.begin() as db:
        db.add(User(id=identifier, username=identifier, first_name=identifier, roles=roles or ['member'], category='M18', email=f'{identifier}@example.org', password_hash=hash_password(PASSWORD), active=True, phone=PHONE))
        if licensed:
            db.flush()
            db.add(License(user_id=identifier, number=identifier))


def relogin(c: TestClient, identifier: str = 'admin') -> None:
    """Reconnecte un client dont la session a été fermée (migration, réinitialisation…)."""
    response = c.post('/api/v1/auth/login', json={'username': identifier, 'password': PASSWORD})
    assert response.status_code == 200, response.text
    verify_sms(c, response)


def login(identifier: str = 'member') -> TestClient:
    c = TestClient(app)
    response = c.post('/api/v1/auth/login', json={'username': identifier, 'password': PASSWORD})
    assert response.status_code == 200, response.text
    verify_sms(c, response)
    return c


def record(model: type[Any], **where: Any) -> Any:
    with SessionFactory() as db:
        return db.scalar(select(model).filter_by(**where))


def grant_license(admin: TestClient, user_id: str) -> None:
    """Licence dont le numéro est l’identifiant actuel : le compte garde son identifiant."""
    response = admin.put(f'/api/v1/licenses/{user_id}', json={'status': 'in_progress', 'number': user_id})
    assert response.status_code == 200, response.text


def set_referents(model: type[Team] | type[Event], identifier: str, referents: list[str]) -> None:
    """Référents déjà en place, posés en base : la règle « coach ou admin » ne vaut qu’à l’ajout."""
    with SessionFactory.begin() as db:
        value = db.get(model, identifier)
        assert value is not None
        value.referent_ids = referents
