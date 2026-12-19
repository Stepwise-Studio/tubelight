"""Private, owner-scoped binary objects. Keys include the owner as their first component."""
import asyncio
import os
import json
import time
from cryptography.fernet import Fernet, InvalidToken
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Protocol
from urllib.parse import quote

from . import config, db


class BlobStore(Protocol):
    async def read(self, owner: str, key: str) -> bytes: ...
    async def create(self, owner: str, key: str, data: bytes, mime: str) -> None: ...
    async def remove(self, owner: str, key: str) -> None: ...
    async def signed(self, owner: str, key: str, seconds: int) -> str: ...


def _parts(owner: str, key: str) -> list[str]:
    parts = key.split("/")
    if (len(parts) < 2 or parts[0] != owner or any(p in ("", ".", "..") for p in parts)
            or any(c in key for c in ("\\", "\x00", ":"))):
        raise PermissionError("Invalid private object key")
    return parts


class SupabaseAttachments:
    def _url(self, owner: str, key: str, *, sign: bool = False) -> str:
        path = "/".join(quote(p, safe="") for p in _parts(owner, key))
        prefix = "sign/" if sign else ""
        return f"{config.SUPABASE_URL}/storage/v1/object/{prefix}attachments/{path}"

    async def read(self, owner: str, key: str) -> bytes:
        response = await db.client().get(self._url(owner, key))
        response.raise_for_status()
        return response.content

    async def create(self, owner: str, key: str, data: bytes, mime: str) -> None:
        response = await db.client().post(self._url(owner, key), content=data,
                                          headers={"Content-Type": mime, "x-upsert": "false"})
        response.raise_for_status()

    async def remove(self, owner: str, key: str) -> None:
        response = await db.client().request("DELETE", self._url(owner, key))
        if response.status_code != 404:
            response.raise_for_status()

    async def signed(self, owner: str, key: str, seconds: int) -> str:
        response = await db.client().post(self._url(owner, key, sign=True), json={"expiresIn": seconds})
        response.raise_for_status()
        return f"{config.SUPABASE_URL}/storage/v1{response.json()['signedURL']}"


# Local single-process links expire on restart. Replicas must share a dedicated Fernet key.
_EPHEMERAL = Fernet.generate_key()


def _cipher() -> Fernet:
    return Fernet(config.env("ATTACHMENT_LINK_KEY").encode() or _EPHEMERAL)


class DirectoryStore:
    """A dedicated service-owned mount. No other process should write within it."""
    def __init__(self, root: Path):
        if not root.is_absolute():
            raise ValueError("Use an absolute path for the blob directory")
        self.root = root

    def _path(self, owner: str, key: str) -> Path:
        path = self.root
        if not path.is_dir():
            raise FileNotFoundError("The configured blob directory is not mounted")
        for part in _parts(owner, key):
            path = path / part
            if path.is_symlink():
                raise PermissionError("Links are not supported in the blob directory")
        return path

    async def read(self, owner: str, key: str) -> bytes:
        return await asyncio.to_thread(lambda: self._path(owner, key).read_bytes())

    def _create(self, owner: str, key: str, data: bytes) -> None:
        path = self._path(owner, key)
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        # Publish only complete bytes. A simultaneous writer cannot overwrite a winner.
        with NamedTemporaryFile(dir=path.parent, delete=False) as temp:
            try:
                temp.write(data)
                temp.flush()
                os.fsync(temp.fileno())
                temp.close()
                os.link(temp.name, path)
            finally:
                Path(temp.name).unlink(missing_ok=True)

    async def create(self, owner: str, key: str, data: bytes, mime: str) -> None:
        await asyncio.to_thread(self._create, owner, key, data)

    async def remove(self, owner: str, key: str) -> None:
        await asyncio.to_thread(lambda: self._path(owner, key).unlink(missing_ok=True))

    async def signed(self, owner: str, key: str, seconds: int) -> str:
        origin = config.env("ATTACHMENT_PUBLIC_ORIGIN").rstrip("/")
        if not origin.startswith("https://"):
            raise NotImplementedError("Configure a public HTTPS origin for external file transfers")
        return origin + await self.ticket(owner, key, seconds, None)

    def _file(self, owner: str, key: str) -> Path:
        path = self._path(owner, key)
        if not path.is_file():
            raise FileNotFoundError("Attachment missing")
        return path

    async def ticket(self, owner: str, key: str, seconds: int, download: str | None) -> str:
        await asyncio.to_thread(self._file, owner, key)
        payload = json.dumps([owner, key, time.time() + seconds, download]).encode()
        return "/v1/attachments/content/" + _cipher().encrypt(payload).decode()

    async def resolve_ticket(self, ticket: str) -> tuple[Path, str | None]:
        try:
            owner, key, expires, download = json.loads(_cipher().decrypt(ticket.encode()))
        except InvalidToken:
            raise PermissionError("Unknown link") from None
        if expires <= time.time():
            raise PermissionError("Expired link")
        return await asyncio.to_thread(self._file, owner, key), download


def attachments() -> BlobStore:
    directory = config.env("ATTACHMENTS_DIR")
    return DirectoryStore(Path(directory)) if directory else SupabaseAttachments()
