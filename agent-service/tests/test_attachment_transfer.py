from uuid import uuid4

import pytest

from tubelight_storage import transfer as migration


@pytest.fixture
def export(tmp_path):
    root = tmp_path / "source"
    owners = {str(uuid4()), str(uuid4())}
    for owner in owners:
        directory = root / owner / "nested"
        directory.mkdir(parents=True)
        (directory / "same.bin").write_bytes(owner.encode() * 31000)
        (directory / "empty").touch()
    return root, tmp_path / "restored", owners, migration.inventory(root, owners)


def test_verified_copy_and_no_overwrite(export):
    source, destination, owners, manifest = export
    migration.transfer(*export)
    assert len(manifest) == 4
    assert migration.inventory(destination, owners) == manifest
    assert migration.inventory(source, owners) == manifest
    with pytest.raises(FileExistsError):
        migration.transfer(*export)


@pytest.mark.parametrize("change", ["missing", "extra", "corrupt", "unknown", "symlink", "hardlink"])
def test_reject_changed_export(export, change):
    source, destination, owners, manifest = export
    path = next(source.rglob("same.bin"))
    if change == "missing":
        path.unlink()
    elif change == "extra":
        path.with_name("unexpected").touch()
    elif change == "corrupt":
        path.write_bytes(b"x" * path.stat().st_size)
    elif change == "unknown":
        owners.pop()
    elif change == "symlink":
        path.with_name("link").symlink_to(path)
    else:
        path.with_name("link").hardlink_to(path)
    with pytest.raises(ValueError):
        migration.transfer(*export)
    assert not destination.exists()


def test_interrupted_write_discards_staging(export, monkeypatch):
    source, destination, owners, manifest = export
    real = migration.fingerprint

    def fail(path, output=None):
        if output:
            output.write(b"partial")
            raise OSError("disk full")
        return real(path)

    monkeypatch.setattr(migration, "fingerprint", fail)
    with pytest.raises(OSError, match="disk full"):
        migration.transfer(*export)
    assert list(source.parent.iterdir()) == [source]
    assert migration.inventory(source, owners) == manifest


def test_nested_target_and_dangling_link_rejected(export):
    source, destination, owners, manifest = export
    with pytest.raises(ValueError):
        migration.transfer(source, source / "copy", owners, manifest)
    destination.symlink_to(source.parent / "absent")
    with pytest.raises(FileExistsError):
        migration.transfer(*export)


def test_capacity_check_before_staging(export, monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(migration.shutil, "disk_usage", lambda _: SimpleNamespace(free=1))
    with pytest.raises(OSError, match="Insufficient space"):
        migration.transfer(*export)
    assert not export[1].exists()
