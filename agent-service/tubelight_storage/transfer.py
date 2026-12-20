"""Offline transfer of a frozen attachments export into a new private directory."""
import argparse
import hashlib
import json
import os
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

from . import object_path


def files(root, owners):
    if root.is_symlink() or not root.is_dir():
        raise ValueError("Expected an ordinary attachment directory")
    for path in sorted(root.iterdir()):
        if path.name not in owners or path.is_symlink() or not path.is_dir():
            raise ValueError("Unexpected owner directory")

    def walk(directory):
        for path in sorted(directory.iterdir()):
            if path.is_symlink():
                raise ValueError("Links are not supported")
            if path.is_dir():
                yield from walk(path)
            elif path.is_file() and path.stat().st_nlink == 1:
                key = path.relative_to(root).as_posix()
                yield key, object_path(root, key)
            else:
                raise ValueError("Expected an ordinary file with no other links")

    yield from walk(root)


def fingerprint(path, output=None):
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as source:
        while chunk := source.read(1024 * 1024):
            digest.update(chunk)
            size += len(chunk)
            if output is not None:
                output.write(chunk)
    return {"bytes": size, "sha256": digest.hexdigest()}


def inventory(root, owners):
    if not owners or any(str(UUID(owner)) != owner for owner in owners):
        raise ValueError("Provide canonical owner UUIDs from the database export")
    return {key: fingerprint(path) for key, path in files(root, owners)}


def transfer(source, destination, owners, expected):
    """Caller owns the destination parent exclusively. Never merge with an existing tree."""
    if destination.is_symlink() or destination.exists():
        raise FileExistsError(destination)
    if destination.resolve().is_relative_to(source.resolve()):
        raise ValueError("Destination must be outside the export")
    if not expected or inventory(source, owners) != expected:
        raise ValueError("Source inventory mismatch or empty manifest")
    if shutil.disk_usage(destination.parent).free < sum(item["bytes"] for item in expected.values()):
        raise OSError("Insufficient space for attachment data")
    with TemporaryDirectory(dir=destination.parent, prefix=".tl-stage-") as tmp:
        stage = Path(tmp)
        for key, path in files(source, owners):
            target = object_path(stage, key)
            target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with target.open("xb") as output:
                os.chmod(target, 0o600)
                if fingerprint(path, output) != expected[key]:
                    raise ValueError("Attachment changed during transfer")
                output.flush()
                os.fsync(output.fileno())
        if inventory(stage, owners) != expected:
            raise ValueError("Staged inventory mismatch")
        if destination.exists() or destination.is_symlink():
            raise FileExistsError(destination)
        stage.rename(destination)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("inventory", "verify", "copy"))
    parser.add_argument("source", type=Path)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--owners", type=Path, required=True, help="One workspace owner UUID per line")
    parser.add_argument("--destination", type=Path)
    args = parser.parse_args()
    if (args.operation == "copy") != bool(args.destination):
        parser.error("Only copy requires --destination")
    owners = set(args.owners.read_text().splitlines())
    if args.operation == "inventory":
        if args.manifest.resolve().is_relative_to(args.source.resolve()):
            parser.error("Keep the manifest outside the export")
        objects = inventory(args.source, owners)
        with args.manifest.open("x", encoding="utf-8") as out:
            os.chmod(args.manifest, 0o600)
            json.dump(objects, out, sort_keys=True)
    else:
        objects = json.loads(args.manifest.read_text(encoding="utf-8"))
        if args.operation == "copy":
            transfer(args.source, args.destination, owners, objects)
        elif inventory(args.source, owners) != objects:
            raise ValueError("Attachment inventory mismatch")
    print(f"{args.operation}: {len(objects)} objects, {sum(item['bytes'] for item in objects.values())} bytes")


if __name__ == "__main__":
    main()
