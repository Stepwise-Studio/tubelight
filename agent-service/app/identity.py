"""Opt-in RFC 7662 resource server. Never pass provider tokens to PostgREST."""
import json
import time
from dataclasses import dataclass, field
from urllib.parse import urlsplit
from uuid import UUID

import httpx
from fastapi import HTTPException

from . import config


@dataclass(frozen=True)
class Provider:
    issuer: str
    endpoint: str
    audience: str
    client: str
    secret: str = field(repr=False)
    owners: dict[str, str] = field(repr=False)


def provider() -> Provider | None:
    mode = config.env("TL_AUTH", "supabase")
    if mode == "supabase":
        return None
    if mode != "introspection":
        raise ValueError("Unsupported TL_AUTH")
    fields = [config.env("TL_OAUTH_" + k) for k in
              ("ISSUER", "INTROSPECTION_URL", "AUDIENCE", "CLIENT_ID", "CLIENT_SECRET")]
    if not all(fields):
        raise ValueError("Incomplete OAuth configuration")
    for url in fields[:2]:
        parsed = urlsplit(url)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username is not None or parsed.fragment or parsed.query:
            raise ValueError("Expected an HTTPS URL without credentials, query or fragment")
    try:
        owners = json.loads(config.env("TL_OAUTH_OWNERS"))
        if not isinstance(owners, dict) or not owners or not all(owners):
            raise ValueError
        owners = {subject: str(UUID(owner)) for subject, owner in owners.items()}
    except (ValueError, TypeError, AttributeError):
        raise ValueError("Expected a JSON mapping of subjects to owner UUIDs") from None
    return Provider(*fields, owners)


_client: httpx.AsyncClient | None = None


async def close() -> None:
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None


def discovery() -> dict:
    instance = config.env("TL_INSTANCE_ID")
    settings = provider()
    public_auth = {"mode": "supabase"}
    public_key = config.env("TL_PUBLISHABLE_KEY")
    if public_key and not settings:
        if not public_key.startswith("sb_publishable_") or public_key == config.SUPABASE_SERVICE_ROLE_KEY:
            raise ValueError("Use a Supabase publishable key for discovery")
        public_auth.update(url=config.SUPABASE_URL, public_key=public_key)
    if settings:
        public_auth = {"mode": "introspection", "issuer": settings.issuer, "audience": settings.audience}
        mobile = config.env("TL_OAUTH_PUBLIC_CLIENT_ID")
        if mobile:
            if (mobile in (settings.client, settings.secret) or len(mobile) > 255
                    or not mobile.isprintable() or any(c.isspace() for c in mobile)):
                raise ValueError("Configure a separate public companion client")
            public_auth.update(client_id=mobile, scope="openid tubelight")
    return {
        "instance_id": str(UUID(instance)) if instance else None,
        "api_versions": [1],
        "auth": public_auth,
    }


async def resolve(settings: Provider, token: str) -> dict[str, str]:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(timeout=5, follow_redirects=False)
    try:
        response = await _client.post(settings.endpoint, auth=(settings.client, settings.secret),
                                     data={"token": token, "token_type_hint": "access_token"})
        response.raise_for_status()
        claims = response.json()
        if not isinstance(claims, dict):
            raise ValueError
    except (httpx.HTTPError, ValueError):
        raise HTTPException(503, "Sign-in service unavailable.") from None
    aud = claims.get("aud")
    subject = claims.get("sub")
    exp = claims.get("exp")
    if not (claims.get("active") is True and claims.get("iss") == settings.issuer
            and (aud == settings.audience or isinstance(aud, list) and settings.audience in aud)
            and isinstance(subject, str) and subject
            and isinstance(exp, int) and exp > time.time()
            and str(claims.get("token_type", "")).lower() == "bearer"
            and isinstance(claims.get("scope"), str) and "tubelight" in claims["scope"].split()):
        raise HTTPException(401, "Your session is invalid or expired.",
                            headers={"WWW-Authenticate": 'Bearer error="invalid_token"'})
    if subject not in settings.owners:
        raise HTTPException(403, "This account has no workspace here.")
    return {"id": settings.owners[subject]}
