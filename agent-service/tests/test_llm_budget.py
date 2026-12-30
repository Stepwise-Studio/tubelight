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
    assert await llm._reserve("groq", "first", 2000)
    now += 59
    assert not await llm._reserve("groq", "first", 2000)
    now += 1
    assert await llm._reserve("groq", "first", 2000)


async def test_groq_default_per_model_tokens_and_expiry(calls, monkeypatch):
    monkeypatch.setenv("LLM_RPM_GROQ", "0")
    now = 100
    monkeypatch.setattr(llm, "time", SimpleNamespace(monotonic=lambda: now))
    assert await llm._reserve("groq", "first", 5000)
    assert not await llm._reserve("groq", "first", 3001)
    assert await llm._reserve("groq", "first", 3000)
    assert await llm._reserve("groq", "second", 8000)
    now += 60
    assert await llm._reserve("groq", "first", 8000)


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


def test_cloudflare_is_only_a_fallback_when_explicitly_configured(monkeypatch):
    monkeypatch.setattr(llm, "key", lambda provider: "fake")
    monkeypatch.setattr(llm.config, "env", lambda name: "" if name == "LLM_FALLBACKS" else "")
    assert "cloudflare:@cf/openai/gpt-oss-120b" not in llm.fallbacks()
    monkeypatch.setattr(llm.config, "env", lambda name: "cloudflare:@cf/openai/gpt-oss-120b"
                        if name == "LLM_FALLBACKS" else "")
    assert llm.fallbacks() == ["cloudflare:@cf/openai/gpt-oss-120b"]


def test_paid_and_unkeyed_models_are_ineligible(monkeypatch):
    monkeypatch.setattr(llm, "key", lambda provider: "fake" if provider == "openrouter" else "")
    monkeypatch.setattr(llm, "_models", (0, []))
    assert llm.eligible("openrouter:vendor/model:free")
    assert not llm.eligible("openrouter:vendor/model")
    assert not llm.eligible("groq:openai/gpt-oss-120b")


async def test_invalid_budget_and_nonpositive_cost_cannot_bypass_guard(monkeypatch):
    monkeypatch.setenv("LLM_RPM_GROQ", "-1")
    monkeypatch.setenv("LLM_TPM_GROQ", "invalid")
    assert not await llm._reserve("groq", "model", 1)
    assert not await llm._reserve("groq", "model", 0)
    assert not await llm._reserve("groq", "model", -1)


def test_empty_fallback_setting_never_routes_to_another_provider(monkeypatch):
    monkeypatch.setenv("LLM_FALLBACKS", "")
    monkeypatch.setattr(llm, "key", lambda provider: "fixture")
    assert llm.fallbacks() == []
    monkeypatch.setattr(llm, "key", lambda provider: "")
    with pytest.raises(ValueError, match="No eligible model"):
        llm.chat_model("groq:primary")


async def test_shared_budget_independent_pools(monkeypatch, calls):
    """Run inside pg_virtualenv with TL_TEST_BUDGET_DB=1 on an empty cluster."""
    import os
    if os.getenv("TL_TEST_BUDGET_DB") != "1":
        pytest.skip("requires disposable PostgreSQL")
    from psycopg.rows import dict_row
    from psycopg_pool import AsyncConnectionPool
    from app import memory, provider_budget

    def worker():
        return AsyncConnectionPool("", min_size=1, max_size=3, open=False,
                                   kwargs={"autocommit": True, "row_factory": dict_row})

    async with worker() as first, worker() as second:
        async with first.connection() as conn:
            await conn.execute("CREATE SCHEMA langgraph")
            await provider_budget.setup(conn)
            await provider_budget.setup(conn)
        from uuid import uuid4
        receipt = uuid4()
        assert await provider_budget.reserve(first, "meter", "a", 900, 0, 1000, receipt)
        await provider_budget.reconcile(second, "meter", "a", receipt, 400)
        await provider_budget.reconcile(second, "meter", "a", receipt, 1)
        assert not await provider_budget.reserve(first, "meter", "a", 601, 0, 1000)
        assert await provider_budget.reserve(first, "meter", "a", 600, 0, 1000)
        pools = [first, second]
        results = await asyncio.gather(*(
            provider_budget.reserve(pools[i % 2], "groq", "first", 4000, 3, 8000) for i in range(12)))
        assert sum(results) == 2
        assert await provider_budget.reserve(second, "groq", "second", 8000, 3, 8000)
        assert not await provider_budget.reserve(first, "groq", "third", 1, 3, 8000)
        monkeypatch.setattr(memory, "_pool", first)
        async with second.connection() as conn:
            await conn.execute("UPDATE langgraph.llm_reservations SET charged_at = now() - interval '61 seconds'")
        assert (await llm.chat_model().ainvoke("hello")).content == "api.groq.com"
        async with second.connection() as conn:
            await conn.execute("DROP TABLE langgraph.llm_reservations")
        assert not await llm._reserve("groq", "first", 1)
        assert calls == ["api.groq.com"]


async def test_cooldown_is_provider_scoped_and_blocks_cached_retries(monkeypatch, calls):
    import time
    sent = []

    async def limited(request):
        sent.append(request.url.host)
        return httpx.Response(429, headers={"Retry-After": "90", "x-should-retry": "true"},
                              json={"error": {"message": "try again in 1..2s"}})

    monkeypatch.setattr(llm._http._transport, "_inner", httpx.MockTransport(limited))
    monkeypatch.setattr(llm, "fallbacks", lambda: [])
    chain = llm.chat_model("groq:shared")
    before = time.monotonic()
    for _ in range(2):
        with pytest.raises(openai.RateLimitError):
            await chain.ainvoke("hello")
    assert sent == ["api.groq.com"]
    assert llm._cool["groq", "shared"] >= before + 90
    monkeypatch.setattr(llm, "fallbacks", lambda: ["mistral:shared"])
    assert llm.chat_model("groq:shared").model_name == "shared"
    assert "mistral" in str(llm.chat_model("groq:shared").openai_api_base)


async def test_disabled_provider_blocks_existing_chain_before_network(calls, monkeypatch):
    monkeypatch.setattr(llm, "fallbacks", lambda: [])
    chain = llm.chat_model("groq:first")
    monkeypatch.setattr(llm, "key", lambda provider: "")
    with pytest.raises(openai.PermissionDeniedError):
        await chain.ainvoke("private")
    assert not calls and not llm._requests


async def test_expired_pricing_cannot_authorize_a_cached_chain(calls, monkeypatch):
    import time
    monkeypatch.setattr(llm, "fallbacks", lambda: [])
    listing = [{"id": "openrouter:fixture/example"}]
    monkeypatch.setattr(llm, "_models", (time.time() + 60, listing))
    chain = llm.chat_model("openrouter:fixture/example")
    monkeypatch.setattr(llm, "_models", (0, listing))
    with pytest.raises(openai.PermissionDeniedError):
        await chain.ainvoke("private")
    assert not calls


async def test_rotated_credentials_require_a_fresh_client(calls, monkeypatch):
    monkeypatch.setattr(llm, "fallbacks", lambda: [])
    stale = llm.chat_model("groq:first")
    monkeypatch.setattr(llm, "key", lambda provider: "replacement")
    with pytest.raises(openai.PermissionDeniedError):
        await stale.ainvoke("private")
    assert not calls
    assert (await llm.chat_model("groq:first").ainvoke("hello")).content == "api.groq.com"


@pytest.mark.parametrize("status", [401, 403, 404])
async def test_provider_rejection_never_adds_a_fallback(calls, monkeypatch, status):
    async def reject(request):
        calls.append(request.url.host)
        return httpx.Response(status, json={"error": {"message": "rejected"}})

    monkeypatch.setattr(llm._http._transport, "_inner", httpx.MockTransport(reject))
    monkeypatch.setattr(llm, "fallbacks", lambda: [])
    with pytest.raises(openai.APIStatusError) as exc:
        await llm.chat_model("groq:first").ainvoke("private")
    assert exc.value.status_code == status
    assert calls == ["api.groq.com"]


@pytest.mark.parametrize("streaming,parts,expected", [
    (False, [b'{"usage":{"total_tokens":12}}'], 12),
    (True, [b'data: {"usage":{"total_', b'tokens":17}}\r\n\r\ndata: [DONE]\n\n'], 17),
    (True, [b'data: {"usage":{"total_tokens":17}}\n'], None),
    (False, [b'{"usage":{"total_tokens":-1}}'], None),
    (False, [b'{"broken"'], None),
])
async def test_meter_preserves_bytes_and_requires_complete_usage(streaming, parts, expected):
    from unittest.mock import AsyncMock
    from app.token_usage import Meter

    async def source():
        for part in parts:
            yield part

    settle = AsyncMock()
    meter = Meter(source(), streaming, settle)
    assert [part async for part in meter] == parts
    await meter.aclose()
    if expected is None:
        settle.assert_not_awaited()
    else:
        settle.assert_awaited_once_with(expected)


async def test_only_matching_receipt_releases_headroom(calls, monkeypatch):
    from uuid import uuid4
    monkeypatch.setenv("LLM_RPM_GROQ", "0")
    first, second = uuid4(), uuid4()
    assert await llm._reserve("groq", "first", 4000, first)
    assert await llm._reserve("groq", "first", 4000, second)
    await llm._settle("groq", "first", second, 3000)
    await llm._settle("groq", "first", second, 1)
    assert not await llm._reserve("groq", "first", 1001)
    assert await llm._reserve("groq", "first", 1000)


async def test_chat_stream_reconciles_end_to_end(calls, monkeypatch):
    import json

    class Chunks(httpx.AsyncByteStream):
        async def __aiter__(self):
            for delta, reason in [({"role": "assistant", "content": "hello"}, None), ({}, "stop")]:
                chunk = {"id": "c", "model": "first", "object": "chat.completion.chunk",
                         "choices": [{"index": 0, "delta": delta, "finish_reason": reason}]}
                yield ("data: " + json.dumps(chunk) + "\n\n").encode()
            yield b'data: {"id":"c","model":"first","object":"chat.completion.chunk","choices":[],'
            yield b'"usage":{"total_tokens":13,"completion_tokens":3,"prompt_tokens":10}}\n\ndata: [DONE]\n\n'

    async def serve(request):
        assert json.loads(request.content)["stream_options"]["include_usage"]
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=Chunks())

    monkeypatch.setattr(llm, "fallbacks", lambda: [])
    monkeypatch.setattr(llm._http._transport, "_inner", httpx.MockTransport(serve))
    result = [part async for part in llm.chat_model("groq:first").astream("hi")]
    assert "".join(part.text for part in result) == "hello"
    assert llm._tokens["groq", "first"][-1][1] == 13
