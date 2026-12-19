"""Launch an isolated desktop session with a loopback listener and per-launch credentials."""
import os
import secrets
import socket
import sys
import webbrowser
from pathlib import Path

import uvicorn

from . import create_app


def main():
    token = secrets.token_urlsafe(32)
    path = os.getenv("TL_LOCAL_DB") or Path.home() / ".tubelight" / "desktop.sqlite"
    if sys.argv[1:]:
        from .backup import run
        return run(sys.argv[1:], path)
    app = create_app(path, token)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(128)
        url = f"http://127.0.0.1:{listener.getsockname()[1]}/#{token}"
        if not webbrowser.open(url):
            print("Open this private session link on this computer:", url)
        server = uvicorn.Server(uvicorn.Config(app, proxy_headers=False, access_log=False))
        server.run(sockets=[listener])


if __name__ == "__main__":
    main()
