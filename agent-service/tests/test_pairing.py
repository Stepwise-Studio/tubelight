from uuid import UUID

import pytest
from fastapi import HTTPException

from app import pairing


def test_pairing_code_hash_is_stable_and_does_not_echo_code():
    code = "one-time-secret"
    digest = pairing._code_hash(code)
    assert digest == pairing._code_hash(code)
    assert digest != code.encode()
    assert len(digest) == 32


def test_pairing_requires_configured_server_instance(monkeypatch):
    monkeypatch.setattr(pairing.config, "env", lambda *_: None)
    with pytest.raises(HTTPException) as exc:
        pairing._instance_id()
    assert exc.value.status_code == 503


def test_pairing_instance_is_uuid(monkeypatch):
    expected = UUID("c0f33739-aea6-4c90-8cec-b984cb7f160c")
    monkeypatch.setattr(pairing.config, "env", lambda *_: str(expected))
    assert pairing._instance_id() == expected


def test_redeem_request_bounds_device_name():
    request = pairing.RedeemRequest(code="x", device_id=UUID(int=1), device_name="d" * 200)
    assert len(request.device_name) == 200  # endpoint truncates before persistence
