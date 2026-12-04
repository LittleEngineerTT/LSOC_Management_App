from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.persistence.database import SessionFactory
from app.persistence.models import Assignment, Event, FFVBMatchState, FFVBSource, Section, Team
from conftest import add_user, login
from test_events import payload, setup_planning
from test_ffvb import configure, match_event, sync


def count(model: type) -> int:
    with SessionFactory() as db:
        return db.scalar(select(func.count()).select_from(model)) or 0


def assign(user: str, team: str) -> None:
    with SessionFactory.begin() as db:
        db.add(Assignment(user_id=user, team_id=team, kind='player'))


def test_deleting_a_team_deletes_its_events_sources_and_members(admin: TestClient) -> None:
    source, section, gym = configure(admin)
    sync(source)
    team = admin.get('/api/v1/teams').json()[0]['id']
    other = admin.post('/api/v1/teams', json={'name': 'Loisir 2', 'section_id': section}).json()['id']
    match = match_event('BRC007')
    # Organisé par l’équipe seule : supprimé ; partagé avec une autre équipe : conservé sans elle.
    own = admin.post('/api/v1/events', json=payload(section, gym, courts=1) | {'team_ids': [team]}).json()
    shared = admin.post('/api/v1/events', json=payload(section, gym, start='2026-10-16T18:00:00+02:00', end='2026-10-16T20:00:00+02:00', courts=1) | {'team_ids': [team, other]}).json()
    # Une séance de la section sans équipe organisatrice ne dépend pas de l’équipe.
    section_only = admin.post('/api/v1/events', json=payload(section, gym, start='2026-10-17T18:00:00+02:00', end='2026-10-17T20:00:00+02:00', courts=1)).json()
    add_user()
    assign('member', team)
    member = login()
    assert member.get(f'/api/v1/teams/{team}/deletion').status_code == 403
    impact = admin.get(f'/api/v1/teams/{team}/deletion')
    assert impact.status_code == 200, impact.text
    matches = impact.json()['matches']
    assert matches > 0
    assert impact.json() == {'teams': ['LSO COLOMBES'], 'events': matches + 1, 'matches': matches, 'sources': 1, 'detached': 1, 'assignments': 1, 'requests': 0}
    assert member.delete(f'/api/v1/teams/{team}').status_code == 403
    assert admin.delete(f'/api/v1/teams/{team}').status_code == 204
    assert (count(FFVBSource), count(FFVBMatchState), count(Assignment)) == (0, 0, 0)
    for event in (own['id'], match.id):
        assert admin.get(f'/api/v1/events/{event}').status_code == 404
    kept = admin.get(f"/api/v1/events/{shared['id']}").json()
    assert kept['team_ids'] == [other] and kept['version'] == shared['version'] + 1
    assert admin.get(f"/api/v1/events/{section_only['id']}").status_code == 200
    assert [item['id'] for item in admin.get('/api/v1/teams').json()] == [other]
    assert admin.delete(f'/api/v1/teams/{team}').status_code == 404


def test_deleting_a_section_deletes_its_teams_events_and_openings(admin: TestClient) -> None:
    section, gym = setup_planning(admin)
    other = admin.post('/api/v1/sections', json={'name': 'Compétition'}).json()['id']
    team = admin.post('/api/v1/teams', json={'name': 'Loisir 1', 'section_id': section}).json()['id']
    kept_team = admin.post('/api/v1/teams', json={'name': 'Compét 1', 'section_id': other}).json()['id']
    own = admin.post('/api/v1/events', json=payload(section, gym, courts=1)).json()
    by_team = admin.post('/api/v1/events', json=payload(section, gym, start='2026-10-16T18:00:00+02:00', end='2026-10-16T20:00:00+02:00', courts=1) | {'section_ids': [], 'team_ids': [team]}).json()
    # Séance de l’autre section ouverte aux inscriptions de la section supprimée.
    opened = admin.post('/api/v1/events', json=payload(other, gym, start='2026-10-17T18:00:00+02:00', end='2026-10-17T20:00:00+02:00', courts=1) | {'registration_section_ids': [section, other], 'registration_limit': 4}).json()
    assert opened.get('id'), opened
    impact = admin.get(f'/api/v1/sections/{section}/deletion').json()
    assert impact == {'teams': ['Loisir 1'], 'events': 2, 'matches': 0, 'sources': 0, 'detached': 1, 'assignments': 0, 'requests': 0}
    assert admin.delete(f'/api/v1/sections/{section}').status_code == 204
    for event in (own['id'], by_team['id']):
        assert admin.get(f'/api/v1/events/{event}').status_code == 404
    assert admin.get(f"/api/v1/events/{opened['id']}").json()['registration_section_ids'] == [other]
    with SessionFactory() as db:
        assert db.get(Section, section) is None and db.get(Team, team) is None
        assert db.get(Team, kept_team) is not None
        assert db.scalar(select(func.count()).select_from(Event)) == 1
