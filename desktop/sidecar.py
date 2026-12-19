"""Source checkout entrypoint. stdout is a private, single-use pipe to the shell."""
import asyncio
import os
import secrets
import socket
import sys
import threading
from pathlib import Path

import uvicorn

if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agent-service"))
from local_runtime import create_app


async def run():
    token = secrets.token_urlsafe(32)
    path = os.getenv("TL_LOCAL_DB") or Path.home() / ".tubelight" / "desktop.sqlite"
    app = create_app(path, token)
    server = uvicorn.Server(uvicorn.Config(app, proxy_headers=False, access_log=False,
                                           timeout_graceful_shutdown=3, log_level="warning"))

    def monitor_parent():
        # No commands are accepted. Losing the parent pipe ends this session.
        os.read(0, 1)
        server.should_exit = True

    threading.Thread(target=monitor_parent, daemon=True).start()
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(128)
        task = asyncio.create_task(server.serve(sockets=[listener]))
        while not server.started and not task.done():
            await asyncio.sleep(0.01)
        if server.started:
            print(f"http://127.0.0.1:{listener.getsockname()[1]}/#{token}", flush=True)
        await task


if __name__ == "__main__":
    asyncio.run(run())
