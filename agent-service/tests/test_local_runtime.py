from concurrent.futures import ThreadPoolExecutor

import os

import httpx
import pytest
from fastapi.testclient import TestClient

import local_runtime as runtime


@pytest.fixture(autouse=True)
def isolated_model_config(monkeypatch):
    for name in ('TL_LOCAL_MODEL', 'TL_LOCAL_MODEL_KEY', 'TL_LOCAL_MODEL_URL'):
        monkeypatch.delenv(name, raising=False)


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


def test_local_restart(tmp_path):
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


def test_library_reopen(tmp_path):
    with session(tmp_path) as client:
        task = client.post('/local/v1/tasks', json={'text': 'Test the build'}).json()['id']
        assert client.patch('/local/v1/tasks/' + task, json={'done': True}).is_success
        ids = [client.post('/local/v1/files', params={'name': 'test.txt'}, content=v).json()['id']
               for v in (b'first', b'second')]
        assert client.post('/local/v1/files?name=large', content=b'x' * (16*1024*1024 + 1)).status_code == 413
    with session(tmp_path) as client:
        assert client.get('/local/v1/tasks').json()[0]['done'] == 1
        assert len(client.get('/local/v1/files').json()) == 2
        for key, data in zip(ids, (b'first', b'second')):
            assert client.get('/local/v1/files/' + key).content == data
            assert client.delete('/local/v1/files/' + key).is_success
        assert not client.get('/local/v1/files').json()


def test_portable_backup_and_restore(tmp_path):
    from local_runtime.backup import snapshot
    root = tmp_path / 'original'
    with session(root) as client:
        url = thread(client)
        client.post(url, json={'text': 'Remember this'})
        client.post('/local/v1/tasks', json={'text': 'Verify backup'})
        key = client.post('/local/v1/files?name=sample', content=b'contents').json()['id']
        backup = tmp_path / 'archive.sqlite'
        snapshot(root / 'desktop.db', backup)
        client.post(url, json={'text': 'After backup'})
    with pytest.raises(FileExistsError):
        snapshot(backup, root / 'desktop.db')
    target = tmp_path / 'restored'
    snapshot(backup, target / 'desktop.db')
    with session(target) as client:
        assert [r['text'] for r in client.get(url).json()] == ['Remember this']
        assert client.get('/local/v1/tasks').json()[0]['text'] == 'Verify backup'
        assert client.get('/local/v1/files/' + key).content == b'contents'


def test_offline_model_handoff(tmp_path, monkeypatch):
    """Opt in with TL_TEST_LOCAL_MODEL naming an installed loopback model."""
    from local_runtime.backup import snapshot

    model = os.environ.get('TL_TEST_LOCAL_MODEL')
    if not model:
        pytest.skip('Set TL_TEST_LOCAL_MODEL to exercise real local inference')
    monkeypatch.setenv('TL_LOCAL_MODEL_URL', os.getenv('TL_TEST_LOCAL_MODEL_URL', 'http://127.0.0.1:11434/v1'))
    root = tmp_path / 'Local profile 日本語'
    message = {'text': 'Say hello in one word.', 'client_id': 'offline-1'}
    with session(root) as client:
        assert model in client.get('/local/v1/models').json()
        assert client.post('/local/v1/model', json={'model': model}).is_success
        path = thread(client)
        receipt = client.post(path, json=message).json()
        assert receipt['provider_status'] == 'ok'
        assert receipt['replies'][0]['text'].strip()
        task = client.post('/local/v1/tasks', json={'text': 'Check restore'}).json()
        file_id = client.post('/local/v1/files', params={'name': 'Olá.txt'}, content=b'offline').json()['id']
    with session(root) as client:
        assert client.get('/local/v1/status').json()['model'] == model
        assert client.post(path, json=message).json() == receipt
        assert client.post(path, json={'text': 'Say goodbye in one word.'}).json()['provider_status'] == 'ok'
        history = client.get(path).json()
        assert len(history) == 4

    backup = tmp_path / 'Portable copy.sqlite'
    target = tmp_path / 'Fresh profile'
    snapshot(root / 'desktop.db', backup)
    snapshot(backup, target / 'desktop.db')
    # A different installation may not have the original inference endpoint.
    monkeypatch.setenv('TL_LOCAL_MODEL_URL', 'http://127.0.0.1:1/v1')
    with session(target) as client:
        assert client.get('/local/v1/status').json()['model'] is None
        assert client.get(path).json() == history
        assert client.get('/local/v1/tasks').json()[0]['id'] == task['id']
        assert client.get('/local/v1/files/' + file_id).content == b'offline'
