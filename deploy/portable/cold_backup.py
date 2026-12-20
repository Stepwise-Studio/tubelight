"""Offline physical backup of a stopped portable installation. Use trusted local archives only."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import uuid

IMAGE = Path(__file__).with_name("compose.yaml").read_text().splitlines()[0].split()[-1]
VOLUMES = ("database", "data")
FILES = ("database.tar", "data.tar", "settings.env")


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True).strip()


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def stopped(project, *, allow_absent=False):
    if not re.fullmatch("[a-z0-9][a-z0-9_-]*", project):
        raise ValueError("Invalid Compose project")
    volumes = {}
    for service, name, path in (("db", "database", "/var/lib/postgresql/data"), ("api", "data", "/data")):
        ids = docker("ps", "-aq", "--filter", "label=com.docker.compose.project=" + project,
                     "--filter", "label=com.docker.compose.service=" + service).splitlines()
        if not ids and allow_absent:
            continue
        if len(ids) != 1:
            raise ValueError("Expected one stopped container per service. Use compose stop, not down.")
        mounts = json.loads(docker("inspect", ids[0], "--format", "{{json .Mounts}}"))
        matches = [m["Name"] for m in mounts if m["Destination"] == path and m["Type"] == "volume"]
        if len(matches) != 1:
            raise ValueError("Expected a named volume for " + service)
        volume = matches[0]
        if docker("ps", "-q", "--filter", "volume=" + volume):
            raise ValueError("Stop the API, records and database before backup or restore")
        volumes[name] = volume
    if volumes and len(volumes) != len(VOLUMES):
        raise ValueError("Incomplete Compose installation")
    return volumes

def archive(volume, path, *, extract=False):
    mount = f"type=volume,source={volume},target=/snapshot,volume-nocopy"
    if not extract:
        mount += ",readonly"
    args = ["docker", "run", "--rm", "-i", "--network", "none", "--mount", mount,
            "--entrypoint", "sh", IMAGE, "-ec"]
    if extract:
        with path.open("rb") as stream:
            subprocess.run([*args, 'cd /snapshot; test -z "$(ls -A)"; tar -xpf -'], stdin=stream, check=True)
            stream.seek(0)
            subprocess.run([*args, "cd /snapshot; tar -df -"], stdin=stream, check=True)
    else:
        check = "test -f PG_VERSION && test ! -e postmaster.pid && test -z \"$(ls -A pg_tblspc)\"" if path.name == "database.tar" else "test -d attachments"
        with path.open("xb") as stream:
            subprocess.run([*args, f"cd /snapshot; {check} || exit 1; tar -cpf - ."], stdout=stream, check=True)


def backup(project, settings, destination):
    volumes = stopped(project)
    if not settings.is_file() or settings.is_symlink():
        raise ValueError("Expected a regular configuration file")
    if destination.exists() or destination.is_symlink():
        raise ValueError("Choose a new backup path")
    with tempfile.TemporaryDirectory(dir=destination.parent) as temp:
        root = Path(temp)
        shutil.copyfile(settings, root / "settings.env")
        (root / "settings.env").chmod(0o600)
        for name in VOLUMES:
            archive(volumes[name], root / (name + ".tar"))
        if stopped(project) != volumes:
            raise ValueError("Source volumes changed during backup")
        manifest = {"image": IMAGE, "project": project, "sha256": {f: digest(root / f) for f in FILES}}
        (root / "manifest.json").write_text(json.dumps(manifest, sort_keys=True))
        root.rename(destination)


def restore(project, source, destination):
    stopped(project, allow_absent=True)
    if any((source / f).is_symlink() or not (source / f).is_file() for f in (*FILES, "manifest.json")):
        raise ValueError("Incomplete backup or linked file")
    manifest = json.loads((source / "manifest.json").read_text())
    if manifest != {"image": IMAGE, "project": project, "sha256": {f: digest(source / f) for f in FILES}}:
        raise ValueError("Backup integrity or installation mismatch")
    destination.mkdir(mode=0o700)
    prefix = "tlrestore_" + uuid.uuid4().hex
    created = []
    try:
        volumes = {}
        for name in VOLUMES:
            volume = prefix + "_" + name
            docker("volume", "create", volume)
            created.append(volume)
            archive(volume, source / (name + ".tar"), extract=True)
            volumes[name] = {"external": True, "name": volume}
        stopped(project, allow_absent=True)
        shutil.copyfile(source / "settings.env", destination / ".env")
        (destination / ".env").chmod(0o600)
        (destination / "restore.yaml").write_text(json.dumps({"volumes": volumes}))
    except BaseException:
        for volume in created:
            subprocess.run(["docker", "volume", "rm", volume], check=False)
        raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=["backup", "restore"])
    parser.add_argument("project")
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    (backup if args.operation == "backup" else restore)(args.project, args.source, args.destination)
