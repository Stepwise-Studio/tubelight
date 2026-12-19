"""Owner-scoped workspace reads. Fetch one preview per thread in the same database request."""
import asyncio
from . import db


async def snapshot(owner: str):
    scope = {"owner_id": f"eq.{owner}"}

    async def read(table, **query):
        return await db.select(table, {**scope, **query})

    teammates, projects, members, threads, approvals, runs = await asyncio.gather(
        read("teammates", order="created_at.asc"),
        read("projects", order="created_at.asc"),
        read("project_members", order="added_at.asc"),
        read("threads", select="*,messages(id,thread_id,sender_type,teammate_id,text,kind,created_at)",
             **{"messages.owner_id": scope["owner_id"], "messages.order": "created_at.desc,id.desc", "messages.limit": "1"}),
        read("approvals", status="eq.pending", kind="eq.approval", order="created_at.desc"),
        read("runs", status="in.(running,waiting_approval)"),
    )
    previews = {}
    for row in threads:
        messages = row.pop("messages", [])
        if messages:
            previews[row["id"]] = messages[0]
    return dict(teammates=teammates, projects=projects, members=members, threads=threads,
                approvals=approvals, runs=runs, previews=previews)
