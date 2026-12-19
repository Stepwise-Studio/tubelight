import asyncio
import json

import httpx
import pytest

from app import blobs, files


async def test_attachment_roundtrip_without_supabase(tmp_path, monkeypatch):
    monkeypatch.setenv("ATTACHMENTS_DIR", str(tmp_path))
    monkeypatch.setattr(blobs.db, "client", lambda: pytest.fail("unexpected network access"))
    a = await files.upload("alice", "notes.txt", b"first")
    b = await files.upload("alice", "notes.txt", b"second")
    assert a["path"] != b["path"]
    assert a["size"] == 5 and a["mime"] == "text/plain"
    assert await files._download("alice", a["path"]) == b"first"
    assert "second" in await files.describe("alice", [b])
    with pytest.raises(NotImplementedError):
        await files.signed("alice", b["path"])
    await files.remove("alice", a["path"])
    await files.remove("alice", a["path"])
    with pytest.raises(FileNotFoundError):
        await files._download("alice", a["path"])
    assert await files._download("alice", b["path"]) == b"second"


async def test_parallel_create_and_mount_loss(tmp_path):
    store = blobs.DirectoryStore(tmp_path)
    key = "alice/a.txt"
    results = await asyncio.gather(*(store.create("alice", key, bytes([i]), "text/plain") for i in range(8)),
                                   return_exceptions=True)
    assert sum(isinstance(result, FileExistsError) for result in results) == 7
    assert await store.read("alice", key) == bytes([results.index(None)])
    assert len(list((tmp_path / "alice").iterdir())) == 1
    with pytest.raises(FileNotFoundError):
        await blobs.DirectoryStore(tmp_path / "missing").create("alice", key, b"", "text/plain")


async def test_private_keys(tmp_path):
    (tmp_path / "alice").mkdir()
    (tmp_path / "bob").mkdir()
    (tmp_path / "alice/link").symlink_to(tmp_path / "bob", target_is_directory=True)
    local = blobs.DirectoryStore(tmp_path)
    for key in ["bob/a", "alice/../bob/a", "alice//a", "alice/.", "alice/a\\b", "alice/link/file"]:
        with pytest.raises(PermissionError):
            await local.create("alice", key, b"x", "text/plain")
        with pytest.raises(PermissionError):
            await local.read("alice", key)
        with pytest.raises(PermissionError):
            await local.remove("alice", key)
    assert not list((tmp_path / "bob").iterdir())


async def test_default_supabase_contract(monkeypatch):
    monkeypatch.delenv("ATTACHMENTS_DIR", raising=False)
    monkeypatch.setattr(blobs.config, "SUPABASE_URL", "https://storage.invalid")
    calls = []

    def handle(request):
        calls.append(request.method)
        assert request.url.path.endswith("/attachments/alice/file name.txt")
        if "/sign/" in request.url.path:
            assert json.loads(request.content) == {"expiresIn": 90}
            return httpx.Response(200, json={"signedURL": "/object/signed"})
        if request.method == "POST":
            assert request.headers["x-upsert"] == "false"
            assert request.headers["content-type"] == "text/plain"
            assert request.content == b"bytes"
        return httpx.Response(200, content=b"bytes")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        monkeypatch.setattr(blobs.db, "client", lambda: client)
        store = blobs.attachments()
        key = "alice/file name.txt"
        await store.create("alice", key, b"bytes", "text/plain")
        assert await files._download("alice", key) == b"bytes"
        assert await files.signed("alice", key, 90) == "https://storage.invalid/storage/v1/object/signed"
        await files.remove("alice", key)
        with pytest.raises(PermissionError):
            await files.signed("bob", key)
        with pytest.raises(PermissionError):
            await files._download("alice", "alice/../bob/data")
        assert calls == ["POST", "GET", "POST", "DELETE"]


async def test_local_links_and_limits(api, tmp_path, monkeypatch):
    from app import attachment_routes
    from tests.conftest import OWNER

    monkeypatch.setenv("ATTACHMENTS_DIR", str(tmp_path))
    monkeypatch.setattr(attachment_routes, "MAX_BYTES", 5)
    url = "/v1/attachments?name=note.txt"
    assert (await api.post(url, content=b"123456")).status_code == 413
    result = await api.post(url, content=b"hello", headers={"content-type": "text/plain"})
    assert result.status_code == 200
    key = result.json()["path"]
    assert key.startswith(OWNER + "/")
    link = "/v1/attachments/link"
    assert (await api.post(link, json={"path": "another/a.txt"})).status_code == 404
    ticket = (await api.post(link, json={"path": key, "download": "my note.txt"})).json()["url"]
    assert OWNER not in ticket
    read = await api.get(ticket, headers={"Range": "bytes=0-2"})
    assert read.status_code == 206 and read.content == b"hel"
    assert "attachment" in read.headers["content-disposition"]
    assert (await api.get(ticket[:-6] + "broken")).status_code == 404
    expired = await blobs.attachments().ticket(OWNER, key, -1, None)
    assert (await api.get(expired)).status_code == 404
    await files.remove(OWNER, key)
    assert (await api.get(ticket)).status_code == 404


def test_redacted_attachment_logs():
    import logging
    from app.attachment_routes import _redact_access

    record = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, "%s %s %s %s %s",
                               ("host", "GET", "/v1/attachments/content/private-ticket", "1.1", 200), None)
    assert _redact_access(record)
    assert "private-ticket" not in record.getMessage()
