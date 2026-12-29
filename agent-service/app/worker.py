"""InstaBox end of the private SSH channel. Never expose this as a network service."""
import base64
import io
import json
import os
from pathlib import Path
import select
import shutil
import socket
import socketserver
import stat
import sys
import tarfile
import threading
import uuid


def relay(ip):
    class Pipe(socketserver.BaseRequestHandler):
        def handle(self):
            with socket.create_connection((ip, 9223), timeout=3) as other:
                other.settimeout(None)
                streams = [self.request, other]
                while True:
                    for src in select.select(streams, [], [])[0]:
                        data = src.recv(65536)
                        if not data:
                            return
                        streams[1 - streams.index(src)].sendall(data)
    server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Pipe)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server.server_address[1]


def workspace_file(root, name, content=None):
    """Traverse from a pinned directory, refusing links even if a running job swaps a path."""
    path = Path(name.removeprefix("/workspace/").lstrip("/"))
    if not path.name or ".." in path.parts:
        raise ValueError("Invalid workspace path")
    folder_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    parent = os.open(root, folder_flags)
    try:
        for part in path.parts[:-1]:
            if content is not None:
                try:
                    os.mkdir(part, dir_fd=parent)
                except FileExistsError:
                    pass
            child = os.open(part, folder_flags, dir_fd=parent)
            os.close(parent)
            parent = child
        flags = os.O_NOFOLLOW | os.O_NONBLOCK
        flags |= os.O_RDONLY if content is None else os.O_CREAT | os.O_WRONLY
        fd = os.open(path.name, flags, 0o600, dir_fd=parent)
        with os.fdopen(fd, "r" if content is None else "w", errors="replace") as f:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ValueError("Not a regular file")
            if content is None:
                from .sandbox import MAX_OUT, truncate
                return truncate(f.read(MAX_OUT + 1))
            f.truncate(0)
            f.write(content)
            return f"Wrote {len(content)} chars to {name}"
    except FileNotFoundError:
        if content is None:
            return f"No such file: {name}"
        raise
    finally:
        os.close(parent)


def main():
    os.umask(0o077)
    os.environ.update(WORKSPACES_DIR=str(Path.cwd() / "data/workspaces"),
                      SANDBOX_NETWORK="tl-sandbox", BROWSER_NETWORK="tl-browser",
                      SANDBOX_PROXY="http://tl-egress-proxy:3128", PYTHON_DOTENV_DISABLED="1")
    from . import browser, sandbox
    box = chrome = owner = None

    def dispatch(op, d):
        nonlocal box, chrome, owner
        if op == "clean":
            sandbox.cleanup_workdir(str(uuid.UUID(d["run"])))
        elif op == "forget":
            directory = browser.DATA / str(uuid.UUID(d["owner"]))
            if directory.exists():
                shutil.rmtree(directory)
        elif op == "browser" and not chrome:
            owner = str(uuid.UUID(d["owner"]))
            chrome, ip = browser._run(owner)
            return relay(ip)
        elif op == "upload" and chrome:
            name = d["name"]
            if Path(name).name != name or name in ("", ".", ".."):
                raise ValueError("Invalid upload name")
            folder = browser.DATA / owner / "uploads"
            folder.mkdir(exist_ok=True)
            if folder.is_symlink():
                raise ValueError("Invalid upload directory")
            with os.fdopen(os.open(folder / name, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600), "wb") as f:
                f.write(base64.b64decode(d["content"], validate=True))
        elif op == "start" and not box:
            box = sandbox.Sandbox(str(uuid.UUID(d["run"])), str(uuid.UUID(d["teammate"])), None)
            box.dir.mkdir(parents=True, exist_ok=True)
            if d["archive"] and not any(box.dir.iterdir()):
                with tarfile.open(fileobj=io.BytesIO(base64.b64decode(d["archive"])), mode="r:gz") as archive:
                    archive.extractall(box.dir, filter="data")
            box._start()
        elif op == "exec" and box:
            return box._exec(d["cmd"], d["timeout"], d["env"])
        elif op in ("read", "write") and box:
            return workspace_file(box.dir, d["path"], d.get("content"))
        elif op == "close":
            if box:
                return box._close()
            return ""
        else:
            raise ValueError("Unknown worker request")

    try:
        for line in sys.stdin:
            op, data = json.loads(line)
            try:
                reply = {"value": dispatch(op, data)}
            except Exception as exc:
                reply = {"error": "Worker " + op + " failed (" + type(exc).__name__ + ")"}
            print(json.dumps(reply), flush=True)
            if op == "close":
                break
    finally:
        if chrome:
            chrome.remove(force=True)
        if box and box.container:
            box.container.remove(force=True)


if __name__ == "__main__":
    main()
