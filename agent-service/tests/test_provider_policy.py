import time

import pytest

from app import config, llm, provider_policy


def test_adapter_coverage():
    assert provider_policy.VERSION == 1
    assert set(provider_policy.ADAPTERS) == set(llm.PROVIDERS) | {"local"}
    assert provider_policy.ADAPTERS["local"].operations == {"chat"}


def test_azure_never_enters_chat_even_as_configured_fallback(monkeypatch):
    monkeypatch.setattr(llm, "key", lambda p: "fixture")
    monkeypatch.setattr(config, "MEM_MODEL", "azure:memory")
    monkeypatch.setenv("MICROSOFT_AZURE_ENDPOINT", "https://example.invalid")
    monkeypatch.setenv("LLM_FALLBACKS", "azure:memory")
    assert llm.eligible("azure:memory", "memory")
    assert not llm.eligible("azure:other", "memory")
    assert llm.fallbacks() == []
    with pytest.raises(ValueError, match="No eligible"):
        llm.chat_model("azure:memory")


def test_operation_limits_apply_to_every_candidate(monkeypatch):
    monkeypatch.setattr(llm, "key", lambda p: "fixture")
    monkeypatch.setenv("LLM_JSON_MODELS", "groq:allowed")
    monkeypatch.setenv("LLM_FALLBACKS", "mistral:denied,groq:whisper-test")
    with pytest.raises(ValueError, match="No eligible"):
        llm.chat_model("groq:denied", json=True)
    assert llm.eligible("groq:allowed", "json")
    assert not llm.eligible("groq:whisper-test", "tools")
    assert not llm.eligible("groq:", "chat")
    assert not llm.eligible("groq:allowed", "voice")
    assert llm.eligible("gemini:" + config.LIVE_MODEL, "voice")


async def test_cached_catalog_rechecks_credentials_and_tool_policy(monkeypatch):
    monkeypatch.setattr(llm, "_models", (time.time() + 300, [{"id": "groq:a"}, {"id": "groq:b"}]))
    monkeypatch.setenv("LLM_TOOLS_MODELS", "groq:a")
    monkeypatch.setenv("GROQ_API_KEY", "fixture")
    assert await llm.free_tool_models() == [{"id": "groq:a"}]
    monkeypatch.delenv("GROQ_API_KEY")
    assert await llm.free_tool_models() == []


async def test_voice_and_memory_reject_ineligible_before_transport(monkeypatch):
    from app import live, mem

    monkeypatch.setattr(llm, "key", lambda p: "fixture")
    with pytest.raises(ValueError, match="No eligible Gemini"):
        await live.mint({"model": "models/unknown"})
    monkeypatch.setenv("LLM_JSON_MODELS", "groq:allowed")
    monkeypatch.setattr(config, "MEM_MODEL", "groq:denied")
    with pytest.raises(ValueError, match="memory extraction"):
        mem._model()


def test_unknown_deployment_requires_affirmative_evidence(monkeypatch):
    monkeypatch.setattr(llm, "key", lambda _: "test")
    for name in ("LLM_TOOLS_MODELS", "LLM_JSON_MODELS"):
        monkeypatch.delenv(name, raising=False)
    model = "groq:unverified"
    assert not llm.eligible(model, "tools")
    assert not llm.eligible(model, "json")
    monkeypatch.setattr(llm, "_models", (time.time() + 60, [{"id": model, "verified_tools": True}]))
    assert llm.eligible(model, "tools")
    assert not llm.eligible(model, "json")
    monkeypatch.setenv("LLM_TOOLS_MODELS", "disabled")
    assert not llm.eligible(model, "tools")
