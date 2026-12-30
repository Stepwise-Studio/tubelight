# Model adapter policy v1

This describes Tubelight's adapters and routing policy. An adapter can send a request that the selected deployment or account will reject. Verify the exact model with the operator before enabling a workload. No subscription cookies, consumer sign-ins or external coding sessions are used.

| Adapter | Credential and discovery | Context and input | Cost and routing |
| --- | --- | --- | --- |
| OpenRouter | OPENROUTER_API_KEY, models endpoint | Catalog context, chat and image parts | Requires a free suffix or a zero-price tools listing |
| Groq | GROQ_API_KEY, models endpoint | Catalog context, chat and image parts, history capped at 5,500 tokens | Account billing, default estimated 8,000 tokens per minute per model |
| Gemini | GEMINI_API_KEY, compatible models endpoint | Catalog context, chat and image parts, separate Live and dictation sessions | Account billing, audio connects directly from the client |
| Mistral | MISTRAL_API_KEY, models endpoint | Catalog context, chat and image parts | Account billing |
| Cloudflare Workers AI | CF_ACCOUNT_ID and CF_API_TOKEN, text generation search | Catalog context, text only | Excludes known paid-only entries after discovery |
| Azure AI Foundry | MICROSOFT_AZURE_ENDPOINT and MICROSOFT_AZURE_API_KEY, explicit deployment | Memory extraction JSON only | May spend credits. Restricted to MEM_MODEL, excluded from chat and fallbacks |
| Standalone local | Loopback TL_LOCAL_MODEL_URL, optional TL_LOCAL_MODEL_KEY, models endpoint | Text chat, non-streaming, context controlled by local server | Local server determines downstream processing. No hosted fallback |

The first five hosted adapters implement streamed chat, tool binding and JSON-object requests. Image forwarding does not establish model vision support. Missing context limits use the service maximum. Hosted requests can send conversation history, tool descriptions, attachments and results to the selected provider. Configured AI Gateway routes also expose requests to that gateway. Billing and retention depend on those accounts. A configured API key alone cannot establish that inference is free.

## Deployment controls

- LLM_FALLBACKS defaults to empty. List only approved destinations. Fallback candidates must pass the same operation checks as the primary.
- Set LLM_TOOLS_MODELS and LLM_JSON_MODELS to comma-separated, fully qualified model IDs verified for each operation. A nonempty list restricts routing. Use an unmatched value such as disabled to block that operation. When unset, exact bundled profiles in provider_policy.py qualify. Tool discovery can also qualify a model with affirmative support metadata until catalog expiry. A catalog entry with unknown capabilities is not proof of model support. Azure memory extraction uses its own explicit deployment selection.
- Voice and dictation use the configured Gemini LIVE_MODEL and DICTATE_MODEL respectively. Token issuance rejects mismatched session models before contacting Gemini.
- LLM_RPM sets the default hosted rate limit. LLM_RPM_GROQ and LLM_TPM_GROQ illustrate provider overrides. Reservations use a rolling minute with an initial request estimate and output headroom. Invalid or negative limits block dispatch. Zero disables the corresponding limit. These are not billing caps.
- If no model qualifies, check credentials, deployment names, tool and JSON lists, known price exclusions and the requested operation. Stored data remains accessible separately.

To verify locally, run the service tests in tests/test_provider_policy.py and tests/test_llm_budget.py. The tests use fake credentials and transports. No paid entitlement or subscription-backed OAuth flow has been verified.

## Dispatch checks

The shared chat transport rechecks operation eligibility and the configured
credential at dispatch. Rebuild cached clients after credential rotation.
An expired OpenRouter price listing no longer authorizes an unsuffixed ID.
Refresh the catalog before retrying. A provider 429 blocks the provider and
model pair in this process, including cached clients. Integer Retry-After
values extend the cooldown up to one day. Other providers with the same
model name keep their own budgets. Only configured fallbacks may receive
the request.

When token limits are enabled, complete JSON responses and completed SSE
streams can replace an estimate with the provider's positive total_tokens.
Missing usage, interrupted streams, unsupported encodings and failed settlement
retain the estimate. Receipts are single-use and never include message content.
A token count does not establish a billed amount.

For an opt-in smoke test, run the following in agent-service with the
OpenRouter key supplied through the process environment. This uses the
direct provider endpoint and synthetic input. The check requires a zero-price
listing, requests zero maximum input, output and request prices, and checks
the returned cost. It never executes the requested tool.

```sh
TL_SMOKE_MODEL=openrouter:nvidia/nemotron-3.5-super-vl:free python -m scripts.provider_smoke
```

On 2026-12-30 the hosted test returned the expected tool arguments and reported
342 tokens at zero cost. Other hosted providers were exercised with mock
transports. No consumer subscription sign-in is enabled. Anthropic access
requires an API integration and is not offered as a subscription login.
