from datetime import datetime

from conftest import add_user, login
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_events import payload, setup_planning

from app.persistence.database import SessionFactory
from app.persistence.models import EmailJob, Event, EventRevision, Notification

PERIOD = {'starts_on': '2099-10-12', 'ends_on': '2099-10-18'}


def at(hour: int, day: str = '2099-10-15') -> str:
    return f'{day}T{hour:02d}:00:00+02:00'


def draft(admin: TestClient, title: str = 'Gymnase en travaux') -> str:
    response = admin.post('/api/v1/drafts', json={'title': title, **PERIOD})
    assert response.status_code == 201, response.text
    return response.json()['id']


def follower_notifications() -> list[str]:
    with SessionFactory() as db:
        return [n.kind for n in db.scalars(select(Notification).where(Notification.user_id == 'member'))]


def counts() -> tuple[int, int]:
    with SessionFactory() as db:
        return len(db.scalars(select(EventRevision)).all()), len(db.scalars(select(EmailJob)).all())


def test_drafts_are_for_admins_and_need_a_title(admin: TestClient) -> None:
    add_user()
    assert login().get('/api/v1/drafts').status_code == 403
    assert admin.post('/api/v1/drafts', json={'title': '', **PERIOD}).status_code == 422
    assert admin.post('/api/v1/drafts', json={'title': 'Inversé', 'starts_on': '2099-10-18', 'ends_on': '2099-10-12'}).status_code == 422
    identifier = draft(admin)
    listed = admin.get('/api/v1/drafts').json()
    assert [(item['id'], item['title'], item['changes'], item['merged_at']) for item in listed] == [(identifier, 'Gymnase en travaux', 0, None)]


def test_a_draft_changes_nothing_until_merged_then_notifies_once(admin: TestClient) -> None:
    section, gym = setup_planning(admin, capacity=3)
    event = admin.post('/api/v1/events', json=payload(section, gym, start=at(18), end=at(20))).json()
    gone = admin.post('/api/v1/events', json=payload(section, gym, start=at(10, '2099-10-16'), end=at(12, '2099-10-16'))).json()
    add_user()
    assert login().post(f"/api/v1/events/{event['id']}/follow").status_code == 201
    before = counts()
    identifier = draft(admin)
    base = f'/api/v1/drafts/{identifier}'
    # Retouché trois fois dans le brouillon.
    for title in ('Séance A', 'Séance B', 'Séance déplacée'):
        assert admin.patch(f"{base}/events/{event['id']}", json={'base_version': 1, 'changes': {'title': title}}).status_code == 200
    moved = admin.patch(f"{base}/events/{event['id']}", json={'base_version': 1, 'changes': {'starts_at': at(19), 'ends_at': at(21)}})
    assert moved.status_code == 200, moved.text
    created = admin.post(f'{base}/events', json=payload(section, gym, start=at(9, '2099-10-17'), end=at(11, '2099-10-17'))).json()
    assert created['id'].startswith('draft-')
    assert admin.delete(f"{base}/events/{gone['id']}").status_code == 204
    # Le brouillon voit ses modifications par-dessus le vrai planning…
    window = {'starts_at': at(0, '2099-10-12'), 'ends_at': at(23, '2099-10-18')}
    seen = {item['id']: item for item in admin.get(f'{base}/events', params=window).json()}
    assert seen[event['id']]['title'] == 'Séance déplacée'
    assert created['id'] in seen and gone['id'] not in seen
    # … sans que le vrai planning, l’historique, les notifications ou les e-mails bougent.
    real = {item['id']: item for item in admin.get('/api/v1/events', params=window).json()}
    assert real[event['id']]['title'] == 'Entraînement' and gone['id'] in real and created['id'] not in real
    assert counts() == before and follower_notifications() == []
    summary = admin.get(f'{base}/changes').json()
    assert sorted(item['action'] for item in summary) == ['create', 'delete', 'update']
    assert next(item for item in summary if item['action'] == 'update')['fields'] == ['ends_at', 'starts_at', 'title']
    # Fusion : chaque événement appliqué une fois, une seule notification au suiveur.
    merged = admin.post(f'{base}/merge', json={})
    assert merged.status_code == 200, merged.text
    assert merged.json()['merged_at'] is not None and merged.json()['merged_by_name'] == 'Admin'
    assert sorted(item['action'] for item in merged.json()['merge_summary']) == ['create', 'delete', 'update']
    current = admin.get(f"/api/v1/events/{event['id']}").json()
    assert (current['title'], current['version']) == ('Séance déplacée', 2)
    assert follower_notifications() == ['event_changed']
    with SessionFactory() as db:
        assert db.get(Event, gone['id']) is None
        assert db.scalars(select(Event).where(Event.title == 'Entraînement', Event.starts_at == datetime.fromisoformat(at(9, '2099-10-17')))).one()
        assert [r.action for r in db.scalars(select(EventRevision).where(EventRevision.event_id == event['id']).order_by(EventRevision.created_at))] == ['create', 'update']
    # Archivé : en lecture seule.
    assert admin.patch(f"{base}/events/{event['id']}", json={'base_version': 2, 'changes': {'title': 'Encore'}}).status_code == 409
    assert admin.post(f'{base}/merge', json={}).status_code == 409


def test_merge_is_refused_as_a_whole_when_the_real_planning_moved(admin: TestClient) -> None:
    section, gym = setup_planning(admin, capacity=3)
    event = admin.post('/api/v1/events', json=payload(section, gym, start=at(18), end=at(20))).json()
    other = admin.post('/api/v1/events', json=payload(section, gym, start=at(10), end=at(12))).json()
    base = f'/api/v1/drafts/{draft(admin)}'
    admin.patch(f"{base}/events/{event['id']}", json={'base_version': 1, 'changes': {'title': 'Brouillon'}})
    admin.patch(f"{base}/events/{other['id']}", json={'base_version': 1, 'changes': {'title': 'Autre brouillon'}})
    # Modifié entre-temps dans le vrai planning.
    assert admin.patch(f"/api/v1/events/{event['id']}", json={'base_version': 1, 'changes': {'title': 'Réel'}}).status_code == 200
    assert admin.get(base).json()['stale'] == 1
    refused = admin.post(f'{base}/merge', json={})
    assert refused.status_code == 409
    assert [p['event_id'] for p in refused.json()['detail']['problems']] == [event['id']]
    # Rien n’est appliqué, pas même l’autre événement.
    assert admin.get(f"/api/v1/events/{other['id']}").json()['title'] == 'Entraînement'
    # Revenir à la version réelle de cet événement débloque la fusion.
    assert admin.post(f"{base}/events/{event['id']}/revert").status_code == 204
    assert admin.post(f'{base}/merge', json={}).status_code == 200
    assert admin.get(f"/api/v1/events/{other['id']}").json()['title'] == 'Autre brouillon'


def test_capacity_is_checked_on_the_final_planning_and_can_be_forced(admin: TestClient) -> None:
    section, gym = setup_planning(admin, capacity=3)
    morning = admin.post('/api/v1/events', json=payload(section, gym, start=at(9), end=at(11), courts=3)).json()
    evening = admin.post('/api/v1/events', json=payload(section, gym, start=at(18), end=at(20), courts=3)).json()
    base = f'/api/v1/drafts/{draft(admin)}'
    # Échange des deux créneaux : l’état intermédiaire déborde, pas le planning final.
    admin.patch(f"{base}/events/{morning['id']}", json={'base_version': 1, 'changes': {'starts_at': at(18), 'ends_at': at(20)}})
    admin.patch(f"{base}/events/{evening['id']}", json={'base_version': 1, 'changes': {'starts_at': at(9), 'ends_at': at(11)}})
    window = {'starts_at': at(17), 'ends_at': at(21)}
    segments = admin.get(f"{base}/gymnasiums/{gym}/availability", params=window).json()['segments']
    assert max(segment['occupied'] for segment in segments) == 3
    assert admin.post(f'{base}/merge', json={}).status_code == 200
    assert admin.get(f"/api/v1/events/{morning['id']}").json()['starts_at'].startswith('2099-10-15T16:00')
    # Un dépassement réel refuse la fusion, sauf forcé : l’événement passe alors en conflit.
    base = f'/api/v1/drafts/{draft(admin, "Tournoi")}'
    extra = admin.post(f'{base}/events', json=payload(section, gym, start=at(19), end=at(21))).json()
    assert any(segment['excess'] > 0 for segment in admin.get(f"{base}/gymnasiums/{gym}/availability", params=window).json()['segments'])
    refused = admin.post(f'{base}/merge', json={})
    assert refused.status_code == 409
    assert 'Capacité' in refused.json()['detail']['problems'][0]['message']
    with SessionFactory() as db:
        assert db.scalars(select(Event).where(Event.starts_at == datetime.fromisoformat(at(19)))).all() == []
    assert admin.post(f'{base}/merge', json={'force': True}).status_code == 200
    with SessionFactory() as db:
        assert db.scalars(select(Event).where(Event.starts_at == datetime.fromisoformat(at(19)))).one().overbooked is True
    assert extra['id'].startswith('draft-')


def test_series_and_period_in_a_draft(admin: TestClient) -> None:
    section, gym = setup_planning(admin, capacity=3)
    base = f'/api/v1/drafts/{draft(admin)}'
    # Hors de la période du brouillon : refusé.
    assert admin.post(f'{base}/events', json=payload(section, gym, start=at(18, '2099-10-20'), end=at(20, '2099-10-20'))).status_code == 422
    # Série : ses occurrences de la période seulement (lundi et jeudi, du 12 au 18).
    series = admin.post(f'{base}/series', json={'event': payload(section, gym, start=at(18, '2099-10-12'), end=at(20, '2099-10-12')), 'until': '2099-12-31', 'weekdays': [0, 3]})
    assert series.status_code == 201, series.text
    occurrences = series.json()
    assert [item['starts_at'][:10] for item in occurrences] == ['2099-10-12', '2099-10-15']
    assert len({item['series_id'] for item in occurrences}) == 1
    # Modifier la série depuis la première occurrence décale toutes les suivantes.
    first = occurrences[0]
    changed = admin.patch(f"{base}/series/{first['series_id']}", json={'base_version': 1, 'from_event_id': first['id'], 'changes': {'title': 'Séance du soir', 'starts_at': at(19, '2099-10-12'), 'ends_at': at(21, '2099-10-12')}})
    assert changed.status_code == 200, changed.text
    assert [(item['title'], item['starts_at'][11:16]) for item in changed.json()] == [('Séance du soir', '17:00'), ('Séance du soir', '17:00')]
    assert admin.post(f'{base}/merge', json={}).status_code == 200
    with SessionFactory() as db:
        created = db.scalars(select(Event).where(Event.title == 'Séance du soir')).all()
        assert len(created) == 2 and len({event.series_id for event in created}) == 1 and created[0].series_id
