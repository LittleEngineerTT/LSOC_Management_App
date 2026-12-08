from conftest import add_user, login
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_events import payload, setup_planning

from app.persistence.database import SessionFactory
from app.persistence.models import EmailJob, User
from app.services.notifications import admins, grouping


def categories(user: str) -> list[str | None]:
    with SessionFactory() as db:
        return list(db.scalars(select(EmailJob.category).where(EmailJob.user_id == user)))


def test_an_admin_chooses_the_subjects_received_by_email(admin: TestClient) -> None:
    add_user('quiet', ['admin'])
    quiet = login('quiet')
    assert quiet.get('/api/v1/auth/me').json()['admin_email_topics'] is None
    assert quiet.put('/api/v1/preferences', json={'admin_email_topics': ['unknown']}).status_code == 422
    chosen = quiet.put('/api/v1/preferences', json={'admin_email_topics': ['contact_request', 'change_request']})
    assert chosen.json()['admin_email_topics'] == ['contact_request', 'change_request']
    section, gym = setup_planning(admin)
    add_user('coach1', ['member', 'coach'])
    coach = login('coach1')
    event = admin.post('/api/v1/events', json=payload(section, gym, referent='coach1') | {'direct_edit': True}).json()['id']
    assert coach.patch(f'/api/v1/events/{event}', json={'base_version': 1, 'changes': {'title': 'Séance'}}).status_code == 200
    # Modification : visible dans l’application, sans e-mail.
    assert any(n['kind'] == 'event_changed' for n in quiet.get('/api/v1/notifications').json())
    assert categories('quiet') == []
    with SessionFactory.begin() as db:
        admins(db, 'contact:1', 'contact_request', 'Demande de contact')
    assert categories('quiet') == ['request']
    # Nul : de nouveau tous les sujets.
    assert quiet.put('/api/v1/preferences', json={'admin_email_topics': None}).json()['admin_email_topics'] is None
    assert coach.patch(f'/api/v1/events/{event}', json={'base_version': 2, 'changes': {'title': 'Stage'}}).status_code == 200
    assert sorted(str(item) for item in categories('quiet')) == ['changed', 'request']


def test_a_grouped_email_keeps_only_the_chosen_subjects(admin: TestClient) -> None:
    with SessionFactory.begin() as db:
        db.get_one(User, 'admin').admin_email_topics = ['capacity']
    with SessionFactory.begin() as db, grouping(db, 'sync', 'Calendrier'):
        admins(db, 'missing:1', 'ffvb_missing', 'Match absent')
        admins(db, 'capacity:1', 'capacity_conflict', 'Capacité dépassée')
    assert categories('admin') == ['capacity']


def test_an_admin_operation_is_not_reported_to_the_other_admins(admin: TestClient) -> None:
    add_user('second', ['admin'])
    add_user('coach1', ['member', 'coach'])
    second = login('second')

    def titles(client: TestClient) -> list[str]:
        return [n['title'].split(' : ')[0] for n in client.get('/api/v1/notifications').json()]

    section, gym = setup_planning(admin)
    slot = {'start': '2099-10-15T18:00:00+02:00', 'end': '2099-10-15T20:00:00+02:00'}
    event = admin.post('/api/v1/events', json=payload(section, gym, referent='coach1', courts=3, **slot)).json()['id']  # type: ignore[arg-type]
    assert admin.patch(f'/api/v1/events/{event}', json={'base_version': 1, 'changes': {'title': 'Séance'}}).status_code == 200
    # Dépassement forcé : choix d’un administrateur.
    assert admin.post('/api/v1/events?force=true', json=payload(section, gym, courts=1, **slot)).status_code == 201  # type: ignore[arg-type]
    assert titles(second) == []
    assert titles(login('coach1')) == ['Événement modifié']
    # Un conflit reste à traiter : tous les administrateurs le voient, pas sa levée par l’un d’eux.
    block = {'title': 'Travaux', 'gymnasium_id': gym, 'courts': 3, 'starts_at': slot['start'], 'ends_at': slot['end']}
    created = admin.post('/api/v1/availability-blocks', json=block)
    assert created.status_code == 201, created.text
    assert set(titles(second)) == {'Événement en conflit'}
    assert admin.delete(f"/api/v1/availability-blocks/{created.json()['id']}").status_code == 204
    assert 'Conflit levé' not in titles(second)
    assert 'Conflit levé' in titles(login('coach1'))
