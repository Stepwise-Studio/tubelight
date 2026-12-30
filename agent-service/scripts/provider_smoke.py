"""Explicit, single-request OpenRouter smoke. No saved conversation or fallback."""
import asyncio
import json
import os
from decimal import Decimal

import httpx


async def smoke(model):
    if not model.startswith("openrouter:") or not model.endswith(":free"):
        raise ValueError("Only an explicit OpenRouter :free model is supported")
    name = model.removeprefix("openrouter:")
    async with httpx.AsyncClient(base_url="https://openrouter.ai/api/v1/", trust_env=False,
                                 timeout=45, follow_redirects=False) as client:
        catalog = (await client.get("models")).raise_for_status().json()["data"]
        entry = next(row for row in catalog if row["id"] == name)
        prices = entry["pricing"]
        if not {"prompt", "completion"} <= prices.keys() or any(Decimal(v) != 0 for v in prices.values()):
            raise ValueError("Refusing unverified or nonzero pricing")
        if "tools" not in entry.get("supported_parameters", []):
            raise ValueError("Tool support was not advertised")
        body = {"model": name, "max_tokens": 256, "provider": {"allow_fallbacks": False,
                "max_price": {"prompt": 0, "completion": 0, "request": 0}},
                "messages": [{"role": "user", "content": "Call ping with value pong."}],
                "tools": [{"type": "function", "function": {"name": "ping", "parameters": {
                    "type": "object", "properties": {"value": {"type": "string"}}, "required": ["value"]}}}],
                "tool_choice": "required"}
        response = await client.post("chat/completions", json=body,
                                     headers={"Authorization": "Bearer " + os.environ["OPENROUTER_API_KEY"]})
        response.raise_for_status()
        result = response.json()
        call = result["choices"][0]["message"]["tool_calls"][0]["function"]
        if call["name"] != "ping" or json.loads(call["arguments"]) != {"value": "pong"}:
            raise ValueError("Unexpected tool response")
        usage = result["usage"]
        if Decimal(str(usage["cost"])) != 0:
            raise RuntimeError("Unexpected cost")
        print("PASS tool call, reported cost 0, tokens", usage["total_tokens"])


if __name__ == "__main__":
    asyncio.run(smoke(os.environ["TL_SMOKE_MODEL"]))
