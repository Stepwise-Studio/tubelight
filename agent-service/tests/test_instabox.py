import asyncio
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from app import instabox, sandbox
from app.worker import workspace_file


def test_workspace_boundaries(tmp_path):
    root = tmp_path / "run"
    root.mkdir()
    workspace_file(root, "/workspace/sub/test", "long")
    workspace_file(root, "sub/test", "x")
    assert workspace_file(root, "sub/test") == "x"
    assert workspace_file(root, "missing").startswith("No such")
    (root / "out").symlink_to(tmp_path)
    (root / "file").symlink_to(tmp_path / "private")
    for name in ("../private", "out/private", "file"):
        with pytest.raises((ValueError, OSError)):
            workspace_file(root, name, "bad")
    assert not (tmp_path / "private").exists()


@pytest.fixture
def worker(monkeypatch):
    monkeypatch.setenv("TL_INSTABOX_MACHINE", "m_test")
    monkeypatch.setenv("TL_INSTABOX_KEY", "fixture")
    monkeypatch.setattr(instabox, "_retry_at", 0)
    monkeypatch.setattr(instabox, "_wake", asyncio.Lock())
    post = AsyncMock(return_value=httpx.Response(409, headers={"retry-after": "400"}))
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    return post


async def test_idle_health_and_cooldown_do_not_poll(worker):
    assert sandbox.available()
    worker.assert_not_called()
    for _ in range(3):
        with pytest.raises(LookupError, match="Retry after"):
            await instabox.connect()
    worker.assert_awaited_once()


async def test_wait_only_before_dispatch_and_cancel(worker, monkeypatch):
    entered = asyncio.Event()
    async def wait(seconds):
        assert 400 <= seconds <= 401
        entered.set()
        await asyncio.Event().wait()
    monkeypatch.setattr(instabox.asyncio, "sleep", wait)
    async def start():
        async with instabox.run_timeout(15):
            await instabox.Session().call("start")
    task = asyncio.create_task(start())
    await asyncio.wait_for(entered.wait(), 3)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    worker.assert_awaited_once()


async def test_reject_other_machine(worker):
    worker.return_value = httpx.Response(201, request=httpx.Request("POST", "https://example.org"),
                                        json={"machineId": "other"})
    with pytest.raises(LookupError, match="identity"):
        await instabox.connect()


async def test_disconnect_never_replays_commands(worker, monkeypatch):
    channel = MagicMock()
    channel.stdin.drain = AsyncMock()
    channel.stdout.readline = AsyncMock(return_value="")
    conn = MagicMock()
    conn.create_process = AsyncMock(return_value=channel)
    monkeypatch.setattr(instabox, "connect", AsyncMock(return_value=conn))
    session = instabox.Session()
    with pytest.raises(LookupError, match="disconnected"):
        await session.call("exec", cmd="echo test")
    channel.stdin.write.assert_called_once()
    conn.close.assert_called_once()
