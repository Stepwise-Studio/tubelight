from uuid import uuid4

import pytest

import tubelight_storage as storage
from app.blobs import DirectoryStore
from local_runtime.file_store import FileStore


async def test_v1_desktop_and_hosted_roundtrip(tmp_path):
    assert storage.API_VERSION == 1
    key = str(uuid4())
    desktop = FileStore(tmp_path / "local.db")
    hosted = DirectoryStore(tmp_path)
    payload = b"\x00portable"
    digest = desktop.publish(key, payload)
    assert desktop.publish(key, payload) == digest
    with pytest.raises(ValueError, match="checksum"):
        desktop.publish(key, b"\x01portable")
    remote = "owner/" + key
    await hosted.create("owner", remote, desktop.read(key, len(payload), digest), "application/octet-stream")
    with pytest.raises(FileExistsError):
        await hosted.create("owner", remote, payload, "application/octet-stream")
    assert storage.read_verified(tmp_path / remote, len(payload), digest) == payload
    assert await hosted.read("owner", remote) == payload


@pytest.mark.parametrize("key", ["", ".", "..", "/x", "a//b", "../x", "a:b", "a\\b", "x\x00"])
def test_invalid_relative_key(tmp_path, key):
    with pytest.raises(PermissionError):
        storage.object_path(tmp_path, key)


async def test_both_consumers_refuse_root_links(tmp_path):
    local = FileStore(tmp_path / "test.db")
    local.root.symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(PermissionError):
        local.publish(str(uuid4()), b"unsafe")
    with pytest.raises(PermissionError):
        await DirectoryStore(local.root).create("owner", "owner/file", b"unsafe", "text/plain")
