from unittest.mock import AsyncMock

import pytest

from app import main, memory


async def test_configured_database_failure_stops_startup(monkeypatch):
    url = "postgresql://invalid/test"
    monkeypatch.setattr(memory.config, "SUPABASE_DB_URL", url)
    init = AsyncMock(side_effect=RuntimeError("schema unavailable"))
    close = AsyncMock()
    monkeypatch.setattr(memory, "init", init)
    monkeypatch.setattr(memory, "close", close)
    with pytest.raises(RuntimeError, match="schema unavailable"):
        async with main.lifespan(main.app):
            pytest.fail("must not serve requests")
    init.assert_awaited_once()
    close.assert_awaited_once()
    assert memory.config.SUPABASE_DB_URL == url
