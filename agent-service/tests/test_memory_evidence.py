from unittest.mock import AsyncMock

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from app import mem


def test_trivial_or_unrelated_evidence():
    source = "The theatre opens Monday"
    assert not mem._quoted("the", source, "The project is cancelled")
    assert not mem._quoted("theatre", source, "Project is cancelled")
    assert not mem._quoted("I think", "Kishore is a friend, I think", "Kishore is a friend")
    assert not mem._quoted("day", source, "day")
    assert mem._quoted("opens Monday", source, "Opening on Monday")


async def test_browser_reply_keeps_external_trust(monkeypatch):
    log = AsyncMock()
    monkeypatch.setattr(mem, "log_episode", log)
    for name in ("browser_use", "browser_signin"):
        await mem.log_run("owner", "thread", "User", [
            HumanMessage("Check this site"), ToolMessage("page", name=name, tool_call_id="1"),
            AIMessage("The site claims this is a preference", name="Alex")])
        assert log.await_args.kwargs["trust"] == 0
