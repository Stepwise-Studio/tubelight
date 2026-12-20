import time

import httpx
import pytest
from fastapi import HTTPException

from app import auth, identity
from tests.conftest import OWNER


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setenv("TL_AUTH", "introspection")
    for name, value in {"ISSUER": "https://issuer.example/realm", "INTROSPECTION_URL": "https://issuer.example/check",
                        "AUDIENCE": "api", "CLIENT_ID": "private-client", "CLIENT_SECRET": "test-only",
                        "OWNERS": '{"person": "' + OWNER + '"}'}.items():
        monkeypatch.setenv("TL_OAUTH_" + name, value)
    return dict(active=True, iss="https://issuer.example/realm", sub="person", aud=["api"], token_type="Bearer",
                scope="openid tubelight", exp=int(time.time()) + 300)


async def test_introspection_rechecks_revocation(configured, monkeypatch):
    def respond(request):
        assert request.url == "https://issuer.example/check"
        assert "apikey" not in request.headers
        return httpx.Response(200, json=configured)
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        monkeypatch.setattr(identity, "_client", client)
        assert await auth.current_user("Bearer fixture") == {"id": OWNER}
        configured["active"] = False
        with pytest.raises(HTTPException) as error:
            await auth.current_user("Bearer fixture")
        assert error.value.status_code == 401


@pytest.mark.parametrize("change,status", [({"sub": "other"}, 403), ({"aud": "other"}, 401),
    ({"iss": "other"}, 401), ({"exp": 1}, 401), ({"scope": "openid"}, 401), ({"token_type": "Refresh"}, 401)])
async def test_identity_boundary(configured, change, status, monkeypatch):
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json=configured | change))
    async with httpx.AsyncClient(transport=transport) as client:
        monkeypatch.setattr(identity, "_client", client)
        with pytest.raises(HTTPException) as error:
            await auth.current_user("Bearer fixture")
        assert error.value.status_code == status
        if status == 401:
            assert error.value.headers == {"WWW-Authenticate": 'Bearer error="invalid_token"'}
        else:
            assert not error.value.headers


async def test_discovery_only_exposes_public_fields(api, configured, monkeypatch):
    monkeypatch.setenv("TL_INSTANCE_ID", OWNER)
    response = await api.get("/v1/instance")
    assert response.json() == {"instance_id": OWNER, "api_versions": [1],
                               "auth": {"mode": "introspection", "issuer": configured["iss"], "audience": "api"}}
    monkeypatch.setenv("TL_OAUTH_INTROSPECTION_URL", "http://example.org")
    with pytest.raises(ValueError):
        identity.provider()


async def test_provider_outage_never_falls_back(configured, monkeypatch):
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(503))) as client:
        monkeypatch.setattr(identity, "_client", client)
        with pytest.raises(HTTPException) as error:
            await auth.current_user("Bearer fixture")
        assert error.value.status_code == 503


def test_discovery_publishable_key_is_explicit(monkeypatch):
    monkeypatch.setenv("TL_AUTH", "supabase")
    monkeypatch.delenv("TL_PUBLISHABLE_KEY", raising=False)
    assert identity.discovery()["auth"] == {"mode": "supabase"}
    monkeypatch.setenv("TL_PUBLISHABLE_KEY", "sb_secret_fixture")
    with pytest.raises(ValueError):
        identity.discovery()
    monkeypatch.setenv("TL_PUBLISHABLE_KEY", "sb_publishable_fixture")
    assert identity.discovery()["auth"]["public_key"] == "sb_publishable_fixture"


async def test_mobile_discovery_and_owner(api, configured, monkeypatch):
    monkeypatch.setenv("TL_OAUTH_PUBLIC_CLIENT_ID", "tubelight-mobile")
    data = (await api.get("/v1/instance")).json()["auth"]
    assert data == dict(mode="introspection", issuer=configured["iss"], audience="api",
                        client_id="tubelight-mobile", scope="openid tubelight")
    assert (await api.get("/v1/session")).json() == {"id": OWNER}


async def test_versioned_profile_read_update_and_token_rotation(api, env):
    fake, _ = env
    before = (await api.get("/v1/profile")).json()
    assert before["id"] == OWNER and before["display_name"] == "Akhil"
    updated = await api.patch("/v1/profile", json={"display_name": "  Jayanth  "})
    assert updated.status_code == 200 and updated.json()["display_name"] == "Jayanth"
    assert (await api.patch("/v1/profile", json={})).status_code == 400
    rotated = await api.post("/v1/profile/webhook-token")
    assert rotated.status_code == 200 and rotated.json()["webhook_token"] != before["webhook_token"]
    assert fake.rows("profiles", id=OWNER)[0]["webhook_token"] == rotated.json()["webhook_token"]


@pytest.mark.parametrize("bad", ["private-client", "test-only", "two words", "a" * 256])
def test_never_advertise_confidential_client(configured, monkeypatch, bad):
    monkeypatch.setenv("TL_OAUTH_PUBLIC_CLIENT_ID", bad)
    with pytest.raises(ValueError, match="separate public"):
        identity.discovery()
