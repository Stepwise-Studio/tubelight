"""Tubelight adapter contracts, independent of provider account entitlements."""
from dataclasses import dataclass

VERSION = 1


@dataclass(frozen=True)
class Adapter:
    discovery: str
    cost_policy: str
    operations: frozenset[str]


CHAT = frozenset({"chat", "tools", "json", "stream"})
ADAPTERS = {
    "openrouter": Adapter("models", "free-list", CHAT),
    "groq": Adapter("models", "account", CHAT),
    "gemini": Adapter("models", "account", CHAT | {"voice", "dictation"}),
    "mistral": Adapter("models", "account", CHAT),
    "cloudflare": Adapter("workers-search", "exclude-paid", CHAT),
    "azure": Adapter("deployment", "explicit-memory", frozenset({"memory"})),
    "local": Adapter("loopback", "local", frozenset({"chat"})),
}


# Exact deployments used by the bundled profiles. Unknown deployments need
# operator confirmation or affirmative capability metadata from discovery.
STRUCTURED = frozenset({
    "gemini:gemini-3.5-flash-lite",
    "gemini:gemini-2.5-flash",
    "groq:openai/gpt-oss-120b",
    "openrouter:nvidia/nemotron-3.5-super-vl:free",
    "openrouter:nvidia/nemotron-3-super-120b:free",
})
TOOL_MODELS = STRUCTURED | {"cloudflare:@cf/openai/gpt-oss-120b"}
