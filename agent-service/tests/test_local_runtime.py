from concurrent.futures import ThreadPoolExecutor

import httpx
from fastapi.testclient import TestClient

import local_runtime as runtime


def session(root):
    return TestClient(runtime.create_app(root / 'desktop.db', 'test-session'),
                      client=('127.0.0.1', 5000), base_url='http://127.0.0.1',
                      headers={'Authorization': 'Bearer test-session'})


def thread(client):
    crew = [client.post('/local/v1/teammates', json={'name': name, 'role': 'Tester'}).json()
            for name in ('Alex', 'Ivy')]
    response = client.post('/local/v1/threads', json={'title': 'Review', 'teammate_ids': [p['id'] for p in crew]})
    assert response.json()['kind'] == 'group'
    return '/local/v1/threads/' + response.json()['id'] + '/messages'


def test_local_restart(tmp_path, monkeypatch):
    monkeypatch.delenv('TL_LOCAL_MODEL_URL', raising=False)
    with session(tmp_path) as client:
        assert client.get('/local/v1/threads', headers={'Authorization': ''}).status_code == 401
        assert client.get('/').status_code == 200
        path = thread(client)
        body = {'text': 'saved', 'client_id': 'id'}
        with ThreadPoolExecutor(max_workers=4) as pool:
            responses = list(pool.map(lambda _: client.post(path, json=body).json(), range(20)))
        assert len({r['message']['id'] for r in responses}) == 1
        assert responses[0]['provider_status'] == 'disabled'
    with session(tmp_path) as client:
        assert len(client.get(path).json()) == 1
        assert client.post(path, json={**body, 'text': 'other'}).status_code == 409
        assert client.post('/local/v1/threads', json={'title': 'Missing', 'teammate_ids': ['none']}).status_code == 422
        assert len(client.get('/local/v1/threads').json()) == 1


def test_local_speakers(tmp_path, monkeypatch):
    monkeypatch.setenv('TL_LOCAL_MODEL_URL', 'http://localhost:11434/v1')
    monkeypatch.setenv('TL_LOCAL_MODEL', 'example')
    calls = []

    def answer(url, model, key, person, turns):
        calls.append(person['name'])
        if len(calls) == 3:
            raise httpx.ConnectError('offline')
        return 'Answer from ' + person['name']

    monkeypatch.setattr(runtime, 'complete', answer)
    with session(tmp_path) as client:
        path = thread(client)
        for i, text in enumerate(['@Ivy please review', 'Continue', 'Again']):
            result = client.post(path, json={'text': text, 'client_id': str(i)}).json()
            assert result['provider_status'] == ('error' if i == 2 else 'ok')
        assert calls == ['Ivy', 'Alex', 'Ivy']
        assert len(client.get(path).json()) == 5


def test_model_choice_survives_restart_and_can_be_disabled(tmp_path, monkeypatch):
    for var in ('TL_LOCAL_MODEL', 'TL_LOCAL_MODEL_URL', 'TL_LOCAL_MODEL_KEY'):
        monkeypatch.delenv(var, raising=False)
    def listing(self, url, **kwargs):
        assert url == 'http://127.0.0.1:11434/v1/models'
        return httpx.Response(200, json={'data': [{'id': 'test-model'}]}, request=httpx.Request('GET', url))
    monkeypatch.setattr(httpx.Client, 'get', listing)
    with session(tmp_path) as client:
        assert client.post('/local/v1/model', json={'model': 'absent'}).status_code == 422
        assert client.post('/local/v1/model', json={'model': 'test-model'}).status_code == 200
    with session(tmp_path) as client:
        assert client.request('GET', '/local/v1/status').json()['model'] == 'test-model'
        assert client.post('/local/v1/model', json={'model': ''}).json()['model'] is None
