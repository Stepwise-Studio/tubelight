"""Versioned filesystem primitives for immutable, application-owned objects."""
import hashlib
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

API_VERSION = 1
__all__ = ["API_VERSION", "object_path", "publish", "read_verified"]


def object_path(root: Path, key: str) -> Path:
    """Resolve a relative object key on a trusted, exclusively managed mount."""
    parts = key.split("/")
    if any(p in ("", ".", "..") for p in parts) or any(c in key for c in ("\\", "\x00", ":")):
        raise PermissionError("Invalid object key")
    if root.is_symlink():
        raise PermissionError("Storage root must not be a link")
    path = root
    for part in parts:
        path /= part
        if path.is_symlink():
            raise PermissionError("Links are not supported in object storage")
    return path


def read_verified(path: Path, size: int, digest: str) -> bytes:
    if path.stat().st_size != size:
        raise ValueError("Object size mismatch")
    data = path.read_bytes()
    if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("Object checksum mismatch")
    return data


def publish(path: Path, data: bytes, *, replay: bool = False) -> str:
    """Link complete bytes once. Replay accepts only an exact prior upload."""
    digest = hashlib.sha256(data).hexdigest()
    with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        try:
            tmp.write(data)
            tmp.flush()
            os.fsync(tmp.fileno())
            tmp.close()
            try:
                os.link(tmp.name, path)
            except FileExistsError:
                if not replay:
                    raise
                read_verified(path, len(data), digest)
        finally:
            tmp.close()
            Path(tmp.name).unlink(missing_ok=True)
    if os.name == "posix":
        for directory in (path.parent, path.parent.parent):
            fd = os.open(directory, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
    return digest
