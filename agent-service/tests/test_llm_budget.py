"""Exercise the actual async fallback chain with a fake provider transport."""
import asyncio
from collections import defaultdict, deque
from types import SimpleNamespace

import httpx
import openai
import pytest

from app import llm


@pytest.fixture
async def calls(monkeypatch):
    sent = []
    monkeypatch.setattr(llm, "_requests", defaultdict(deque))
    monkeypatch.setattr(llm, "_cool", {})
    monkeypatch.setattr(llm, "_tokens", defaultdict(deque))
    monkeypatch.delenv("LLM_TPM_GROQ", raising=False)
    monkeypatch.setenv("LLM_TPM_MISTRAL", "0")
    monkeypatch.setattr(llm.config, "DEFAULT_MODEL", "groq:first")
    monkeypatch.setattr(llm, "key", lambda provider: "fake")
    monkeypatch.setattr(llm, "fallbacks", lambda: ["groq:second", "mistral:backup"])
    monkeypatch.setattr(llm.usage, "record", lambda *args, **kwargs: None)
    monkeypatch.setenv("CF_GATEWAY_ID", "")
    monkeypatch.setenv("LLM_RPM", "1")
    monkeypatch.setenv("LLM_RPM_GROQ", "1")
    monkeypatch.setenv("LLM_RPM_MISTRAL", "1")

    async def dispatch(request):
        sent.append(request.url.host)
        await asyncio.sleep(0)
        return httpx.Response(200, json={"id": "test", "model": "test", "object": "chat.completion",
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": request.url.host}}]})

    monkeypatch.setattr(httpx, "AsyncHTTPTransport", lambda: httpx.MockTransport(dispatch))
    async with httpx.AsyncClient(transport=llm._Transport()) as client:
        monkeypatch.setattr(llm, "_http", client)
        yield sent


async def test_provider_limit_shared_across_models_and_falls_back(calls):
    chain = llm.chat_model()
    assert calls == []
    assert (await chain.ainvoke("hello")).content == "api.groq.com"
    assert (await chain.ainvoke("again")).content == "api.mistral.ai"
    with pytest.raises(openai.RateLimitError):
        await chain.ainvoke("full")
    assert calls == ["api.groq.com", "api.mistral.ai"]
    assert not llm._cool


async def test_concurrent_chats_reserve_before_dispatch(calls, monkeypatch):
    monkeypatch.setenv("LLM_RPM_GROQ", "3")
    monkeypatch.setenv("LLM_RPM_MISTRAL", "0")
    chain = llm.chat_model()
    await asyncio.gather(*(chain.ainvoke("hello") for _ in range(10)))
    assert calls.count("api.groq.com") == 3
    assert calls.count("api.mistral.ai") == 7


async def test_rolling_window_and_global_default(calls, monkeypatch):
    monkeypatch.delenv("LLM_RPM_GROQ")
    now = 100
    monkeypatch.setattr(llm, "time", SimpleNamespace(monotonic=lambda: now))
    assert llm._reserve("groq", "first", 2000)
    now += 59
    assert not llm._reserve("groq", "first", 2000)
    now += 1
    assert llm._reserve("groq", "first", 2000)


async def test_groq_default_per_model_tokens_and_expiry(calls, monkeypatch):
    monkeypatch.setenv("LLM_RPM_GROQ", "0")
    now = 100
    monkeypatch.setattr(llm, "time", SimpleNamespace(monotonic=lambda: now))
    assert llm._reserve("groq", "first", 5000)
    assert not llm._reserve("groq", "first", 3001)
    assert llm._reserve("groq", "first", 3000)
    assert llm._reserve("groq", "second", 8000)
    now += 60
    assert llm._reserve("groq", "first", 8000)


async def test_concurrent_token_reservations_fall_back_before_network(calls, monkeypatch):
    monkeypatch.setenv("LLM_RPM", "0")
    monkeypatch.setenv("LLM_RPM_GROQ", "0")
    monkeypatch.setenv("LLM_RPM_MISTRAL", "0")
    monkeypatch.setattr(llm, "fallbacks", lambda: ["mistral:backup"])
    chain = llm.chat_model()
    # Each request costs just over 3,000 tokens including reply headroom.
    await asyncio.gather(*(chain.ainvoke("x" * 8000) for _ in range(6)))
    assert calls.count("api.groq.com") == 2
    assert calls.count("api.mistral.ai") == 4
