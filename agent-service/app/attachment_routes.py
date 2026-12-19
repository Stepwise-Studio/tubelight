"""Owner-scoped uploads and short-lived links for native file viewers."""
import logging
from urllib.parse import quote

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from . import blobs, files
from .auth import current_user

def _redact_access(record: logging.LogRecord) -> bool:
    # Uvicorn passes (client, method, request target, version, status).
    if isinstance(record.args, tuple) and len(record.args) == 5:
        client, method, target, version, status = record.args
        if isinstance(target, str) and "/v1/attachments" in target:
            record.args = (client, method, "/v1/attachments/[private]", version, status)
    return True


logging.getLogger("uvicorn.access").addFilter(_redact_access)
router = APIRouter(prefix="/v1/attachments")
MAX_BYTES = 25 * 1024 * 1024


@router.post("")
async def upload(request: Request, name: str = Query(min_length=1, max_length=512), user=Depends(current_user)):
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > MAX_BYTES:
            raise HTTPException(413, "Attachments must be 25 MB or smaller.")
        data.extend(chunk)
    return await files.upload(user["id"], name, bytes(data), mime=request.headers.get("content-type"))


class LinkRequest(BaseModel):
    path: str = Field(min_length=1, max_length=1024)
    download: str | None = Field(default=None, max_length=512)


@router.post("/link")
async def link(body: LinkRequest, user=Depends(current_user)):
    try:
        store = blobs.attachments()
        if isinstance(store, blobs.DirectoryStore):
            url = await store.ticket(user["id"], body.path, 600, body.download)
        else:
            url = await store.signed(user["id"], body.path, 600)
            if body.download:
                url += ("&" if "?" in url else "?") + "download=" + quote(body.download, safe="")
        return {"url": url}
    except (PermissionError, FileNotFoundError):
        raise HTTPException(404, "That file is gone.") from None
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code in (400, 404):
            raise HTTPException(404, "That file is gone.") from None
        raise HTTPException(502, "Storage unavailable.") from None


@router.get("/content/{ticket}")
async def content(ticket: str):
    store = blobs.attachments()
    if not isinstance(store, blobs.DirectoryStore):
        raise HTTPException(404, "That file is gone.")
    try:
        path, download = await store.resolve_ticket(ticket)
    except (PermissionError, FileNotFoundError):
        raise HTTPException(404, "That link expired or the file is gone.") from None
    return FileResponse(path, filename=download or path.name,
                        content_disposition_type="attachment" if download else "inline",
                        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
                                 "Content-Security-Policy": "default-src 'none'; sandbox",
                                 "Referrer-Policy": "no-referrer"})
