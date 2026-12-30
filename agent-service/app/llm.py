"""Chat models across OpenAI-compatible free providers, with a fallback chain.

Model ids: `<provider>:<model>` (openrouter, groq, gemini, mistral). A bare id is an OpenRouter id,
e.g. `nvidia/nemotron-3-super-120b-a12b:free`.
"""
import asyncio
import json
import logging
import re
import time
from uuid import uuid4
from collections import defaultdict, deque
from threading import Lock
from typing import Any

import httpx
import openai
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.runnables import Runnable, RunnableLambda
from langchain_core.tools import BaseTool
from langchain_openai import ChatOpenAI

from . import config, provider_budget, provider_policy, token_usage, usage

log = logging.getLogger(__name__)

PROVIDERS: dict[str, dict[str, str]] = {
    "openrouter": {"base": "https://openrouter.ai/api/v1", "key": "OPENROUTER_API_KEY", "name": "OpenRouter",
                   "default": config.DEFAULT_MODEL},
    "groq": {"base": "https://api.groq.com/openai/v1", "key": "GROQ_API_KEY", "name": "Groq",
             "default": "groq:openai/gpt-oss-120b"},
    "gemini": {"base": "https://generativelanguage.googleapis.com/v1beta/openai/", "key": "GEMINI_API_KEY",
               "name": "Google Gemini", "default": "gemini:gemini-2.5-flash"},
    "mistral": {"base": "https://api.mistral.ai/v1", "key": "MISTRAL_API_KEY", "name": "Mistral",
                "default": "mistral:mistral-small-latest"},
    # Workers AI (OpenAI-compatible). Model ids look like cloudflare:@cf/openai/gpt-oss-120b.
    "cloudflare": {"base": f"https://api.cloudflare.com/client/v4/accounts/{config.env('CF_ACCOUNT_ID')}/ai/v1",
                   "key": "CF_API_TOKEN", "name": "Cloudflare Workers AI", "default": "cloudflare:@cf/openai/gpt-oss-120b"},
    # Azure AI Foundry (student credits, not free): model ids are deployment names, azure:gpt-4.1-mini. Only used where
    # a setting names it (MEM_MODEL); never a fallback and never listed for teammates, so chat can't spend the credits.
    "azure": {"base": config.env("MICROSOFT_AZURE_ENDPOINT").split("/openai/v1")[0] + "/openai/v1",
              "key": "MICROSOFT_AZURE_API_KEY", "name": "Azure AI Foundry", "default": ""},
}
# With CF_GATEWAY_ID set, every provider goes through Cloudflare AI Gateway (retries, caching, logs, rate limits).
GATEWAY_PATH = {"openrouter": "openrouter", "groq": "groq", "mistral": "mistral/v1", "cloudflare": "workers-ai/v1"}
NOT_CHAT = re.compile(r"whisper|tts|embed|guard|imagen|veo|aqa|moderation|ocr|audio|image|orpheus|allam|prompt-guard", re.I)
_models: tuple[float, list[dict[str, Any]]] = (0.0, [])
# Workers AI models flagged require_workers_paid (they 403 on the free plan), filled by the model listing.
_cf_paid: set[str] = set()


def parse(model_id: str) -> tuple[str, str]:
    provider, sep, rest = model_id.partition(":")
    return (provider, rest) if sep and provider in PROVIDERS else ("openrouter", model_id)


def key(provider: str) -> str:
    if provider == "cloudflare" and not config.env("CF_ACCOUNT_ID"):
        return ""
    return config.env(PROVIDERS[provider]["key"])


def base_url(provider: str) -> str:
    gw, acct = config.env("CF_GATEWAY_ID"), config.env("CF_ACCOUNT_ID")
    if gw and acct and provider in GATEWAY_PATH:
        return f"https://gateway.ai.cloudflare.com/v1/{acct}/{gw}/{GATEWAY_PATH[provider]}"
    return PROVIDERS[provider]["base"]


def _headers(provider: str) -> dict[str, str] | None:
    h = {"HTTP-Referer": config.APP_URL, "X-Title": "Tubelight"} if provider == "openrouter" else {}
    if config.env("CF_GATEWAY_ID") and config.env("CF_AIG_TOKEN") and provider in GATEWAY_PATH:
        h["cf-aig-authorization"] = f"Bearer {config.env('CF_AIG_TOKEN')}"  # authenticated gateways only
    return h or None


def fallbacks() -> list[str]:
    configured = [m.strip() for m in config.env("LLM_FALLBACKS").split(",") if m.strip()]
    return [m for m in configured if eligible(m)]


GROQ_HISTORY_BUDGET = 5500


class PaidModelError(ValueError):
    pass


def is_free(model_id: str) -> bool:
    """OpenRouter bills per model: only ':free' ids, or ones its API listed at $0 (cached listing), are allowed.
    Groq, Cloudflare Workers AI and the other providers here are used on their free tiers only."""
    provider, model = parse(model_id)
    if provider == "cloudflare":
        return model not in _cf_paid
    if provider != "openrouter":
        return True
    return model.endswith(":free") or (
        _models[0] > time.time() and any(m["id"] == f"openrouter:{model}" for m in _models[1])
    )


def eligible(model_id: str, operation: str = "chat") -> bool:
    """Require adapter support and credentials for each candidate, including fallbacks."""
    provider, name = parse(model_id)
    if not name.strip() or operation not in provider_policy.ADAPTERS[provider].operations:
        return False
    if not key(provider) or not is_free(model_id):
        return False
    if operation == "memory":
        return model_id == config.MEM_MODEL and bool(config.env("MICROSOFT_AZURE_ENDPOINT"))
    if operation in {"voice", "dictation"}:
        return name == (config.LIVE_MODEL if operation == "voice" else config.DICTATE_MODEL)
    if operation in {"tools", "json"}:
        if NOT_CHAT.search(name):
            return False
        # Explicit operator lists override the built-in profiles and discovery.
        allowed = config.env("LLM_" + operation.upper() + "_MODELS")
        if allowed:
            return f"{provider}:{name}" in {m.strip() for m in allowed.split(",") if m.strip()}
        qualified = f"{provider}:{name}"
        if operation == "json":
            return qualified in provider_policy.STRUCTURED
        return qualified in provider_policy.TOOL_MODELS or (
            _models[0] > time.time() and any(m["id"] == qualified and m.get("verified_tools")
                                            for m in _models[1])
        )
    return True


_cool: dict[tuple[str, str], float] = {}  # (provider, model) -> when (monotonic) it's worth trying again after a 429


# Standalone callers without a server pool share a process-local rolling budget.
# Reserve at dispatch so constructing a fallback chain never spends unused slots.
_requests: dict[str, deque[float]] = defaultdict(deque)
_tokens: dict[tuple[str, str], deque[tuple[float, int, object]]] = defaultdict(deque)
_budget_lock = Lock()


async def _reserve(provider: str, model: str, cost: int, receipt=None) -> bool:
    """Atomically charge both the provider request cap and per-model token estimate."""
    def limit(name: str, default: str = "0") -> int:
        raw = config.env(name)
        try:
            return int(raw if raw != "" else default)
        except (TypeError, ValueError):
            log.warning("invalid %s budget, declining dispatch", name)
            return -1

    if cost <= 0:
        return False
    rpm = limit(f"LLM_RPM_{provider.upper()}", config.env("LLM_RPM") or "0")
    tpm = limit(f"LLM_TPM_{provider.upper()}", "8000" if provider == "groq" else "0")
    if rpm < 0 or tpm < 0:
        return False
    if rpm == 0 and tpm == 0:
        return True
    from . import memory

    if memory._pool is not None:
        try:
            async with asyncio.timeout(3):
                return await provider_budget.reserve(memory._pool, provider, model, cost, rpm, tpm, receipt)
        except Exception:
            log.warning("Shared %s budget unavailable, declining dispatch", provider)
            return False
    with _budget_lock:
        now = time.monotonic()
        requests = _requests[provider]
        tokens = _tokens[provider, model]
        while requests and requests[0] <= now - 60:
            requests.popleft()
        while tokens and tokens[0][0] <= now - 60:
            tokens.popleft()
        if rpm > 0 and len(requests) >= rpm:
            return False
        if tpm > 0 and sum(amount for _, amount, _ in tokens) + cost > tpm:
            return False
        if rpm > 0:
            requests.append(now)
        if tpm > 0:
            tokens.append((now, cost, receipt))
        return True


async def _settle(provider, model, receipt, total):
    from . import memory

    if memory._pool is not None:
        try:
            async with asyncio.timeout(2):
                await provider_budget.reconcile(memory._pool, provider, model, receipt, total)
        except Exception:
            log.warning("Could not reconcile %s token usage, retaining estimate", provider)
        return
    with _budget_lock:
        tokens = _tokens[provider, model]
        for index, (at, _, saved) in enumerate(tokens):
            if saved == receipt:
                tokens[index] = (at, total, None)
                break


def _cooldown(body: str) -> float:
    """Seconds to skip a model after a 429. A spent daily quota (Gemini's free tier is 20 requests a day on some
    models) would otherwise cost a failed call and a retry on every request before the fallback answers."""
    if "PerDay" in body or "per day" in body.lower():
        return 3600  # ponytail: probe hourly; the exact reset time (midnight Pacific) isn't in the error
    m = re.search(r"(?:retry|try again) in (\d+(?:\.\d+)?)s", body)
    return min(float(m.group(1)) + 1, 300) if m else 30


class _Transport(httpx.AsyncBaseTransport):
    """Shared by every provider: notes 429s for the cooldown, and adds Gemini's placeholder thought signature.

    Gemini 3 rejects earlier tool calls that carry no "thought signature", and history from Groq or Cloudflare
    turns never has one (the OpenAI-compatible client drops them too). Google documents a placeholder signature for
    history that came from elsewhere; add it to every past tool call on the way out."""

    SKIP = {"google": {"thought_signature": "skip_thought_signature_validator"}}

    def __init__(self) -> None:
        self._inner = httpx.AsyncHTTPTransport()

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        model = ""
        if request.method == "POST" and request.url.path.endswith("/chat/completions"):
            body = json.loads(await request.aread())
            model = body.get("model", "")
            if request.url.host == "generativelanguage.googleapis.com":
                for m in body.get("messages", []):
                    for tc in m.get("tool_calls") or []:
                        tc.setdefault("extra_content", self.SKIP)
                content = json.dumps(body).encode()
                headers = {k: v for k, v in request.headers.items() if k.lower() != "content-length"}
                request = httpx.Request("POST", request.url, headers=headers, content=content, extensions=request.extensions)
        provider = usage.provider_of(request.url) if model else None
        budget = provider
        if model and not budget and str(request.url).startswith(PROVIDERS["azure"]["base"] + "/"):
            budget = "azure"
        if budget:
            operation = "memory" if budget == "azure" else (
                "tools" if body.get("tools") else "json" if body.get("response_format") else "chat"
            )
            if (not eligible(f"{budget}:{model}", operation)
                    or request.headers.get("authorization") != f"Bearer {key(budget)}"):
                return httpx.Response(403, request=request, headers={"x-should-retry": "false"},
                                      json={"error": {"message": "Model no longer eligible for this operation"}})
        # Recheck at dispatch. A cached chain or SDK retry can outlive a quota change.
        if budget and _cool.get((budget, model), 0) > time.monotonic():
            return httpx.Response(429, request=request, headers={"x-should-retry": "false"},
                                  json={"error": {"message": f"{budget} model cooldown active"}})
        # Estimate from the actual serialized request (including tool schemas), plus reply headroom.
        metered = bool(budget and config.env(f"LLM_TPM_{budget.upper()}", "8000" if budget == "groq" else "0") not in ("0", ""))
        receipt = uuid4() if metered else None
        if budget and not await _reserve(budget, model, (len(request.content) + 3) // 4 + 1000, receipt):
            # The SDK raises RateLimitError so LangChain advances to the next provider.
            # Local refusals are neither upstream usage nor an upstream model cooldown.
            return httpx.Response(429, request=request, headers={"x-should-retry": "false"},
                                  json={"error": {"message": f"Local {budget} request budget exhausted"}})
        if metered:
            request.headers["accept-encoding"] = "identity"
        res = await self._inner.handle_async_request(request)
        if metered and res.is_success and res.headers.get("content-encoding", "identity") == "identity":
            async def settle(total):
                await _settle(budget, model, receipt, total)

            if res.is_stream_consumed:
                if total := token_usage.reported(res.content):
                    await settle(total)
            else:
                res.stream = token_usage.Meter(res.stream, bool(body.get("stream")), settle)
        if provider and res.status_code != 429:
            usage.record(provider, model, res.status_code, res.headers)
        if res.status_code == 429 and model:
            raw = await res.aread()
            wait = _cooldown(raw.decode(errors="ignore"))
            daily = wait >= 3600
            delay = res.headers.get("retry-after", "").strip()
            if delay.isascii() and delay.isdecimal() and len(delay) <= 9:
                wait = max(wait, min(int(delay), 86400))
            if budget:
                cooldown_key = (budget, model)
                _cool[cooldown_key] = max(_cool.get(cooldown_key, 0), time.monotonic() + wait)
            log.warning("%s rate limited: skipping it for %ds", model, wait)
            if provider:
                usage.record(provider, model, 429, res.headers, per_day_limit=daily)
            headers = [(k, v) for k, v in res.headers.items()
                       if k.lower() not in ("content-encoding", "content-length", "x-should-retry")]
            headers.append(("x-should-retry", "false"))
            return httpx.Response(429, headers=headers, content=raw, request=request)
        return res

    async def aclose(self) -> None:
        await self._inner.aclose()


_http: httpx.AsyncClient | None = None
# Free tiers sometimes stall a request with no reply at all (Gemini: a minute or more, while a retry answers in a
# second). `read` is the longest silence between bytes, so a streaming reply is never cut off, but a stalled one is
# retried after 30 s instead of holding the chat for minutes.
# Both HTTPX generations accept the hashable connect, read, write, pool tuple.
TIMEOUT = (10.0, 30.0, 30.0, 10.0)


def _one(model_id: str, retries: int = 1) -> ChatOpenAI:
    provider, model = parse(model_id)
    if provider == "azure" and not eligible(model_id, "memory"):
        raise PaidModelError("Azure requires an explicitly configured memory deployment.")
    if not is_free(model_id):
        raise PaidModelError(f"{model_id} is not a free model, so Tubelight won't call it.")
    global _http
    _http = _http or httpx.AsyncClient(transport=_Transport(), timeout=TIMEOUT)
    extra: dict[str, Any] = {}
    if provider == "cloudflare":
        # Workers AI caps replies at a few hundred tokens unless told otherwise, and gpt-oss spends them all thinking:
        # the reply came back empty ("length"). Low effort also spends far fewer of the daily free neurons.
        extra["max_tokens"] = 4096
        if "gpt-oss" in model:
            extra["reasoning_effort"] = "low"
    return ChatOpenAI(model=model, base_url=base_url(provider), api_key=key(provider) or "missing",
                      default_headers=_headers(provider), stream_usage=provider in {"groq", "openrouter"},
                      timeout=TIMEOUT, max_retries=retries, http_async_client=_http,
                      **extra)


def _text_content(messages: list) -> list:
    """Workers AI rejects an assistant turn whose content is null (a pure tool call); give it a blank string."""
    return [m.model_copy(update={"content": " "}) if isinstance(m, AIMessage) and not m.content else m for m in messages]


GROQ_REQUEST_LIMIT = 7000  # tokens: Groq's free tier allows 8k per minute per model; leave room for the reply


def chat_model(model: str | None = None, tools: list[BaseTool] | None = None, size: int = 0, json: bool = False,
               skip: int = 0, must_use_tool: bool = False) -> Runnable:
    """The model (tools bound) followed by the fallback chain for 429s, 5xx, timeouts and provider errors.
    `skip` drops the first models of the chain (a retry after an empty or cut-off reply goes to the next one).
    Tests monkeypatch this to return a scripted fake."""
    primary = model or config.DEFAULT_MODEL
    # Only operator-selected fallbacks may receive the conversation.
    ids: list[str] = []
    operation = "tools" if tools else "json" if json else "chat"
    for m in [primary, *fallbacks()]:
        if parse(m) in [parse(i) for i in ids] or (m != primary and not key(parse(m)[0])):
            continue  # already in the chain, or a provider without a key
        if not eligible(m, operation):  # e.g. a teammate still set to a model that has since become paid-only
            log.warning("skipping %s: provider unavailable or model not eligible", m)
            continue
        ids.append(m)
    now = time.monotonic()
    ids = [m for m in ids if _cool.get(parse(m), 0) <= now] or ids  # transport rejects cooled requests locally
    if size > GROQ_REQUEST_LIMIT:
        # Too big for Groq's free tier: go straight to providers with bigger budgets; Groq only as a last resort.
        ids = [m for m in ids if parse(m)[0] != "groq"] + [m for m in ids if parse(m)[0] == "groq"]
    chain: list[BaseChatModel | Runnable] = []
    if not ids:
        raise ValueError("No eligible model. Check the selected model and provider credentials.")
    ids = ids[min(skip, len(ids) - 1):]
    for i, m in enumerate(ids):
        # A stalled or rate-limited model isn't retried when a fallback can answer: the retry only doubles the wait
        # (a 30 s read timeout twice). The last one in the chain gets one retry.
        llm = _one(m, retries=1 if i == len(ids) - 1 else 0)
        bound = llm.bind_tools(tools, **({"tool_choice": "required"} if must_use_tool else {})) if tools else llm.bind(response_format={"type": "json_object"}) if json else llm
        chain.append(RunnableLambda(_text_content) | bound if parse(m)[0] == "cloudflare" else bound)
    return chain[0].with_fallbacks(chain[1:], exceptions_to_handle=(openai.APIError,)) if len(chain) > 1 else chain[0]


async def _list_cloudflare(c: httpx.AsyncClient) -> list[dict[str, Any]]:
    r = await c.get(f"https://api.cloudflare.com/client/v4/accounts/{config.env('CF_ACCOUNT_ID')}/ai/models/search",
                    params={"task": "Text Generation", "per_page": 100},
                    headers={"Authorization": f"Bearer {key('cloudflare')}"})
    r.raise_for_status()
    out = []
    for m in r.json().get("result", []):
        props = {p.get("property_id"): p.get("value") for p in m.get("properties") or []}
        if str(props.get("require_workers_paid")).lower() == "true":
            _cf_paid.add(m["name"])  # 403 on the Workers Free plan
            continue
        if str(props.get("function_calling")).lower() != "true":
            continue
        ctx = props.get("context_window") or props.get("max_input_tokens")
        out.append({"id": f"cloudflare:{m['name']}", "name": m["name"].split("/")[-1], "provider": "cloudflare", "verified_tools": True,
                    "context_length": int(ctx) if str(ctx).isdigit() else None})
    return out


async def _list(provider: str, c: httpx.AsyncClient) -> list[dict[str, Any]]:
    if provider == "cloudflare":
        return await _list_cloudflare(c)
    p = PROVIDERS[provider]
    headers = {"Authorization": f"Bearer {key(provider)}"} if provider != "openrouter" else {}
    r = await c.get(p["base"].rstrip("/") + "/models", headers=headers)
    r.raise_for_status()
    out = []
    for m in r.json().get("data", []):
        mid = m["id"].removeprefix("models/")
        if provider == "openrouter":
            pr = m.get("pricing") or {}
            if not (pr.get("prompt") == "0" and pr.get("completion") == "0" and "tools" in (m.get("supported_parameters") or [])):
                continue
        elif NOT_CHAT.search(mid) or (m.get("capabilities") or {}).get("function_calling") is False:
            continue  # groq/gemini/mistral free tiers cover their chat models; skip audio, embedding, image
        ctx = m.get("context_length") or m.get("context_window") or m.get("max_context_length")
        out.append({"id": f"{provider}:{mid}", "name": m.get("name") or mid, "provider": provider, "context_length": ctx,
                    "verified_tools": provider == "openrouter" or
                    (m.get("capabilities") or {}).get("function_calling") is True})
    return out


async def free_tool_models() -> list[dict[str, Any]]:
    """Free, tool-capable models of every provider with a key. Cached for an hour."""
    global _models
    if _models[1] and _models[0] > time.time():
        return [m for m in _models[1] if eligible(m["id"], "tools")]
    live = [p for p in PROVIDERS if key(p) and p != "azure"]
    async with httpx.AsyncClient(timeout=20) as c:
        results = await asyncio.gather(*(_list(p, c) for p in live), return_exceptions=True)
    out = [m for r in results if isinstance(r, list) for m in r]
    if not out and results and isinstance(results[0], Exception):
        raise results[0]
    _models = (time.time() + 3600, out)
    return [m for m in out if eligible(m["id"], "tools")]


async def context_window(model: str) -> int:
    provider, name = parse(model)
    try:
        models = await free_tool_models()
    except Exception:
        models = []
    ctx = next((m["context_length"] for m in models if m["id"] == f"{provider}:{name}" and m["context_length"]),
               config.MAX_CONTEXT)
    # Groq's free tier allows 8k tokens per minute per model, so a single request has to fit well under that
    # together with the instructions and tools: compaction treats this as the window for Groq models.
    return min(ctx, config.MAX_CONTEXT, GROQ_HISTORY_BUDGET if provider == "groq" else ctx)


def human_error(e: BaseException) -> str:
    """Turn a model/provider exception into one short sentence for the thread."""
    if isinstance(e, openai.RateLimitError):
        if "per-day" in str(e) or "per day" in str(e).lower():
            return "Daily free model limit reached. It resets at 00:00 UTC."
        return "The model is rate limited right now. Try again in a minute."
    if isinstance(e, openai.AuthenticationError):
        return "The model provider rejected the API key. Check the provider keys in agent-service/.env."
    if isinstance(e, openai.PermissionDeniedError):
        return "This teammate's model isn't available on the free plan. Pick another model in their settings."
    if isinstance(e, openai.NotFoundError):
        return "This teammate's model is not available. Pick another model in its settings."
    if isinstance(e, (openai.APITimeoutError, openai.APIConnectionError)):
        return "Could not reach the model provider. Try again in a moment."
    if isinstance(e, openai.APIStatusError) and e.status_code == 413:
        return "This was too big for the free models right now. Try again in a minute, or start a fresh chat."
    if isinstance(e, openai.APIStatusError):
        return f"The model provider returned an error ({e.status_code}). Try again in a moment."
    if isinstance(e, openai.APIError):  # errors reported mid-stream, e.g. an overloaded upstream
        return f"The model provider had a problem: {str(e)[:120]}. Try again in a minute."
    return "Something went wrong while working on this. Try again."
