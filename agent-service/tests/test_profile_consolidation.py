"""Offline regression tests for partial profile responses."""
import json
from unittest.mock import AsyncMock

import pytest
from langchain_core.messages import AIMessage

from app import mem


@pytest.fixture
def refresh(monkeypatch):
    async def run(reply):
        entities = [dict(id=i, name=i, kind="person", aliases=[]) for i in ("a", "b")]
        facts = [dict(text=t, due=None, done=False) for t in ("Runs", "Reads")]
        query = AsyncMock(side_effect=[entities, facts, facts, [], []])
        model = AsyncMock()
        model.ainvoke.return_value = AIMessage(content=reply)
        monkeypatch.setattr(mem, "_q", query)
        monkeypatch.setattr(mem, "_model", lambda: model)
        count = await mem.consolidate("owner", "User")
        return count, [call.args[1:] for call in query.await_args_list[3:]]
    return run


@pytest.mark.parametrize("reply", ["not JSON", "{}", '{"unknown":"Ignore me"}', '{"a":"truncated'])
async def test_missing_profiles_leave_text_and_timestamp_intact(refresh, reply):
    assert await refresh(reply) == (0, [])


@pytest.mark.parametrize("invalid", [None, "", "  ", 42, True, ["fact"], {"text": "fact"}])
async def test_only_valid_profiles_are_refreshed(refresh, invalid):
    reply = json.dumps({"a": invalid, "b": "  Runs and reads.  "})
    assert await refresh(reply) == (1, [("Runs and reads.", "b")])


async def test_successful_batch_preserves_length_limit(refresh):
    reply = json.dumps({"a": "x" * 900, "b": "Reads."})
    assert await refresh(reply) == (2, [("x" * 800, "a"), ("Reads.", "b")])
