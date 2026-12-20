"""Reject requests intended for a different installation before authentication."""
from uuid import UUID

from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from . import config, memory


class InstanceGuard:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope["type"] == "http":
            pins = Headers(scope=scope).getlist("x-tubelight-instance")
            if pins:
                try:
                    matches = len(pins) == 1 and UUID(pins[0]) == UUID(config.env("TL_INSTANCE_ID"))
                except ValueError:
                    matches = False
                if not matches:
                    # Older companions retain queued edits on a 503.
                    response = JSONResponse(
                        {"detail": "This installation changed. Reconnect from sign-in."},
                        status_code=503, headers={"Cache-Control": "no-store"},
                    )
                    return await response(scope, receive, send)
            if scope["method"] not in {"GET", "HEAD", "OPTIONS"} and memory.db_ok:
                if not await memory.database_ready():
                    response = JSONResponse(
                        {"detail": "Checkpoint storage is unavailable. Retry shortly."},
                        status_code=503, headers={"Cache-Control": "no-store", "Retry-After": "5"},
                    )
                    return await response(scope, receive, send)
        await self.app(scope, receive, send)
