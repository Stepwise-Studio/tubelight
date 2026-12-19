from uuid import uuid4

from fastapi.testclient import TestClient

from app.main import app


def test_installation_guard_precedes_routing(monkeypatch):
    client = TestClient(app)
    pin = str(uuid4())
    key = "X-Tubelight-Instance"
    monkeypatch.setenv("TL_INSTANCE_ID", pin)
    path = "/nonexistent-installation-probe"
    assert client.post(path).status_code == 404
    assert client.post(path, headers={key: pin}).status_code == 404
    for value in ("", "bad", str(uuid4())):
        assert client.post(path, headers={key: value}).status_code == 503
    assert client.post(path, headers=[(key, pin), (key, pin)]).status_code == 503
    monkeypatch.delenv("TL_INSTANCE_ID")
    assert client.post(path, headers={key: pin}).status_code == 503
