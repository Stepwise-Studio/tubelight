"""Supabase PostgREST + Realtime broadcast over httpx with the service role key."""
import logging
import time
from collections import deque
from datetime import UTC, datetime
from typing import Any

import httpx

from . import config

log = logging.getLogger(__name__)
_client: httpx.AsyncClient | None = None


# Fixed-size windows, keyed by subsystem only. Never retain user IDs or exception text.
_failures = {k: deque(maxlen=3) for k in ("activity", "broadcast", "memory")}


def failed(subsystem: str) -> None:
    _failures[subsystem].append(time.monotonic())


def degraded() -> dict[str, bool]:
    cutoff = time.monotonic() - 60
    return {f"{name}_degraded": len(times) == times.maxlen and times[0] >= cutoff
            for name, times in _failures.items()}


class DBError(RuntimeError):
    pass


def client() -> httpx.AsyncClient:
    global _client
    if _client is None:
        socket = config.env("TL_RECORD_SOCKET")
        if socket:
            _client = httpx.AsyncClient(base_url="http://records", transport=httpx.AsyncHTTPTransport(uds=socket),
                                        timeout=20)
            return _client
        key = config.SUPABASE_SERVICE_ROLE_KEY
        _client = httpx.AsyncClient(
            base_url=config.SUPABASE_URL,
            headers={"apikey": key, "Authorization": f"Bearer {key}"},
            timeout=20,
        )
    return _client


def now() -> str:
    return datetime.now(UTC).isoformat()


def _check(r: httpx.Response) -> None:
    if r.is_error:
        raise DBError(f"Database request failed ({r.status_code}): {r.text[:300]}")


async def user_timezone(user_id: str) -> str | None:
    """The IANA time zone the app stored in the user's auth metadata. Best effort."""
    if config.env("TL_RECORD_SOCKET"):
        return config.env("TL_TIMEZONE", "UTC")
    try:
        r = await client().get(f"/auth/v1/admin/users/{user_id}")
        return (r.json().get("user_metadata") or {}).get("timezone") if r.is_success else None
    except httpx.HTTPError:
        return None


def _records(table: str) -> str:
    return f"/{table}" if config.env("TL_RECORD_SOCKET") else f"/rest/v1/{table}"


async def select(table: str, params: dict[str, str]) -> list[dict[str, Any]]:
    """params are raw PostgREST filters, e.g. {"id": "eq.x", "select": "*"}."""
    r = await client().get(_records(table), params={"select": "*", **params})
    _check(r)
    return r.json()


async def one(table: str, params: dict[str, str]) -> dict[str, Any] | None:
    rows = await select(table, {**params, "limit": "1"})
    return rows[0] if rows else None


async def insert(table: str, row: dict[str, Any]) -> dict[str, Any]:
    r = await client().post(_records(table), json=row, headers={"Prefer": "return=representation"})
    _check(r)
    return r.json()[0]


async def insert_many(table: str, rows: list[dict[str, Any]], *, ignore_duplicates: bool = False) -> list[dict[str, Any]]:
    if not rows:
        return []
    prefer = "return=representation,resolution=ignore-duplicates" if ignore_duplicates else "return=representation"
    r = await client().post(_records(table), json=rows, headers={"Prefer": prefer})
    _check(r)
    return r.json()


async def rpc(function: str, args: dict[str, Any]) -> Any:
    """Call a PostgREST database function and return its JSON result."""
    r = await client().post(f"/rpc/{function}" if config.env("TL_RECORD_SOCKET") else f"/rest/v1/rpc/{function}", json=args)
    _check(r)
    return r.json()


async def update(table: str, match: dict[str, str], values: dict[str, Any]) -> list[dict[str, Any]]:
    r = await client().patch(
        _records(table), params=match, json=values, headers={"Prefer": "return=representation"}
    )
    _check(r)
    return r.json()


async def delete(table: str, match: dict[str, str]) -> None:
    _check(await client().delete(_records(table), params=match))


async def broadcast(thread_id: str, event: str, payload: dict[str, Any]) -> None:
    """Send to the private channel thread:<id>. Best effort: never breaks a run."""
    if config.env("TL_RECORD_SOCKET"):
        return  # Portable clients poll snapshots until event replay is available.
    body = {"messages": [{"topic": f"thread:{thread_id}", "event": event, "payload": payload, "private": True}]}
    try:
        r = await client().post("/realtime/v1/api/broadcast", json=body)
        if r.is_error:
            failed("broadcast")
            log.warning("broadcast failed %s: %s", r.status_code, r.text[:200])
    except httpx.HTTPError as e:
        failed("broadcast")
        log.warning("broadcast failed: %s", e)


async def activity(owner_id: str, type: str, name: str = "", **fields: Any) -> None:
    """Activity log rows are best effort too."""
    try:
        await insert("activity", {"owner_id": owner_id, "type": type, "name": name, **fields})
    except (DBError, httpx.HTTPError) as e:
        failed("activity")
        log.warning("activity insert failed: %s", e)
