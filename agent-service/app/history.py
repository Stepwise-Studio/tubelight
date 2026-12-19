"""Keyset pagination for durable chat history. Realtime deltas are separate."""
from datetime import datetime
from typing import Any
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel

from . import db


class MessagePage(BaseModel):
    messages: list[dict[str, Any]]
    next_cursor: str | None


async def page(owner_id: str, thread_id: str, limit: int, cursor: str | None) -> MessagePage:
    query = {"owner_id": f"eq.{owner_id}", "thread_id": f"eq.{thread_id}",
             "order": "created_at.desc,id.desc", "limit": str(limit + 1)}
    if cursor is not None:
        try:
            raw_time, raw_id = cursor.split("|")
            stamp = datetime.fromisoformat(raw_time)
            if not stamp.tzinfo:
                raise ValueError
            # Only interpolate canonical values into PostgREST's filter grammar.
            at, mid = stamp.isoformat(), str(UUID(raw_id))
        except ValueError:
            raise HTTPException(400, "Invalid message cursor.") from None
        query["or"] = f"(created_at.lt.{at},and(created_at.eq.{at},id.lt.{mid}))"
    rows = await db.select("messages", query)
    more = len(rows) > limit
    rows = rows[:limit]
    return MessagePage(messages=rows, next_cursor=f"{rows[-1]['created_at']}|{rows[-1]['id']}" if more else None)
