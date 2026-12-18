from fastapi.testclient import TestClient
from test_unavailability import BLOCK, payload

from test_events import setup_planning

GROUPS = '/api/v1/availability-block-groups'


def gym(admin: TestClient, name: str, capacity: int) -> str:
    response = admin.post('/api/v1/gymnasiums', json={'name': name, 'capacity': capacity})
    assert response.status_code == 201, response.text
    return response.json()['id']


def blocks(admin: TestClient) -> list[dict]:  # type: ignore[type-arg]
    return admin.get('/api/v1/availability-blocks').json()


def test_a_holiday_closes_several_whole_gyms_and_is_managed_as_one(admin: TestClient) -> None:
    section, first = setup_planning(admin, capacity=3)
    second, third = gym(admin, 'Gymnase B', 2), gym(admin, 'Gymnase C', 4)
    event = admin.post('/api/v1/events', json=payload(section, first)).json()
    # Jour férié : les trois gymnases entièrement fermés, chacun selon sa capacité.
    created = admin.post(GROUPS, json=BLOCK | {'title': 'Jour férié', 'gymnasium_ids': [first, second, third], 'whole_gym': True})
    assert created.status_code == 201, created.text
    group = {block['group_id'] for block in created.json()}
    assert len(group) == 1
    assert {(block['gymnasium_id'], block['courts'], block['whole_gym']) for block in blocks(admin)} == {(first, 3, True), (second, 2, True), (third, 4, True)}
    assert admin.get(f"/api/v1/events/{event['id']}").json()['conflict'] is True
    # Modifié d’un bloc : un gymnase retiré est libéré, ses événements sortent du conflit.
    [group_id] = group
    body = BLOCK | {'title': 'Pont', 'gymnasium_ids': [second, third], 'courts': 1}
    updated = admin.put(f'{GROUPS}/{group_id}', json=body)
    assert updated.status_code == 200, updated.text
    assert {(block['gymnasium_id'], block['title'], block['courts'], block['whole_gym']) for block in blocks(admin)} == {(second, 'Pont', 1, False), (third, 'Pont', 1, False)}
    assert admin.get(f"/api/v1/events/{event['id']}").json()['conflict'] is False
    # Un gymnase ajouté au groupe le rejoint.
    assert admin.put(f'{GROUPS}/{group_id}', json=body | {'gymnasium_ids': [first, second, third], 'whole_gym': True}).status_code == 200
    assert {block['group_id'] for block in blocks(admin)} == {group_id} and len(blocks(admin)) == 3
    assert admin.get(f"/api/v1/events/{event['id']}").json()['conflict'] is True
    # Supprimé d’un bloc : tous les gymnases libérés.
    assert admin.delete(f'{GROUPS}/{group_id}').status_code == 204
    assert blocks(admin) == []
    assert admin.get(f"/api/v1/events/{event['id']}").json()['conflict'] is False
    assert admin.delete(f'{GROUPS}/{group_id}').status_code == 404


def test_whole_gym_follows_the_capacity_and_courts_are_required_otherwise(admin: TestClient) -> None:
    _, first = setup_planning(admin, capacity=3)
    assert admin.post(GROUPS, json=BLOCK | {'gymnasium_ids': [first]}).status_code == 422
    assert admin.post(GROUPS, json=BLOCK | {'gymnasium_ids': []}).status_code == 422
    assert admin.post(GROUPS, json=BLOCK | {'gymnasium_ids': [first], 'whole_gym': True}).status_code == 201
    assert admin.put(f'/api/v1/gymnasiums/{first}', json={'name': 'Gymnase A', 'capacity': 5}).status_code == 200
    assert [block['courts'] for block in blocks(admin)] == [5]


def test_single_blocks_form_their_own_group(admin: TestClient) -> None:
    _, first = setup_planning(admin, capacity=3)
    single = admin.post('/api/v1/availability-blocks', json=BLOCK | {'gymnasium_id': first, 'courts': 2}).json()
    assert single['group_id'] and single['whole_gym'] is False
    assert admin.delete(f"{GROUPS}/{single['group_id']}").status_code == 204
    assert blocks(admin) == []
