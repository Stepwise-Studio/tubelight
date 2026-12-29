import json
from pathlib import Path
from runpy import run_path
from uuid import UUID, uuid4

import pytest

generate = run_path(str(Path(__file__).parents[2] / "deploy/portable/setup.py"))["generate"]


def setup(path, mapping=None):
    generate(path, "https://provider.example", "https://provider.example/introspect",
             "service", "fixture", "owner", restore_map=mapping)
    return dict(line.split("=", 1) for line in path.read_text().replace("'", "").splitlines())


def test_new_install_and_multi_owner_restore(tmp_path):
    first = setup(tmp_path / "new")
    assert UUID(first["TL_OWNER"])
    assert "TL_RESTORE_PENDING" not in first
    mapping = {"owner": first["TL_OWNER"], "second": str(uuid4())}
    path = tmp_path / "restored"
    restored = setup(path, json.dumps(mapping))
    assert restored["TL_RESTORE_PENDING"] == "1"
    assert restored["TL_OWNER"] == first["TL_OWNER"]
    assert json.loads(restored["TL_OAUTH_OWNERS"]) == mapping
    assert restored["TL_INSTANCE_ID"] != first["TL_INSTANCE_ID"]
    assert path.stat().st_mode & 0o077 == 0
    with pytest.raises(FileExistsError):
        setup(path)


@pytest.mark.parametrize("mapping", ["{}", '{"other":"%s"}' % uuid4(), '{"owner":"bad"}',
                                     '{"owner":"a","owner":"b"}', '{"owner":null}',
                                     json.dumps(dict.fromkeys(("owner", "second"), str(uuid4())))])
def test_bad_restore_map_leaves_no_configuration(tmp_path, mapping):
    path = tmp_path / "config"
    with pytest.raises(ValueError):
        setup(path, mapping)
    assert not path.exists()


def test_firebase_credential_only_reaches_api(tmp_path):
    import os
    import shutil
    import subprocess

    root = Path(__file__).parents[2] / "deploy/portable"
    path = tmp_path / ".env"
    setup(path)
    command = ["docker-compose"] if shutil.which("docker-compose") else ["docker", "compose"]
    for value in ("", "synthetic-key"):
        env = {k: os.environ[k] for k in ("PATH", "HOME")}
        if value:
            env["TL_FCM_SERVICE_ACCOUNT_B64"] = value
        data = json.loads(subprocess.check_output(
            [*command, "--env-file", str(path), "config", "--format", "json"], cwd=root, env=env))
        services = data["services"]
        assert services["api"]["environment"]["FCM_SERVICE_ACCOUNT_B64"] == value
        assert all("FCM_SERVICE_ACCOUNT_B64" not in service.get("environment", {})
                   for name, service in services.items() if name != "api")
