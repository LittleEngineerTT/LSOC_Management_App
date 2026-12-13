from fastapi.testclient import TestClient
from sqlalchemy import select
from test_ffvb import configure, sync
from test_ffvb_standings import FIXTURES, PLAYED

from app.persistence.database import SessionFactory
from app.persistence.models import FFVBMatchState, FFVBSource


def source_body(team: str, pool: str, season: str = '2026/2027', entity: str = 'PTIDF92', name: str = 'LSO COLOMBES') -> dict[str, str]:
    return {'team_id': team, 'season': season, 'entity': entity, 'pool': pool, 'team_number': '6', 'team_name': name, 'club_code': '0926620'}


def team_of(source_id: str) -> str:
    with SessionFactory() as db:
        source = db.get(FFVBSource, source_id)
        assert source is not None
        return source.team_id


def test_a_team_can_follow_several_competitions_the_same_season(admin: TestClient) -> None:
    first, _, _ = configure(admin)
    team = team_of(first)
    # Une seconde compétition la même saison : autre source de la même équipe.
    cup = admin.post('/api/v1/ffvb/sources', json=source_body(team, '2MC', entity='LIIDF', name='LSO COLOMBES 1'))
    assert cup.status_code == 201, cup.text
    # Mais jamais deux fois la même poule.
    duplicate = admin.post('/api/v1/ffvb/sources', json=source_body(team, 'BRC'))
    assert duplicate.status_code == 409
    assert 'poule' in duplicate.json()['detail']
    sync(first, PLAYED)
    sync(cup.json()['id'], FIXTURES.joinpath('ffvb-liidf-2mc.html').read_bytes())
    with SessionFactory() as db:
        sources = {state.source_id for state in db.scalars(select(FFVBMatchState))}
    assert sources == {first, cup.json()['id']}
    # Un classement par compétition de l’équipe.
    standings = admin.get('/api/v1/ffvb/standings').json()
    assert [(item['team_id'], item['pool']) for item in standings] == [(team, '2MC'), (team, 'BRC')]
    assert all(item['rows'] for item in standings)
    # Intitulé FFVB de chaque compétition, pour la nommer dans l’administration.
    titles = {item['pool']: item['standings_title'] for item in admin.get('/api/v1/ffvb/sources').json()}
    assert titles == {'BRC': 'BRC - LOISIR MIXTE BRONZE POULE C', '2MC': standings[0]['title']}
    assert titles['2MC']


def test_standings_keep_only_the_latest_season_of_a_team(admin: TestClient) -> None:
    first, _, _ = configure(admin)
    team = team_of(first)
    assert admin.post('/api/v1/ffvb/sources', json=source_body(team, 'BRC', '2025/2026')).status_code == 201
    assert admin.post('/api/v1/ffvb/sources', json=source_body(team, 'CDF')).status_code == 201
    standings = admin.get('/api/v1/ffvb/standings').json()
    assert [(item['season'], item['pool']) for item in standings] == [('2026/2027', 'BRC'), ('2026/2027', 'CDF')]
