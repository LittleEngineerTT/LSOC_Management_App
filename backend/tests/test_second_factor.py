import json
from datetime import timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.api import auth
from app.core.config import settings
from app.core.security import now
from app.integrations import sms
from app.integrations.sms import send as real_send
from app.main import app
from app.persistence.database import SessionFactory
from app.persistence.models import LoginSession, SmsChallenge, User
from conftest import OUTBOX, PASSWORD, PHONE, add_user, last_code, login, verify_sms


def password_step(identifier: str = 'member') -> tuple[TestClient, httpx.Response]:
    c = TestClient(app)
    response = c.post('/api/v1/auth/login', json={'username': identifier, 'password': PASSWORD})
    assert response.status_code == 200, response.text
    c.headers['X-CSRF-Token'] = response.json()['csrf_token']
    return c, response


def without_phone(identifier: str) -> None:
    with SessionFactory.begin() as db:
        user = db.get(User, identifier)
        assert user is not None
        user.phone = None


def allow_resend() -> None:
    with SessionFactory.begin() as db:
        for challenge in db.scalars(select(SmsChallenge)):
            challenge.sent_at = now() - timedelta(minutes=1)


def test_password_alone_opens_nothing(client: TestClient) -> None:
    add_user()
    c, response = password_step()
    assert response.json()['second_factor'] == {'mode': 'verify', 'phone_hint': '•• •• •• •• 78'}
    assert OUTBOX[-1][0] == PHONE and 'LSO Colombes Volley' in OUTBOX[-1][1]
    assert c.get('/api/v1/auth/me').status_code == 401
    assert c.get('/api/v1/unread').status_code == 401
    assert c.put('/api/v1/preferences', json={'followed_email': False}).status_code == 401
    # La déconnexion reste possible avant le code.
    assert c.post('/api/v1/auth/logout').status_code == 204
    with SessionFactory() as db:
        assert list(db.scalars(select(LoginSession))) == []


def test_code_opens_the_session_and_replaces_its_token(client: TestClient) -> None:
    add_user()
    c, response = password_step()
    before = c.cookies.get('lsoc_session')
    verified = c.post('/api/v1/auth/second-factor/verify', json={'code': last_code()})
    assert verified.status_code == 200, verified.text
    assert verified.json()['second_factor'] is None
    assert c.cookies.get('lsoc_session') != before
    c.headers['X-CSRF-Token'] = verified.json()['csrf_token']
    assert c.get('/api/v1/auth/me').json()['phone_hint'] == '•• •• •• •• 78'
    # L’ancien jeton (connu avant le code) ne sert plus.
    stale = TestClient(app, cookies={'lsoc_session': before})
    assert stale.get('/api/v1/auth/me').status_code == 401
    # Le code ne sert qu’une fois.
    assert c.post('/api/v1/auth/second-factor/verify', json={'code': last_code()}).status_code == 409
    with SessionFactory() as db:
        record = db.scalars(select(LoginSession)).one()
        assert record.verified and record.expires_at - now() > timedelta(days=29)


def test_wrong_codes_are_counted_then_a_new_code_is_needed(client: TestClient) -> None:
    add_user()
    c, _ = password_step()
    good = last_code()
    wrong = '000000' if good != '000000' else '111111'
    for left in [4, 3, 2, 1]:
        response = c.post('/api/v1/auth/second-factor/verify', json={'code': wrong})
        assert response.status_code == 400
        assert f'encore {left} essai' in response.json()['detail']
    assert 'Trop d’essais' in c.post('/api/v1/auth/second-factor/verify', json={'code': wrong}).json()['detail']
    # Même le bon code est refusé après 5 essais.
    assert c.post('/api/v1/auth/second-factor/verify', json={'code': good}).status_code == 400
    assert c.post('/api/v1/auth/second-factor/verify', json={'code': 'abcdef'}).status_code == 422
    # Renvoi : 30 s d’attente, puis un nouveau code remet les essais à zéro.
    assert c.post('/api/v1/auth/second-factor/resend').status_code == 429
    allow_resend()
    resent = c.post('/api/v1/auth/second-factor/resend')
    assert resent.status_code == 200, resent.text
    assert resent.json()['mode'] == 'verify'
    assert c.post('/api/v1/auth/second-factor/verify', json={'code': last_code()}).status_code == 200


def test_expired_code_is_refused(client: TestClient) -> None:
    add_user()
    c, _ = password_step()
    with SessionFactory.begin() as db:
        db.scalars(select(SmsChallenge)).one().expires_at = now() - timedelta(seconds=1)
    response = c.post('/api/v1/auth/second-factor/verify', json={'code': last_code()})
    assert response.status_code == 400 and 'expiré' in response.json()['detail']


def test_pending_session_expires_quickly(client: TestClient) -> None:
    add_user()
    password_step()
    with SessionFactory() as db:
        record = db.scalars(select(LoginSession)).one()
        assert not record.verified
        assert record.expires_at - now() <= timedelta(minutes=15)


def test_existing_account_without_phone_must_add_one(client: TestClient) -> None:
    add_user()
    without_phone('member')
    c, response = password_step()
    assert response.json()['second_factor'] == {'mode': 'enroll', 'phone_hint': None}
    assert OUTBOX == []
    assert c.post('/api/v1/auth/second-factor/resend').status_code == 409
    assert c.post('/api/v1/auth/second-factor/phone', json={'phone': '12'}).status_code == 422
    assert c.post('/api/v1/auth/second-factor/phone', json={'phone': '01 23'}).status_code == 422
    enrolled = c.post('/api/v1/auth/second-factor/phone', json={'phone': '06 11 22 33 44'})
    assert enrolled.status_code == 200, enrolled.text
    assert enrolled.json() == {'mode': 'enroll', 'phone_hint': '•• •• •• •• 44'}
    # Le numéro n’est enregistré qu’une fois le code saisi.
    with SessionFactory() as db:
        assert db.get(User, 'member').phone is None
    # Erreur de saisie : un autre numéro, après le délai de renvoi.
    allow_resend()
    assert c.post('/api/v1/auth/second-factor/phone', json={'phone': '+33 7 55 66 77 88'}).status_code == 200
    assert c.post('/api/v1/auth/second-factor/verify', json={'code': last_code('+33755667788')}).status_code == 200
    with SessionFactory() as db:
        assert db.get(User, 'member').phone == '+33755667788'
    # Connexion suivante : le code part directement au numéro enregistré.
    assert password_step()[1].json()['second_factor']['mode'] == 'verify'
    assert OUTBOX[-1][0] == '+33755667788'


def test_enrolled_account_cannot_swap_its_phone_at_login(client: TestClient) -> None:
    add_user()
    c, _ = password_step()
    assert c.post('/api/v1/auth/second-factor/phone', json={'phone': '0611223344'}).status_code == 409


def test_a_phone_can_serve_several_accounts(client: TestClient) -> None:
    add_user('parent')
    add_user('child')
    login('parent')
    login('child')
    with SessionFactory() as db:
        assert {u.phone for u in db.scalars(select(User).where(User.id.in_(['parent', 'child'])))} == {PHONE}


def test_admin_resets_a_lost_phone(admin: TestClient) -> None:
    add_user()
    member = login()
    assert admin.get('/api/v1/users/member').json()['sms_enrolled'] is True
    assert member.delete('/api/v1/users/member/phone').status_code == 403
    reset = admin.delete('/api/v1/users/member/phone')
    assert reset.status_code == 200 and reset.json()['sms_enrolled'] is False
    # Les sessions du compte sont fermées ; la connexion suivante demande un nouveau numéro.
    assert member.get('/api/v1/auth/me').status_code == 401
    c, response = password_step()
    assert response.json()['second_factor']['mode'] == 'enroll'
    verify_sms(c, response, phone='+33799999999')
    assert c.get('/api/v1/auth/me').status_code == 200


def test_admin_reset_closes_a_pending_login(admin: TestClient) -> None:
    add_user()
    c, _ = password_step()
    code = last_code()
    assert admin.delete('/api/v1/users/member/phone').status_code == 200
    assert c.post('/api/v1/auth/second-factor/verify', json={'code': code}).status_code == 401


def test_new_login_abandons_the_previous_pending_one(client: TestClient) -> None:
    add_user()
    first, _ = password_step()
    second, _ = password_step()
    assert first.post('/api/v1/auth/second-factor/verify', json={'code': last_code()}).status_code == 401
    assert second.post('/api/v1/auth/second-factor/verify', json={'code': last_code()}).status_code == 200


def test_sms_per_hour_are_capped(client: TestClient) -> None:
    add_user()
    for _ in range(auth.SMS_PER_HOUR):
        password_step()
    c = TestClient(app)
    response = c.post('/api/v1/auth/login', json={'username': 'member', 'password': PASSWORD})
    assert response.status_code == 429
    assert len(OUTBOX) == auth.SMS_PER_HOUR


def test_gateway_failure_at_login_can_be_retried(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    add_user()

    def down(to: str, text: str, reference: str) -> None:
        raise sms.SmsError('Passerelle SMS injoignable')

    monkeypatch.setattr(sms, 'send', down)
    c, response = password_step()
    assert response.json()['second_factor']['mode'] == 'verify'
    assert c.post('/api/v1/auth/second-factor/resend').status_code == 429
    allow_resend()
    assert c.post('/api/v1/auth/second-factor/resend').status_code == 503


def test_gateway_request(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[httpx.Request] = []

    def gateway(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if json.loads(request.content)['to'] == '+33600000000':
            return httpx.Response(422, json={'error': {'code': 'validation_failed', 'message': 'Invalid recipient'}})
        return httpx.Response(202, json={'id': '00000000-0000-0000-0000-000000000000', 'status': 'queued'})

    monkeypatch.setattr(sms, 'transport', httpx.MockTransport(gateway))
    monkeypatch.setattr(settings, 'sms_api_key', 'sgw_test')
    monkeypatch.setattr(settings, 'sms_url', 'https://sms.example.org/')
    real_send('+33612345678', 'Votre code est 123456', 'reference-1')
    request = seen[0]
    assert str(request.url) == 'https://sms.example.org/v1/messages'
    assert request.headers['Authorization'] == 'Bearer sgw_test'
    assert request.headers['Idempotency-Key'] == 'reference-1'
    assert json.loads(request.content) == {'to': '+33612345678', 'text': 'Votre code est 123456', 'client_ref': 'lsoc-2fa'}
    with pytest.raises(sms.InvalidNumber):
        real_send('+33600000000', 'Votre code est 123456', 'reference-2')
    monkeypatch.setattr(sms, 'transport', httpx.MockTransport(lambda request: httpx.Response(401)))
    with pytest.raises(sms.SmsError):
        real_send('+33612345678', 'Votre code est 123456', 'reference-3')


@pytest.mark.parametrize(
    ('raw', 'expected'),
    [
        ('06 12 34 56 78', '+33612345678'),
        ('06.12.34.56.78', '+33612345678'),
        ('+33 6 12 34 56 78', '+33612345678'),
        ('+33 (0)6 12 34 56 78', '+33612345678'),
        ('0033612345678', '+33612345678'),
        ('+32 470 12 34 56', '+32470123456'),
    ],
)
def test_phone_normalization(raw: str, expected: str) -> None:
    assert sms.normalize(raw) == expected


@pytest.mark.parametrize('raw', ['612345678', '+3361234567', '06 12 34 56', 'abc', '+0612345678'])
def test_invalid_phone_numbers(raw: str) -> None:
    with pytest.raises(sms.InvalidNumber):
        sms.normalize(raw)
